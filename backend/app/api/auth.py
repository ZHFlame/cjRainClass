from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_csrf
from app.core.security import (
    LoginRateLimiter,
    hash_password,
    needs_rehash,
    new_csrf_token,
    verify_password,
)
from app.db.base import utcnow
from app.db.models import User
from app.db.session import get_db
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    MeOut,
    SetupRequest,
    SetupStatus,
)
from app.services.audit import record_audit

router = APIRouter(tags=["auth"])
log = logging.getLogger("rainclass.auth")
limiter = LoginRateLimiter()


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _start_session(request: Request, user: User) -> MeOut:
    request.session.clear()
    request.session["uid"] = user.id
    csrf = new_csrf_token()
    request.session["csrf"] = csrf
    return MeOut(
        id=user.id,
        name=user.name,
        student_number=user.student_number,
        role=user.role,
        csrf_token=csrf,
    )


@router.get("/api/setup/status", response_model=SetupStatus)
def setup_status(db: Session = Depends(get_db)) -> SetupStatus:
    has_user = db.scalar(select(User.id).limit(1)) is not None
    return SetupStatus(initialized=has_user)


@router.post("/api/setup", response_model=MeOut)
def setup(
    payload: SetupRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> MeOut:
    if db.scalar(select(User.id).limit(1)) is not None:
        raise HTTPException(status_code=409, detail="系统已经初始化，请直接登录")

    user = User(
        username=payload.student_number,
        name=payload.name,
        password_hash=hash_password(payload.password),
        role="admin",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    record_audit(
        user_id=user.id,
        action="admin.setup",
        message="初始化管理员账号",
        status="success",
        db=db,
    )
    log.info("管理员初始化完成 student_number=%s", user.student_number)
    return _start_session(request, user)


@router.post("/api/auth/login", response_model=MeOut)
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> MeOut:
    key = _client_key(request)
    try:
        limiter.ensure_allowed(key)
    except PermissionError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc

    user = db.scalar(
        select(User).where(User.username == payload.student_number.strip())
    )
    if user is None or not verify_password(user.password_hash, payload.password):
        limiter.record_failure(key)
        if user is not None:
            record_audit(
                user_id=user.id,
                action="auth.login_failed",
                message=f"登录失败：密码错误（IP {key}）",
                status="danger",
            )
        raise HTTPException(status_code=401, detail="学号或密码错误")
    if not user.is_active:
        limiter.record_failure(key)
        record_audit(
            user_id=user.id,
            action="auth.login_failed",
            message=f"登录失败：账号已停用（IP {key}）",
            status="danger",
        )
        raise HTTPException(status_code=403, detail="账号已被停用，请联系管理员")

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)
    user.last_login_at = utcnow()
    db.commit()
    record_audit(
        user_id=user.id,
        action="auth.login",
        message=f"登录成功（IP {key}）",
        status="success",
        db=db,
    )

    limiter.reset(key)
    log.info("用户登录成功 student_number=%s role=%s", user.student_number, user.role)
    return _start_session(request, user)


@router.post("/api/auth/logout")
def logout(
    request: Request,
    user: User = Depends(require_csrf),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    request.session.clear()
    record_audit(
        user_id=user.id,
        action="auth.logout",
        message="退出登录",
        status="info",
        db=db,
    )
    return {"status": "ok"}


@router.get("/api/auth/me", response_model=MeOut)
def me(
    request: Request, user: User = Depends(get_current_user)
) -> MeOut:
    csrf = request.session.get("csrf")
    if not csrf:
        csrf = new_csrf_token()
        request.session["csrf"] = csrf
    return MeOut(
        id=user.id,
        name=user.name,
        student_number=user.student_number,
        role=user.role,
        csrf_token=csrf,
    )


@router.post("/api/auth/password")
def change_password(
    payload: ChangePasswordRequest,
    user: User = Depends(require_csrf),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    if not verify_password(user.password_hash, payload.old_password):
        raise HTTPException(status_code=400, detail="原密码不正确")
    user.password_hash = hash_password(payload.new_password)
    db.commit()
    record_audit(
        user_id=user.id,
        action="auth.password_change",
        message="修改登录密码",
        status="success",
        db=db,
    )
    log.info("用户修改密码 student_number=%s", user.student_number)
    return {"status": "ok"}
