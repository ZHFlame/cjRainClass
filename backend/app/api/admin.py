from __future__ import annotations

import json
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require_admin, require_csrf
from app.core.security import hash_password
from app.db.models import (
    Account,
    AuditLog,
    CheckinRecord,
    ClassroomAnswer,
    User,
)
from app.db.session import get_db
from app.schemas.admin import AdminLogOut
from app.schemas.auth import UserCreateRequest, UserOut, UserUpdateRequest
from app.services.audit import record_audit

router = APIRouter(prefix="/api/admin", tags=["admin"])
log = logging.getLogger("rainclass.admin")


ACTION_LABELS = {
    "auth.login": "登录",
    "auth.login_failed": "登录失败",
    "auth.logout": "退出登录",
    "auth.password_change": "修改密码",
    "admin.setup": "初始化管理员",
    "account.add": "添加雨课堂账号",
    "account.add_rejected": "拒绝添加未授权账号",
    "account.delete": "删除雨课堂账号",
    "account.verify": "校验账号会话",
    "plan.join": "加入巡课计划",
    "plan.leave": "退出巡课计划",
    "plan.run": "巡课执行",
    "admin.user_create": "创建用户",
    "admin.user_update": "更新用户",
    "admin.user_delete": "删除用户",
}

PROBLEM_LABELS = {
    1: "单选题",
    2: "多选题",
    3: "投票题",
    4: "填空题",
    5: "简答题",
}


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


def _audit_payload(detail: str) -> tuple[dict, dict, dict]:
    """兼容旧的纯文本 detail 和新的 JSON detail。"""
    text = (detail or "").strip()
    if not text.startswith("{"):
        return {}, {}, {}
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return {}, {}, {}
    if not isinstance(payload, dict):
        return {}, {}, {}
    account = payload.get("account") if isinstance(payload.get("account"), dict) else {}
    actor = payload.get("actor") if isinstance(payload.get("actor"), dict) else {}
    return payload, account, actor


def _audit_item(row: AuditLog, user: User | None) -> AdminLogOut:
    payload, account, actor = _audit_payload(row.detail)
    actor_name = user.name if user is not None else str(actor.get("name") or "已删除用户")
    actor_number = (
        user.username if user is not None else str(actor.get("student_number") or "")
    )
    message = str(payload.get("message") or row.detail or "")
    status = str(payload.get("status") or "info")
    # 历史记录里“没有进行中的课堂”曾被标记为 warning；展示时按普通记录处理。
    if row.action == "plan.run" and "当前没有进行中的课堂" in message:
        status = "info"
    return AdminLogOut(
        id=f"audit-{row.id}",
        kind="audit",
        action=row.action,
        label=ACTION_LABELS.get(row.action, row.action),
        status=status,
        user_id=row.user_id,
        user_name=actor_name,
        student_number=actor_number,
        account_id=account.get("id") if account else None,
        account_name=account.get("name") if account else None,
        message=message,
        created_at=row.created_at,
    )


def _checkin_message(record: CheckinRecord) -> str:
    if not record.request_ok:
        return record.error_message or "签到失败"
    if record.attend_status is True:
        return "签到成功，考勤已计入"
    if record.attend_status is False:
        return "签到已提交，考勤未计入"
    return "签到已提交，考勤待确认"


def _checkin_item(
    record: CheckinRecord, account: Account | None, user: User | None
) -> AdminLogOut:
    if not record.request_ok:
        status = "danger"
    elif record.attend_status is True:
        status = "success"
    else:
        status = "warning"
    course = record.course_name or "未知课程"
    classroom = record.classroom_name or ""
    return AdminLogOut(
        id=f"checkin-{record.id}",
        kind="checkin",
        action="checkin",
        label="签到",
        status=status,
        user_id=record.user_id,
        user_name=user.name if user is not None else "已删除用户",
        student_number=user.username if user is not None else "",
        account_id=record.account_id,
        account_name=account.name if account is not None else None,
        message=f"{course} · {classroom}" if classroom else course,
        detail=record.error_message or _checkin_message(record),
        created_at=record.created_at,
    )


def _answer_item(
    record: ClassroomAnswer, account: Account | None, user: User | None
) -> AdminLogOut:
    problem_type = PROBLEM_LABELS.get(record.problem_type, "课堂题")
    detail_parts = [
        f"题目 {record.problem_id}",
        f"第 {record.attempt} 次提交",
        "补交" if record.late else "正常提交",
    ]
    if record.response_message:
        detail_parts.append(record.response_message)
    return AdminLogOut(
        id=f"answer-{record.id}",
        kind="answer",
        action="answer",
        label="答题",
        status="success" if record.success else "danger",
        user_id=record.user_id,
        user_name=user.name if user is not None else "已删除用户",
        student_number=user.username if user is not None else "",
        account_id=record.account_id,
        account_name=account.name if account is not None else None,
        message=f"{problem_type} · {'已提交' if record.success else '提交失败'}",
        detail=" · ".join(detail_parts),
        created_at=record.created_at,
    )


@router.get("/logs", response_model=list[AdminLogOut])
def list_activity_logs(
    user_id: int | None = None,
    kind: Literal["audit", "checkin", "answer"] | None = None,
    limit: int = 200,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[AdminLogOut]:
    """管理员查看所有用户的操作记录。

    审计日志、签到记录、答题记录分别存储；这里按时间合并成一个时间线，
    不额外复制数据，历史签到/答题也能立即看到。
    """
    limit = max(1, min(limit, 500))
    kinds = {kind} if kind else {"audit", "checkin", "answer"}
    items: list[AdminLogOut] = []

    if "audit" in kinds:
        query = select(AuditLog, User).outerjoin(
            User, User.id == AuditLog.user_id
        )
        if user_id is not None:
            query = query.where(AuditLog.user_id == user_id)
        query = query.order_by(AuditLog.created_at.desc()).limit(limit)
        for row, user in db.execute(query).all():
            items.append(_audit_item(row, user))

    if "checkin" in kinds:
        query = (
            select(CheckinRecord, Account, User)
            .outerjoin(Account, Account.id == CheckinRecord.account_id)
            .outerjoin(User, User.id == CheckinRecord.user_id)
        )
        if user_id is not None:
            query = query.where(CheckinRecord.user_id == user_id)
        query = query.order_by(CheckinRecord.created_at.desc()).limit(limit)
        for record, account, user in db.execute(query).all():
            items.append(_checkin_item(record, account, user))

    if "answer" in kinds:
        query = (
            select(ClassroomAnswer, Account, User)
            .outerjoin(Account, Account.id == ClassroomAnswer.account_id)
            .outerjoin(User, User.id == ClassroomAnswer.user_id)
        )
        if user_id is not None:
            query = query.where(ClassroomAnswer.user_id == user_id)
        query = query.order_by(ClassroomAnswer.created_at.desc()).limit(limit)
        for record, account, user in db.execute(query).all():
            items.append(_answer_item(record, account, user))

    items.sort(key=lambda item: item.created_at, reverse=True)
    return items[:limit]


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
    record_audit(
        user_id=admin.id,
        action="admin.user_create",
        message=f"创建用户「{user.name}」（{user.username}）",
        status="success",
        extra={"target_user_id": user.id},
        db=db,
    )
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
    record_audit(
        user_id=admin.id,
        action="admin.user_update",
        message=f"更新用户「{user.name}」（{user.username}）",
        status="info",
        extra={"target_user_id": user.id},
        db=db,
    )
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
    target_id = user.id
    target_name = user.name
    target_number = user.username
    db.delete(user)
    db.commit()
    record_audit(
        user_id=admin.id,
        action="admin.user_delete",
        message=f"删除用户「{target_name}」（{target_number}）",
        status="warning",
        extra={"target_user_id": target_id},
        db=db,
    )
    log.info("管理员删除用户 user_id=%s student_number=%s", target_id, target_number)
    return Response(status_code=204)
