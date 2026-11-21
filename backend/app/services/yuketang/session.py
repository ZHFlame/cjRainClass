from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.crypto import CookieCipher
from app.db.base import utcnow
from app.db.models import Account
from app.services.accounts import AccountService
from app.services.yuketang.client import RainClassAuth


def open_account_session(
    account: Account, cipher: CookieCipher, settings
) -> RainClassAuth:
    auth = RainClassAuth(
        base_url=settings.upstream_base_url,
        uid=account.ykt_uid,
        timeout=settings.request_timeout,
    )
    auth.apply_cookies(cipher.decrypt(account.cookies_enc))
    return auth


def persist_session_cookies(
    db: Session,
    account: Account,
    auth: RainClassAuth,
    cipher: CookieCipher,
    *,
    commit: bool = True,
) -> bool:
    """把服务端轮换后的 Cookie 回写密文；有变化才写库。"""
    current = auth.export_cookies()
    if not current:
        return False
    service = AccountService(db, cipher)
    changed = service.update_cookies(account, current, commit=commit)
    if changed:
        account.last_verified_at = utcnow()
        if commit:
            db.commit()
        else:
            db.flush()
    return changed
