from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_csrf
from app.api.errors import ykt_http_error
from app.config import get_settings
from app.core.crypto import CookieCipherError, get_cipher
from app.db.models import Account, CheckinRecord, User
from app.db.session import get_db
from app.schemas.auth import CheckinOut, CheckinRequest
from app.services.accounts import AccountService
from app.services.locks import account_lock
from app.services.yuketang.errors import CheckinError, is_session_expired
from app.services.yuketang.lesson import Lesson
from app.services.yuketang.session import open_account_session, persist_session_cookies

router = APIRouter(tags=["checkins"])
log = logging.getLogger("rainclass.checkins")


def _message(record: CheckinRecord) -> str:
    if not record.request_ok:
        return record.error_message or "签到失败"
    if record.attend_status is True:
        return "签到成功，考勤已计入"
    if record.attend_status is False:
        return "签到请求已接受，考勤尚未计入"
    if record.error_message:
        return f"签到请求已提交，但考勤回读失败：{record.error_message}"
    return "签到请求已接受，考勤状态未确认"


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

    with account_lock(account.id):
        record = db.scalar(
            select(CheckinRecord).where(
                CheckinRecord.account_id == account.id,
                CheckinRecord.lesson_id == payload.lesson_id,
            )
        )
        if record is not None and record.request_ok:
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
            lesson = Lesson(auth, source=settings.checkin_source)
            try:
                lesson.checkin_lesson(payload.lesson_id)
            except CheckinError as exc:
                _safe_persist(db, account, auth, cipher)
                record.request_ok = False
                record.attend_status = None
                record.error_code = exc.code
                record.error_message = str(exc)
                db.commit()
                if is_session_expired(exc.code, exc.status):
                    service.mark_expired(account)
                raise ykt_http_error(exc) from exc

            record.request_ok = True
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
            record.attend_status = attend.get("attend")
            if readback_error is not None:
                code = getattr(readback_error, "code", -1)
                record.error_code = code
                record.error_message = str(readback_error)
                if isinstance(readback_error, CheckinError) and is_session_expired(
                    readback_error.code, readback_error.status
                ):
                    service.mark_expired(account)
            else:
                record.error_code = None
                record.error_message = ""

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
