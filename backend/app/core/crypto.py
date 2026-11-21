from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.config import get_settings


class CookieCipherError(RuntimeError):
    """Cookie 密文无法解密（密钥变更或数据损坏）。"""


class CookieCipher:
    """用 Fernet 加密账号 Cookie，数据库里只保存密文。"""

    def __init__(self, key: str | bytes):
        raw = key.encode() if isinstance(key, str) else key
        self._fernet = MultiFernet([Fernet(raw)])

    def encrypt(self, cookies: dict[str, Any]) -> str:
        if not isinstance(cookies, dict) or not cookies:
            raise ValueError("cookies 为空，无法加密")
        payload = json.dumps(
            cookies, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        return self._fernet.encrypt(payload).decode("utf-8")

    def decrypt(self, token: str) -> dict[str, Any]:
        try:
            payload = self._fernet.decrypt(str(token).encode("utf-8"))
            data = json.loads(payload.decode("utf-8"))
        except (InvalidToken, ValueError, TypeError) as exc:
            raise CookieCipherError("Cookie 密文无法解密，请重新扫码登录") from exc
        if not isinstance(data, dict):
            raise CookieCipherError("Cookie 密文格式不正确")
        return data


@lru_cache
def get_cipher() -> CookieCipher:
    return CookieCipher(get_settings().encryption_key)
