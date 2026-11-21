from __future__ import annotations

import secrets

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.db.models import User
from app.db.session import get_db
from app.services.qr_login import QrLoginManager


def get_current_user(
    request: Request, db: Session = Depends(get_db)
) -> User:
    uid = request.session.get("uid")
    if not uid:
        raise HTTPException(status_code=401, detail="未登录")
    user = db.get(User, int(uid))
    if user is None:
        request.session.clear()
        raise HTTPException(status_code=401, detail="登录状态已失效")
    return user


def require_csrf(
    request: Request, user: User = Depends(get_current_user)
) -> User:
    expected = request.session.get("csrf")
    supplied = request.headers.get("x-csrf-token")
    if not expected or not supplied or not secrets.compare_digest(
        str(expected), str(supplied)
    ):
        raise HTTPException(status_code=403, detail="CSRF 校验失败，请刷新页面后重试")
    return user


def get_qr_manager(request: Request) -> QrLoginManager:
    return request.app.state.qr_manager
