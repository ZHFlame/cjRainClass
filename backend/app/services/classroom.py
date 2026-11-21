from __future__ import annotations

import io
import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from PIL import Image, UnidentifiedImageError

from app.config import get_settings
from app.core.crypto import CookieCipher, CookieCipherError, get_cipher
from app.db.models import Account, CheckinRecord
from app.db.session import SessionLocal
from app.services.yuketang.classroom import normalize_presentation
from app.services.yuketang.lesson import Lesson
from app.services.yuketang.session import open_account_session, persist_session_cookies

log = logging.getLogger("rainclass.classroom")

MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_PDF_SLIDES = 300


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


def fetch_presentation(account_id: int, presentation_id: str, bearer_token: str) -> dict[str, Any]:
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


def fetch_images(account_id: int, urls: list[str]) -> list[tuple[bytes, str]]:
    for url in urls:
        _validate_image_url(url)
    settings = get_settings()
    cipher = get_cipher()
    results: list[tuple[bytes, str]] = []
    with SessionLocal() as db:
        account = db.get(Account, account_id)
        if account is None:
            raise ClassroomError("账号不存在", code="ACCOUNT_NOT_FOUND")
        try:
            auth = open_account_session(account, cipher, settings)
        except CookieCipherError as exc:
            raise ClassroomError(str(exc), code="COOKIE_INVALID") from exc
        try:
            for url in urls:
                response = auth.client.get(url, timeout=30, follow_redirects=False)
                if response.is_redirect:
                    raise ClassroomError("PPT 图片返回重定向", code="IMAGE_REDIRECT")
                response.raise_for_status()
                content_type = (
                    response.headers.get("content-type", "image/jpeg")
                    .split(";")[0]
                    .strip()
                    .lower()
                )
                if not content_type.startswith("image/"):
                    raise ClassroomError("PPT 地址不是图片", code="IMAGE_TYPE")
                if len(response.content) > MAX_IMAGE_BYTES:
                    raise ClassroomError("PPT 图片过大", code="IMAGE_TOO_LARGE")
                if not response.content:
                    raise ClassroomError("PPT 图片为空", code="IMAGE_EMPTY")
                results.append((response.content, content_type))
            persist_session_cookies(db, account, auth, cipher)
            return results
        finally:
            auth.close()


def fetch_image(account_id: int, url: str) -> tuple[bytes, str]:
    return fetch_images(account_id, [url])[0]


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
