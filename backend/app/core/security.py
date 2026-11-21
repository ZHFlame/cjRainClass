from __future__ import annotations

import secrets
import threading
import time
from collections import defaultdict, deque

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


class LoginRateLimiter:
    """单进程内的登录失败限流，够个人自托管使用。"""

    def __init__(self, max_failures: int = 8, window_seconds: int = 300):
        self._max_failures = max_failures
        self._window = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        bucket = self._failures[key]
        while bucket and now - bucket[0] > self._window:
            bucket.popleft()
        return bucket

    def ensure_allowed(self, key: str) -> None:
        now = time.time()
        with self._lock:
            bucket = self._prune(key, now)
            if len(bucket) >= self._max_failures:
                retry_after = int(self._window - (now - bucket[0])) + 1
                raise PermissionError(f"登录尝试过多，请 {retry_after} 秒后再试")

    def record_failure(self, key: str) -> None:
        now = time.time()
        with self._lock:
            self._prune(key, now).append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)
