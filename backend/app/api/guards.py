from __future__ import annotations

from fastapi import HTTPException

from app.db.models import Account, User
from app.services.account_access import account_authorization_error


def ensure_account_authorized(user: User, account: Account) -> None:
    message = account_authorization_error(user, account)
    if message:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "YKT_ACCOUNT_UNAUTHORIZED",
                "message": message,
            },
        )
