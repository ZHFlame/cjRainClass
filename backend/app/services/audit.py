from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import AuditLog, User
from app.db.session import SessionLocal

log = logging.getLogger("rainclass.audit")

MAX_DETAIL_CHARS = 4000


def _payload(
    *,
    user_id: int | None,
    action: str,
    message: str,
    status: str,
    account_id: int | None,
    account_name: str | None,
    extra: dict[str, Any] | None,
    actor_name: str,
    actor_number: str,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "message": message[:500],
        "status": status,
        "actor": {
            "id": user_id,
            "name": actor_name,
            "student_number": actor_number,
        },
    }
    if account_id is not None or account_name:
        payload["account"] = {
            "id": account_id,
            "name": account_name or "",
        }
    if extra:
        payload["extra"] = extra
    return payload


def record_audit(
    *,
    user_id: int | None,
    action: str,
    message: str,
    status: str = "info",
    account_id: int | None = None,
    account_name: str | None = None,
    extra: dict[str, Any] | None = None,
    actor_name: str | None = None,
    actor_number: str | None = None,
    db: Session | None = None,
) -> None:
    """Best-effort audit write.

    调用方应在本操作自己的事务提交之后调用；这里会单独提交审计记录，
    审计失败只记日志，不影响登录、签到、答题等主流程。
    """
    actor_name = actor_name or ""
    actor_number = actor_number or ""
    try:
        if db is None:
            with SessionLocal() as session:
                actor = session.get(User, user_id) if user_id is not None else None
                if actor is not None:
                    actor_name = actor.name
                    actor_number = actor.username
                payload = _payload(
                    user_id=user_id,
                    action=action,
                    message=message,
                    status=status,
                    account_id=account_id,
                    account_name=account_name,
                    extra=extra,
                    actor_name=actor_name,
                    actor_number=actor_number,
                )
                session.add(
                    AuditLog(
                        user_id=user_id,
                        action=action,
                        detail=json.dumps(payload, ensure_ascii=False)[:MAX_DETAIL_CHARS],
                    )
                )
                session.commit()
            return

        if user_id is not None and (not actor_name or not actor_number):
            actor = db.get(User, user_id)
            if actor is not None:
                actor_name = actor.name
                actor_number = actor.username
        payload = _payload(
            user_id=user_id,
            action=action,
            message=message,
            status=status,
            account_id=account_id,
            account_name=account_name,
            extra=extra,
            actor_name=actor_name,
            actor_number=actor_number,
        )
        db.add(
            AuditLog(
                user_id=user_id,
                action=action,
                detail=json.dumps(payload, ensure_ascii=False)[:MAX_DETAIL_CHARS],
            )
        )
        db.commit()
    except Exception:  # noqa: BLE001
        log.exception("写入操作日志失败 action=%s user_id=%s", action, user_id)
