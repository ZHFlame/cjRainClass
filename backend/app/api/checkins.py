from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_csrf
from app.api.errors import ykt_http_error
from app.api.guards import ensure_account_authorized
from app.config import get_settings
from app.core.crypto import CookieCipherError, get_cipher
from app.db.base import utcnow
from app.db.models import Account, CheckinRecord, User
from app.db.session import get_db
from app.schemas.auth import CheckinOut, CheckinRequest
from app.services.accounts import AccountService
from app.services.classroom import save_credentials
from app.services.classroom_trace import get_trace
from app.services.locks import account_lock
from app.services.readback import apply_attend, schedule_readback
from app.services.yuketang.errors import (
    CheckinError,
    is_dynamic_qr_error,
    is_session_expired,
)
from app.services.yuketang.lesson import Lesson
from app.services.yuketang.session import open_account_session, persist_session_cookies

router = APIRouter(tags=["checkins"])
log = logging.getLogger("rainclass.checkins")


def _message(record: CheckinRecord) -> str:
    if not record.request_ok:
        return record.error_message or "签到失败"
    if record.attend_status is True:
        if record.error_message:
            return f"考勤已计入；最近一次回读失败：{record.error_message}"
        return "签到成功，考勤已计入"
    if record.attend_status is False:
        if record.error_message:
            return f"考勤尚未计入；最近一次回读失败：{record.error_message}"
        return "签到请求已接受，考勤尚未计入，系统会自动继续回读"
    if record.error_message:
        return f"签到请求已提交，考勤暂未回读成功，系统会自动重试：{record.error_message}"
    return "签到请求已接受，正在自动回读考勤"


def _to_out(
    record: CheckinRecord, *, already: bool = False, message: str | None = None
) -> CheckinOut:
    return CheckinOut(
        id=record.id,
        account_id=record.account_id,
        classroom_id=record.classroom_id,
        lesson_id=record.lesson_id,
        course_name=record.course_name,
        classroom_name=record.classroom_name,
        request_ok=record.request_ok,
        attend_status=record.attend_status,
        error_code=record.error_code,
        error_message=record.error_message,
        message=message or _message(record),
        already=already,
        readback_attempts=record.readback_attempts,
        next_readback_at=record.next_readback_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _safe_persist(db: Session, account: Account, auth, cipher) -> None:
    try:
        persist_session_cookies(db, account, auth, cipher, commit=False)
    except Exception as exc:  # noqa: BLE001
        log.warning("Cookie 回写失败 account_id=%s: %s", account.id, exc)


@router.post("/api/checkins", response_model=CheckinOut)
def create_checkin(
    payload: CheckinRequest,
    user: User = Depends(require_csrf),
    db: Session = Depends(get_db),
) -> CheckinOut:
    settings = get_settings()
    cipher = get_cipher()
    service = AccountService(db, cipher)
    account = service.get_owned(user.id, payload.account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    ensure_account_authorized(user, account)

    with account_lock(account.id):
        record = db.scalar(
            select(CheckinRecord).where(
                CheckinRecord.account_id == account.id,
                CheckinRecord.lesson_id == payload.lesson_id,
            )
        )
        if record is not None and record.request_ok:
            if record.attend_status is not True:
                schedule_readback(record, settings=settings)
                db.commit()
                db.refresh(record)
            return _to_out(record, already=True, message="该课堂已签到，无需重复提交")

        if record is None:
            record = CheckinRecord(
                user_id=user.id,
                account_id=account.id,
                lesson_id=payload.lesson_id,
            )
            db.add(record)

        record.classroom_id = payload.classroom_id
        record.course_name = payload.course_name[:255]
        record.classroom_name = payload.classroom_name[:255]

        try:
            auth = open_account_session(account, cipher, settings)
        except CookieCipherError as exc:
            service.mark_expired(account)
            raise HTTPException(
                status_code=409,
                detail={"code": "COOKIE_INVALID", "message": str(exc)},
            ) from exc

        try:
            auth.trace = get_trace(settings, account.id, payload.lesson_id)
            lesson = Lesson(auth, source=payload.source)
            try:
                lesson.checkin_lesson(payload.lesson_id)
            except CheckinError as exc:
                _safe_persist(db, account, auth, cipher)
                record.request_ok = False
                record.attend_status = None
                record.error_code = exc.code
                record.error_message = str(exc)
                record.readback_attempts = 0
                record.next_readback_at = None
                db.commit()
                if is_session_expired(exc.code, exc.status):
                    service.mark_expired(account)
                if is_dynamic_qr_error(
                    exc.code, exc.server_msg
                ) and payload.source != settings.dynamic_checkin_source:
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "code": "YKT_DYNAMIC_QR_REQUIRED",
                            "message": "该课程为动态二维码，是否进行签到",
                            "ykt_code": exc.code,
                            "requires_dynamic_source": True,
                        },
                    ) from exc
                raise ykt_http_error(exc) from exc

            record.request_ok = True
            record.source = lesson.source
            bearer_token = getattr(lesson, "last_bearer_token", "")
            lesson_token = getattr(lesson, "last_lesson_token", "")
            if bearer_token and lesson_token:
                save_credentials(record, cipher, bearer_token, lesson_token)
            _safe_persist(db, account, auth, cipher)

            attend: dict = {}
            readback_error: Exception | None = None
            try:
                attend = lesson.wait_attend_state(
                    payload.classroom_id, payload.lesson_id
                )
            except Exception as exc:  # noqa: BLE001
                readback_error = exc
                log.warning("考勤回读失败 lesson_id=%s: %s", payload.lesson_id, exc)

            _safe_persist(db, account, auth, cipher)
            apply_attend(record, attend, readback_error)
            if readback_error is not None and isinstance(
                readback_error, CheckinError
            ) and is_session_expired(readback_error.code, readback_error.status):
                record.next_readback_at = None
                service.mark_expired(account)
            else:
                schedule_readback(record, settings=settings, reset=True)

            db.commit()
            db.refresh(record)
            log.info(
                "签到完成 account_id=%s lesson_id=%s request_ok=%s attend=%s",
                account.id,
                payload.lesson_id,
                record.request_ok,
                record.attend_status,
            )
            return _to_out(record)
        finally:
            auth.close()


@router.post("/api/checkins/{checkin_id}/refresh", response_model=CheckinOut)
def refresh_checkin(
    checkin_id: int,
    user: User = Depends(require_csrf),
    db: Session = Depends(get_db),
) -> CheckinOut:
    """只重新回读考勤，不重复提交签到。"""
    settings = get_settings()
    cipher = get_cipher()
    service = AccountService(db, cipher)
    record = db.scalar(
        select(CheckinRecord).where(
            CheckinRecord.id == checkin_id,
            CheckinRecord.user_id == user.id,
        )
    )
    if record is None:
        raise HTTPException(status_code=404, detail="签到记录不存在")
    if not record.request_ok:
        raise HTTPException(
            status_code=400, detail="该记录的签到请求未成功，无法回读考勤"
        )

    account = service.get_owned(user.id, record.account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    ensure_account_authorized(user, account)

    with account_lock(account.id):
        try:
            auth = open_account_session(account, cipher, settings)
        except CookieCipherError as exc:
            service.mark_expired(account)
            raise HTTPException(
                status_code=409,
                detail={"code": "COOKIE_INVALID", "message": str(exc)},
            ) from exc

        try:
            auth.trace = get_trace(settings, account.id, record.lesson_id)
            lesson = Lesson(auth, source=settings.checkin_source)
            attend: dict = {}
            readback_error: Exception | None = None
            try:
                attend = lesson.wait_attend_state(
                    record.classroom_id,
                    record.lesson_id,
                    attempts=3,
                    interval=1.0,
                )
            except Exception as exc:  # noqa: BLE001
                readback_error = exc
                log.warning(
                    "手动考勤回读失败 record_id=%s: %s", record.id, exc
                )

            _safe_persist(db, account, auth, cipher)
            apply_attend(record, attend, readback_error)
            record.updated_at = utcnow()
            if readback_error is not None and isinstance(
                readback_error, CheckinError
            ) and is_session_expired(readback_error.code, readback_error.status):
                service.mark_expired(account)
                record.next_readback_at = None
            elif record.attend_status is True:
                record.next_readback_at = None
            else:
                schedule_readback(record, settings=settings)
            db.commit()

            if readback_error is not None:
                if isinstance(readback_error, CheckinError):
                    raise ykt_http_error(readback_error) from readback_error
                raise HTTPException(
                    status_code=502,
                    detail={
                        "code": "READBACK_FAILED",
                        "message": f"考勤回读失败：{readback_error}",
                    },
                ) from readback_error

            db.refresh(record)
            log.info(
                "手动考勤回读完成 record_id=%s attend=%s",
                record.id,
                record.attend_status,
            )
            return _to_out(record)
        finally:
            auth.close()


@router.get("/api/checkins", response_model=list[CheckinOut])
def list_checkins(
    limit: int = 100,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[CheckinOut]:
    limit = max(1, min(limit, 200))
    records = list(
        db.scalars(
            select(CheckinRecord)
            .where(CheckinRecord.user_id == user.id)
            .order_by(CheckinRecord.created_at.desc())
            .limit(limit)
        )
    )
    return [_to_out(record) for record in records]
