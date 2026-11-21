from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler

from app.config import Settings

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?i)(token|qrcode|qrcontent|sessionid|csrftoken|sid|authorization|"
            r"cookie|x-csrftoken|x-uid|set-cookie)"
            r"([\"']?\s*[:=]\s*[\"']?)([^\"',\s}]+)"
        ),
        r"\1\2<redacted>",
    ),
    (
        re.compile(r"(?i)(phonenumber|phone|mobile)([\"']?\s*[:=]\s*[\"']?)(\d{5,})"),
        r"\1\2<redacted>",
    ),
)


def redact(text: str) -> str:
    """把日志里的 token / sessionid / cookie / 手机号替换成占位符。"""
    if not text:
        return text
    result = str(text)
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(str(record.msg))
        if record.args:
            record.args = tuple(
                redact(arg) if isinstance(arg, str) else arg for arg in record.args
            )
        return True


def configure_logging(settings: Settings) -> None:
    logger = logging.getLogger("rainclass")
    if logger.handlers:
        return

    logger.setLevel(getattr(logging, settings.log_level.upper(), logging.INFO))
    logger.propagate = False

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    redacting = RedactingFilter()

    log_file = settings.data_dir / "logs" / "app.log"
    file_handler = RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=10, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redacting)
    logger.addHandler(file_handler)

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    console.addFilter(redacting)
    logger.addHandler(console)

    # 上游请求细节由 rainclass.yuketang 自己按需记录，避免 httpx 把完整 URL 打出来。
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
