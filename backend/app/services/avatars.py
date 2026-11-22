from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

log = logging.getLogger("rainclass.avatars")

_MAX_AVATAR_BYTES = 2 * 1024 * 1024
_CACHE_TTL_SECONDS = 60 * 60
_CACHE_MAX_BYTES = 16 * 1024 * 1024
_CACHE: OrderedDict[str, tuple[float, bytes, str]] = OrderedDict()
_CACHE_BYTES = 0
_CACHE_LOCK = threading.Lock()


class AvatarError(RuntimeError):
    pass


def _allowed_host(host: str) -> bool:
    host = (host or "").lower()
    return (
        host == "yuketang.cn"
        or host.endswith(".yuketang.cn")
        or host == "p.ananas.chaoxing.com"
        or host == "p.cldisk.com"
    )


def normalize_avatar_url(value: str | None) -> str | None:
    """把雨课堂 CDN 头像规范成 https URL；不信任任意外部地址。"""
    text = str(value or "").strip()
    if not text:
        return None
    if text.startswith("//"):
        text = f"https:{text}"
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if not _allowed_host(host):
        return None
    if parts.scheme == "http":
        parts = parts._replace(scheme="https")
    if parts.scheme != "https":
        return None
    return urlunsplit(parts)


def _cache_get(url: str) -> tuple[bytes, str] | None:
    global _CACHE_BYTES
    now = time.monotonic()
    with _CACHE_LOCK:
        item = _CACHE.get(url)
        if item is None:
            return None
        created, content, content_type = item
        if now - created > _CACHE_TTL_SECONDS:
            _CACHE.pop(url, None)
            _CACHE_BYTES -= len(content)
            return None
        _CACHE.move_to_end(url)
        return content, content_type


def _cache_put(url: str, content: bytes, content_type: str) -> None:
    global _CACHE_BYTES
    if len(content) > _CACHE_MAX_BYTES:
        return
    with _CACHE_LOCK:
        old = _CACHE.pop(url, None)
        if old is not None:
            _CACHE_BYTES -= len(old[1])
        _CACHE[url] = (time.monotonic(), content, content_type)
        _CACHE_BYTES += len(content)
        while _CACHE_BYTES > _CACHE_MAX_BYTES and _CACHE:
            _, (_, old_content, _) = _CACHE.popitem(last=False)
            _CACHE_BYTES -= len(old_content)


def _image_type(content_type: str, content: bytes) -> str | None:
    content_type = content_type.split(";")[0].strip().lower()
    if content_type.startswith("image/"):
        return content_type
    if content_type in {"application/octet-stream", "binary/octet-stream"}:
        if content.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if content.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if content.startswith(b"GIF8"):
            return "image/gif"
        if content.startswith(b"RIFF"):
            return "image/webp"
    return None


def fetch_avatar(url: str | None) -> tuple[bytes, str]:
    """代理雨课堂头像 CDN；不携带账号 Cookie，避免把登录态发给 CDN。"""
    normalized = normalize_avatar_url(url)
    if not normalized:
        raise AvatarError("头像地址不在白名单内")
    cached = _cache_get(normalized)
    if cached is not None:
        return cached

    current = normalized
    with httpx.Client(
        timeout=15,
        follow_redirects=False,
        headers={"User-Agent": "Mozilla/5.0 (compatible; RainClass/0.1)"},
    ) as client:
        for _ in range(4):
            try:
                response = client.get(current)
            except httpx.HTTPError as exc:
                raise AvatarError(f"头像请求失败: {exc}") from exc
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    raise AvatarError("头像重定向缺少地址")
                current = normalize_avatar_url(urljoin(current, location)) or ""
                if not current:
                    raise AvatarError("头像重定向到非白名单地址")
                continue
            if response.status_code >= 400:
                raise AvatarError(f"头像返回 HTTP {response.status_code}")
            content = response.content
            if not content:
                raise AvatarError("头像为空")
            if len(content) > _MAX_AVATAR_BYTES:
                raise AvatarError("头像过大")
            content_type = _image_type(
                response.headers.get("content-type", ""), content
            )
            if content_type is None:
                raise AvatarError("头像返回的不是图片")
            _cache_put(normalized, content, content_type)
            return content, content_type
    raise AvatarError("头像重定向次数过多")
