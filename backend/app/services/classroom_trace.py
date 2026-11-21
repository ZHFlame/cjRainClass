from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.config import Settings
from app.core.logging import redact as redact_text

log = logging.getLogger("rainclass.classroom_trace")

_MAX_TEXT = 8 * 1024 * 1024
_ANSWER_KEYS = {
    "answer",
    "answers",
    "correctanswer",
    "correctanswers",
    "correct_answer",
}
_TEXT_ANSWER_KEYS = {"result", "content", "text"}
_SENSITIVE_KEYS = {
    "auth",
    "authorization",
    "bearer",
    "cookie",
    "csrftoken",
    "email",
    "lesson_token",
    "lessontoken",
    "mobile",
    "name",
    "openid",
    "password",
    "phone",
    "sessionid",
    "setauth",
    "setcookie",
    "studentnumber",
    "student_number",
    "token",
    "uid",
    "unionid",
    "userid",
    "user_id",
    "x-csrf-token",
    "x-uid",
    "xcsrftoken",
    "xuid",
}
_URL_SECRET_KEYS = {
    "auth",
    "authorization",
    "code",
    "csrftoken",
    "lesson_token",
    "lessontoken",
    "sessionid",
    "state",
    "token",
    "x-csrf-token",
}
_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg")


def _normalize_key(key: str) -> str:
    return re.sub(r"[\s_-]+", "", str(key)).lower()


def _redact_url(value: str) -> str:
    try:
        parts = urlsplit(value)
    except ValueError:
        return "<redacted:url>"
    query = []
    for key, item in parse_qsl(parts.query, keep_blank_values=True):
        if _normalize_key(key) in _URL_SECRET_KEYS:
            query.append((key, "<redacted>"))
        else:
            query.append((key, item))
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(query, doseq=True), "")
    )


def _redact_answer(value: Any) -> Any:
    if isinstance(value, str):
        return f"<redacted:text len={len(value)}>"
    if isinstance(value, list):
        return [_redact_answer(item) for item in value]
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            normalized = _normalize_key(key)
            if normalized in {"pic", "thumb", "url", "src"} and isinstance(item, str):
                result[key] = _redact_url(item)
            elif normalized in _SENSITIVE_KEYS:
                result[key] = "<redacted>"
            else:
                result[key] = _redact_answer(item)
        return result
    return value


def redact_value(value: Any, key: str = "") -> Any:
    """保留协议结构，替换身份凭据/答案正文；用于可安全分享的 trace。"""
    normalized = _normalize_key(key)
    if normalized in _SENSITIVE_KEYS:
        return "<redacted>"
    if normalized in _ANSWER_KEYS or normalized in _TEXT_ANSWER_KEYS:
        return _redact_answer(value)
    if isinstance(value, dict):
        return {
            item_key: redact_value(item, item_key)
            for item_key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        if value.startswith(("http://", "https://")):
            return _redact_url(value)
        return redact_text(value)[:20_000]
    return value


def _jsonable(raw: bytes | str | None) -> Any:
    if raw is None:
        return None
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            return {"_type": "bytes", "size": len(raw)}
    text = raw.strip()
    if not text:
        return ""
    if len(text) > _MAX_TEXT:
        return {"_type": "text", "_truncated": True, "size": len(text), "head": text[:500_000]}
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


def _looks_image(content_type: str, url: str) -> bool:
    content_type = content_type.lower()
    if content_type.startswith("image/"):
        return True
    return urlsplit(url).path.lower().endswith(_IMAGE_SUFFIXES)


class ClassroomTrace:
    def __init__(self, settings: Settings, account_id: int, lesson_id: str):
        stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
        safe_lesson = re.sub(r"[^0-9A-Za-z_.-]+", "_", str(lesson_id))[:80] or "lesson"
        root = Path(settings.classroom_trace_dir or (settings.data_dir / "classroom-trace"))
        self.directory = root / f"{stamp}-account{account_id}-{safe_lesson}"
        self.directory.mkdir(parents=True, exist_ok=True)
        try:
            self.directory.chmod(0o700)
        except OSError:
            pass
        self._lock = threading.Lock()
        self._meta = {
            "account_id": account_id,
            "lesson_id": lesson_id,
            "started_at": datetime.now(UTC).isoformat(),
            "app_version": settings.version,
            "upstream_base_url": settings.upstream_base_url,
        }
        self._write("meta.json", self._meta)
        log.info("课堂 trace 已启用: %s", self.directory)

    def _write(self, filename: str, payload: Any) -> None:
        line = json.dumps(payload, ensure_ascii=False, default=str)
        path = self.directory / filename
        try:
            with self._lock:
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
                try:
                    path.chmod(0o600)
                except OSError:
                    pass
        except OSError:
            log.warning("课堂 trace 写入失败: %s", path)

    def _event(self, filename: str, kind: str, payload: dict[str, Any]) -> None:
        self._write(
            filename,
            {
                "ts": datetime.now(UTC).isoformat(),
                "kind": kind,
                **payload,
            },
        )

    def http_request(
        self,
        request_id: str,
        method: str,
        url: str,
        headers: dict[str, str],
        content: bytes,
        content_type: str,
    ) -> None:
        body: Any
        if content and (
            "json" in content_type or content_type.startswith("text/")
        ):
            body = _jsonable(content)
        elif content:
            body = {"_type": "binary", "size": len(content), "content_type": content_type}
        else:
            body = None
        self._event(
            "http.jsonl",
            "request",
            {
                "id": request_id,
                "method": method,
                "url": _redact_url(url),
                "headers": redact_value(headers),
                "body": redact_value(body),
            },
        )

    def http_response(
        self,
        request_id: str,
        method: str,
        url: str,
        status: int,
        headers: dict[str, str],
        content: bytes,
        content_type: str,
        elapsed: float | None = None,
        history: list[str] | None = None,
    ) -> None:
        if _looks_image(content_type, url):
            body: Any = {
                "_type": "image",
                "size": len(content),
                "content_type": content_type,
            }
        else:
            body = redact_value(_jsonable(content))
        self._event(
            "http.jsonl",
            "response",
            {
                "id": request_id,
                "method": method,
                "url": _redact_url(url),
                "status": status,
                "headers": redact_value(headers),
                "body": body,
                "elapsed_ms": int(elapsed * 1000) if elapsed is not None else None,
                "redirects": [_redact_url(item) for item in history or []],
            },
        )

    def ws(self, direction: str, payload: Any) -> None:
        if isinstance(payload, (bytes, bytearray)):
            body: Any = {"_type": "bytes", "size": len(payload)}
        elif isinstance(payload, str):
            body = redact_value(_jsonable(payload))
        else:
            body = redact_value(payload)
        self._event("ws.jsonl", direction, {"payload": body})

    def note(self, kind: str, message: str) -> None:
        self._event("meta.jsonl", kind, {"message": redact_text(str(message))[:4000]})

    def frontend(
        self, session_id: str, event: str, data: Any, ts: int | None = None
    ) -> None:
        self._event(
            "frontend.jsonl",
            "event",
            {
                "session_id": session_id,
                "event": event[:80],
                "ts_client": ts,
                "data": redact_value(data),
            },
        )


_TRACES: dict[tuple[str, int, str], ClassroomTrace] = {}
_TRACES_LOCK = threading.Lock()


def get_trace(
    settings: Settings, account_id: int, lesson_id: str
) -> ClassroomTrace | None:
    if not getattr(settings, "classroom_trace", False):
        return None
    trace_dir = getattr(settings, "classroom_trace_dir", None)
    key = (str(trace_dir), int(account_id), str(lesson_id))
    with _TRACES_LOCK:
        trace = _TRACES.get(key)
        if trace is None:
            try:
                trace = ClassroomTrace(settings, account_id, lesson_id)
            except OSError:
                log.exception("课堂 trace 初始化失败")
                return None
            _TRACES[key] = trace
        return trace


def new_request_id() -> str:
    return uuid.uuid4().hex[:16]
