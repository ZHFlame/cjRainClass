from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.crypto import CookieCipher, CookieCipherError
from app.db.base import utcnow
from app.db.models import Account, User
from app.services.account_access import authorization_error_for_number
from app.services.avatars import normalize_avatar_url


def _first(info: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = info.get(key)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def _profile(info: dict[str, Any]) -> dict[str, Any]:
    nested = info.get("user_profile")
    return nested if isinstance(nested, dict) else {}


def _account_fields(
    info: dict[str, Any],
) -> tuple[str, str, str | None, str | None, str | None]:
    profile = _profile(info)
    merged = {**profile, **info}
    ykt_uid = _first(merged, "id", "user_id", "uid", "schoolNumber")
    name = _first(merged, "name", "nickname", "realName") or "未知用户"
    school_number = _first(merged, "schoolNumber", "number", "studentNumber") or None
    school = _first(merged, "school", "schoolName") or None
    avatar_url = normalize_avatar_url(
        _first(merged, "avatar", "avatarUrl", "headImg", "headimg", "portrait", "photo")
    )
    return ykt_uid, name, school_number, school, avatar_url


class AccountService:
    def __init__(self, db: Session, cipher: CookieCipher):
        self.db = db
        self.cipher = cipher

    def list(self, user_id: int) -> list[Account]:
        return list(
            self.db.scalars(
                select(Account)
                .where(Account.user_id == user_id)
                .order_by(Account.created_at.desc())
            )
        )

    def get_owned(self, user_id: int, account_id: int) -> Account | None:
        return self.db.scalar(
            select(Account).where(
                Account.id == account_id, Account.user_id == user_id
            )
        )

    def save_login(
        self, user: User, info: dict[str, Any], cookies: dict[str, Any]
    ) -> Account:
        ykt_uid, name, school_number, school, avatar_url = _account_fields(info)
        if not ykt_uid:
            raise ValueError("登录信息里缺少用户 ID，无法保存账号")
        if not cookies:
            raise ValueError("登录成功但没有拿到 Cookie")
        error = authorization_error_for_number(user, school_number)
        if error:
            raise PermissionError(error)

        account = self.db.scalar(
            select(Account).where(
                Account.user_id == user.id, Account.ykt_uid == ykt_uid
            )
        )
        if account is None:
            account = Account(user_id=user.id, ykt_uid=ykt_uid)
            self.db.add(account)

        account.name = name
        account.school_number = school_number
        account.school = school
        account.avatar_url = avatar_url
        account.cookies_enc = self.cipher.encrypt(dict(cookies))
        account.status = "active"
        account.last_verified_at = utcnow()
        self.db.commit()
        self.db.refresh(account)
        return account

    def update_profile(self, account: Account, info: dict[str, Any]) -> None:
        ykt_uid, name, school_number, school, avatar_url = _account_fields(info)
        if ykt_uid:
            account.ykt_uid = ykt_uid
        account.name = name
        # 上游偶发不返回学号时保留已知值，避免把已校验账号误判为未授权。
        account.school_number = school_number or account.school_number
        account.school = school
        if avatar_url:
            account.avatar_url = avatar_url
        account.status = "active"
        account.last_verified_at = utcnow()
        self.db.commit()

    def cookies(self, account: Account) -> dict[str, Any]:
        return self.cipher.decrypt(account.cookies_enc)

    def update_cookies(
        self, account: Account, cookies: dict[str, Any], commit: bool = True
    ) -> bool:
        if not cookies:
            return False
        try:
            previous = self.cipher.decrypt(account.cookies_enc)
        except CookieCipherError:
            previous = {}
        if previous == cookies:
            return False
        account.cookies_enc = self.cipher.encrypt(dict(cookies))
        if commit:
            self.db.commit()
        else:
            self.db.flush()
        return True

    def mark_expired(self, account: Account) -> None:
        if account.status != "expired":
            account.status = "expired"
            self.db.commit()

    def delete(self, account: Account) -> None:
        self.db.delete(account)
        self.db.commit()
