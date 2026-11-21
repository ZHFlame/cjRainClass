from __future__ import annotations

import secrets

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.db.models import User
from app.db.session import SessionLocal, get_db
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
    if not user.is_active:
        request.session.clear()
        raise HTTPException(status_code=403, detail="账号已被停用，请联系管理员")
    return user


def get_current_user_id(request: Request) -> int:
    """SSE 等长连接使用：校验后立刻释放数据库连接。"""
    uid = request.session.get("uid")
    if not uid:
        raise HTTPException(status_code=401, detail="未登录")
    with SessionLocal() as db:
        user = db.get(User, int(uid))
        if user is None:
            request.session.clear()
            raise HTTPException(status_code=401, detail="登录状态已失效")
        if not user.is_active:
            request.session.clear()
            raise HTTPException(status_code=403, detail="账号已被停用，请联系管理员")
    return int(uid)


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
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
