from __future__ import annotations

import io
import logging
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin, urlparse

from PIL import Image, UnidentifiedImageError

from app.config import get_settings
from app.core.crypto import CookieCipher, CookieCipherError, get_cipher
from app.db.models import Account, CheckinRecord
from app.db.session import SessionLocal
from app.services.classroom_trace import get_trace
from app.services.yuketang.classroom import normalize_presentation
from app.services.yuketang.lesson import Lesson
from app.services.yuketang.session import open_account_session, persist_session_cookies

log = logging.getLogger("rainclass.classroom")

MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_PDF_SLIDES = 300

# PPT 图片通常不会变化；进程内缓存可以避免 200+ 张缩略图重复走鉴权/上游请求。
_IMAGE_CACHE_TTL = 30 * 60
_IMAGE_CACHE_MAX_BYTES = 64 * 1024 * 1024
_IMAGE_CACHE: OrderedDict[str, tuple[float, bytes, str]] = OrderedDict()
_IMAGE_CACHE_BYTES = 0
_IMAGE_CACHE_LOCK = threading.Lock()


class ClassroomError(RuntimeError):
    def __init__(self, message: str, *, code: str = "CLASSROOM_ERROR") -> None:
        super().__init__(message)
        self.code = code


def save_credentials(
    record: CheckinRecord,
    cipher: CookieCipher,
    bearer_token: str,
    lesson_token: str,
) -> bool:
    if not bearer_token or not lesson_token:
        return False
    record.bearer_token_enc = cipher.encrypt({"value": bearer_token})
    record.lesson_token_enc = cipher.encrypt({"value": lesson_token})
    return True


def load_credentials(
    record: CheckinRecord, cipher: CookieCipher
) -> tuple[str, str] | None:
    if not record.bearer_token_enc or not record.lesson_token_enc:
        return None
    try:
        bearer = str(cipher.decrypt(record.bearer_token_enc).get("value") or "")
        lesson_token = str(
            cipher.decrypt(record.lesson_token_enc).get("value") or ""
        )
    except CookieCipherError:
        return None
    if not bearer or not lesson_token:
        return None
    return bearer, lesson_token


def mark_classroom_entered(record: CheckinRecord) -> None:
    record.classroom_entered_at = datetime.now(UTC)


def _allowed_image_host(host: str, *, allow_local: bool = False) -> bool:
    host = host.lower()
    return (
        (allow_local and host in {"127.0.0.1", "localhost"})
        or host == "yuketang.cn"
        or host.endswith(".yuketang.cn")
        or host == "p.ananas.chaoxing.com"
        or host == "p.cldisk.com"
    )


def fetch_presentation(
    account_id: int,
    presentation_id: str,
    bearer_token: str,
    lesson_id: str = "",
) -> dict[str, Any]:
    """用账号 Cookie + Bearer 拉取 PPT，并规范化为不含答案的结构。"""
    settings = get_settings()
    cipher = get_cipher()
    with SessionLocal() as db:
        account = db.get(Account, account_id)
        if account is None:
            raise ClassroomError("账号不存在", code="ACCOUNT_NOT_FOUND")
        try:
            auth = open_account_session(account, cipher, settings)
        except CookieCipherError as exc:
            raise ClassroomError(str(exc), code="COOKIE_INVALID") from exc
        try:
            auth.trace = get_trace(settings, account_id, lesson_id)
            data = Lesson(auth).fetch_presentation(
                presentation_id, bearer_token
            )
            persist_session_cookies(db, account, auth, cipher)
        finally:
            auth.close()
    return normalize_presentation(data)


def _validate_image_url(url: str) -> None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    base_host = (urlparse(get_settings().upstream_base_url).hostname or "").lower()
    allow_local = host in {"127.0.0.1", "localhost"} and base_host in {
        "127.0.0.1",
        "localhost",
    }
    scheme_ok = parsed.scheme == "https" or (
        parsed.scheme == "http" and allow_local
    )
    if not scheme_ok or not _allowed_image_host(host, allow_local=allow_local):
        raise ClassroomError("PPT 图片地址不在白名单内", code="IMAGE_HOST_DENIED")


def _cache_lookup(url: str) -> tuple[bytes, str] | None:
    global _IMAGE_CACHE_BYTES
    now = time.monotonic()
    with _IMAGE_CACHE_LOCK:
        entry = _IMAGE_CACHE.get(url)
        if entry is None:
            return None
        created, content, content_type = entry
        if now - created > _IMAGE_CACHE_TTL:
            _IMAGE_CACHE.pop(url, None)
            _IMAGE_CACHE_BYTES -= len(content)
            return None
        _IMAGE_CACHE.move_to_end(url)
        return content, content_type


def _cache_store(url: str, content: bytes, content_type: str) -> None:
    global _IMAGE_CACHE_BYTES
    if len(content) > _IMAGE_CACHE_MAX_BYTES:
        return
    with _IMAGE_CACHE_LOCK:
        previous = _IMAGE_CACHE.pop(url, None)
        if previous is not None:
            _IMAGE_CACHE_BYTES -= len(previous[1])
        _IMAGE_CACHE[url] = (time.monotonic(), content, content_type)
        _IMAGE_CACHE_BYTES += len(content)
        while _IMAGE_CACHE_BYTES > _IMAGE_CACHE_MAX_BYTES and _IMAGE_CACHE:
            _, (_, old_content, _) = _IMAGE_CACHE.popitem(last=False)
            _IMAGE_CACHE_BYTES -= len(old_content)


def _looks_like_image(content: bytes) -> bool:
    return content.startswith(
        (
            b"\xff\xd8\xff",  # JPEG
            b"\x89PNG\r\n\x1a\n",  # PNG
            b"GIF8",  # GIF
            b"RIFF",  # WebP (starts RIFF)
            b"BM",  # BMP
        )
    )


def _download_image(client, url: str) -> tuple[bytes, str]:
    current = url
    for _ in range(4):
        try:
            response = client.get(current, timeout=30, follow_redirects=False)
            response.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            raise ClassroomError(f"PPT 图片请求失败：{exc}", code="IMAGE_FETCH") from exc
        if response.is_redirect:
            location = response.headers.get("location")
            if not location:
                raise ClassroomError("PPT 图片返回空重定向", code="IMAGE_REDIRECT")
            current = urljoin(current, location)
            _validate_image_url(current)
            continue
        content_type = (
            response.headers.get("content-type", "image/jpeg")
            .split(";")[0]
            .strip()
            .lower()
        )
        if not content_type.startswith("image/") and content_type not in {
            "application/octet-stream",
            "binary/octet-stream",
        }:
            raise ClassroomError("PPT 地址不是图片", code="IMAGE_TYPE")
        if len(response.content) > MAX_IMAGE_BYTES:
            raise ClassroomError("PPT 图片过大", code="IMAGE_TOO_LARGE")
        if not response.content:
            raise ClassroomError("PPT 图片为空", code="IMAGE_EMPTY")
        if not content_type.startswith("image/"):
            if not _looks_like_image(response.content):
                raise ClassroomError("PPT 地址不是图片", code="IMAGE_TYPE")
            content_type = "image/jpeg"
        return response.content, content_type
    raise ClassroomError("PPT 图片重定向次数过多", code="IMAGE_REDIRECT")


def fetch_images(
    account_id: int, urls: list[str], lesson_id: str = ""
) -> list[tuple[bytes, str]]:
    for url in urls:
        _validate_image_url(url)

    cached: dict[str, tuple[bytes, str]] = {}
    missing: list[str] = []
    for url in urls:
        hit = _cache_lookup(url)
        if hit is not None:
            cached[url] = hit
        elif url not in missing:
            missing.append(url)
    if not missing:
        return [cached[url] for url in urls]

    settings = get_settings()
    cipher = get_cipher()
    with SessionLocal() as db:
        account = db.get(Account, account_id)
        if account is None:
            raise ClassroomError("账号不存在", code="ACCOUNT_NOT_FOUND")
        try:
            auth = open_account_session(account, cipher, settings)
        except CookieCipherError as exc:
            raise ClassroomError(str(exc), code="COOKIE_INVALID") from exc
        try:
            auth.trace = get_trace(settings, account_id, lesson_id)
            workers = min(4, max(1, len(missing)))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                fetched = list(pool.map(lambda item: _download_image(auth.client, item), missing))
            for url, (content, content_type) in zip(missing, fetched, strict=True):
                _cache_store(url, content, content_type)
                cached[url] = (content, content_type)
            # 图片 CDN 不会轮换 Cookie；避免为每张 PPT 写一次数据库。
            return [cached[url] for url in urls]
        finally:
            auth.close()



def fetch_image(
    account_id: int, url: str, lesson_id: str = ""
) -> tuple[bytes, str]:
    return fetch_images(account_id, [url], lesson_id)[0]


def build_pdf(images: list[bytes]) -> bytes:
    if not images:
        raise ClassroomError("没有可导出的 PPT 页面", code="PDF_EMPTY")
    if len(images) > MAX_PDF_SLIDES:
        raise ClassroomError("PPT 页数过多，无法导出", code="PDF_TOO_MANY")
    pages: list[Image.Image] = []
    try:
        for raw in images:
            try:
                with Image.open(io.BytesIO(raw)) as image:
                    pages.append(image.convert("RGB").copy())
            except (UnidentifiedImageError, OSError) as exc:
                raise ClassroomError("PPT 图片无法解析", code="PDF_IMAGE") from exc
        buffer = io.BytesIO()
        pages[0].save(
            buffer,
            format="PDF",
            save_all=True,
            append_images=pages[1:],
            resolution=150,
        )
        return buffer.getvalue()
    finally:
        for page in pages:
            page.close()
