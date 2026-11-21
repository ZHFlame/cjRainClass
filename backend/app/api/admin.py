from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require_admin, require_csrf
from app.core.security import hash_password
from app.db.models import User
from app.db.session import get_db
from app.schemas.auth import UserCreateRequest, UserOut, UserUpdateRequest

router = APIRouter(prefix="/api/admin", tags=["admin"])
log = logging.getLogger("rainclass.admin")


def _get_user(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user


@router.get("/users", response_model=list[UserOut])
def list_users(
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[UserOut]:
    users = db.scalars(select(User).order_by(User.created_at.asc())).all()
    return [UserOut.model_validate(user) for user in users]


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(
    payload: UserCreateRequest,
    admin: User = Depends(require_admin),
    _: User = Depends(require_csrf),
    db: Session = Depends(get_db),
) -> UserOut:
    exists = db.scalar(
        select(User).where(User.username == payload.student_number)
    )
    if exists is not None:
        raise HTTPException(status_code=409, detail="该学号已存在")

    user = User(
        username=payload.student_number,
        name=payload.name,
        password_hash=hash_password(payload.password),
        role="user",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    log.info("管理员创建用户 student_number=%s", user.student_number)
    return UserOut.model_validate(user)


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    payload: UserUpdateRequest,
    admin: User = Depends(require_admin),
    _: User = Depends(require_csrf),
    db: Session = Depends(get_db),
) -> UserOut:
    user = _get_user(db, user_id)

    if payload.student_number is not None and payload.student_number != user.username:
        exists = db.scalar(
            select(User).where(
                User.username == payload.student_number, User.id != user.id
            )
        )
        if exists is not None:
            raise HTTPException(status_code=409, detail="该学号已存在")
        user.username = payload.student_number

    if payload.name is not None:
        user.name = payload.name
    if payload.password:
        user.password_hash = hash_password(payload.password)
    if payload.is_active is not None:
        if user.id == admin.id and not payload.is_active:
            raise HTTPException(status_code=400, detail="不能停用当前登录的管理员账号")
        user.is_active = payload.is_active

    db.commit()
    db.refresh(user)
    log.info("管理员更新用户 user_id=%s student_number=%s", user.id, user.student_number)
    return UserOut.model_validate(user)


@router.delete("/users/{user_id}", status_code=204)
def delete_user(
    user_id: int,
    admin: User = Depends(require_admin),
    _: User = Depends(require_csrf),
    db: Session = Depends(get_db),
) -> Response:
    user = _get_user(db, user_id)
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="不能删除当前登录的管理员账号")
    db.delete(user)
    db.commit()
    log.info("管理员删除用户 user_id=%s student_number=%s", user.id, user.student_number)
    return Response(status_code=204)
