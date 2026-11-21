from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

_locks: dict[int, threading.Lock] = {}
_guard = threading.Lock()


@contextmanager
def account_lock(account_id: int) -> Iterator[None]:
    """同一账号的请求串行化，避免 Cookie 轮换互相覆盖。"""
    with _guard:
        lock = _locks.setdefault(account_id, threading.Lock())
    with lock:
        yield
