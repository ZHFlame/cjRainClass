from __future__ import annotations

from app.core.crypto import CookieCipher, CookieCipherError
from app.core.logging import redact

KEY = "z4MQuWcqktoW2FClhQOJ-Xyrq3UIc-VgolcRzBD56_s="
OTHER_KEY = "9Ai35Eo46P_RX7afdRuk1rFCAqkQuqXSllNrg-ituTc="


def test_cookie_cipher_roundtrip_and_no_plaintext() -> None:
    cipher = CookieCipher(KEY)
    cookies = {"sessionid": "super-secret-session", "csrftoken": "csrf-value"}
    token = cipher.encrypt(cookies)

    assert "super-secret-session" not in token
    assert cipher.decrypt(token) == cookies


def test_cookie_cipher_wrong_key() -> None:
    cipher = CookieCipher(KEY)
    other = CookieCipher(OTHER_KEY)
    token = cipher.encrypt({"sessionid": "x"})
    try:
        other.decrypt(token)
    except CookieCipherError:
        pass
    else:
        raise AssertionError("错误密钥应当解密失败")


def test_redact_hides_tokens() -> None:
    text = 'token":"eyJhbGciOiJIUzI1NiJ9.payload", sessionid=abc123, phoneNumber":"13800138000"'
    masked = redact(text)
    assert "eyJhbGciOiJIUzI1NiJ9.payload" not in masked
    assert "abc123" not in masked
    assert "13800138000" not in masked
    assert "<redacted>" in masked
