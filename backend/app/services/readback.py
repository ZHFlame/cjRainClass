from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select

from app.config import get_settings
from app.core.crypto import CookieCipherError, get_cipher
from app.db.base import utcnow
from app.db.models import Account, CheckinRecord
from app.db.session import SessionLocal
from app.services.classroom_trace import get_trace
from app.services.locks import account_lock
from app.services.yuketang.errors import CheckinError, is_session_expired
from app.services.yuketang.lesson import Lesson
from app.services.yuketang.session import open_account_session, persist_session_cookies

log = logging.getLogger("rainclass.readback")


def _setting(settings: Any, name: str, default: Any) -> Any:
    return getattr(settings, name, default)


def attend_issue(attend: dict[str, Any]) -> str:
    if not attend.get("found"):
        return "学习记录中没有找到该课节"
    if attend.get("attend") is None:
        return "学习记录里没有 attend_status 字段"
    return ""


def apply_attend(
    record: CheckinRecord,
    attend: dict[str, Any],
    readback_error: Exception | None,
) -> None:
    if readback_error is not None:
        # 回读失败时保留上一次已知状态，只记录本次失败原因。
        record.error_code = getattr(readback_error, "code", -1)
        record.error_message = str(readback_error)
        return
    record.attend_status = attend.get("attend")
    record.error_code = None
    record.error_message = attend_issue(attend)


def schedule_readback(
    record: CheckinRecord,
    *,
    settings: Any | None = None,
    delay_seconds: float | None = None,
    reset: bool = False,
) -> None:
    """为一条已成功提交的签到安排后台回读。"""
    settings = settings or get_settings()
    if not _setting(settings, "checkin_readback_enabled", True):
        record.next_readback_at = None
        return
    if not record.request_ok or record.attend_status is True:
        record.next_readback_at = None
        return

    max_attempts = max(1, int(_setting(settings, "checkin_readback_max_attempts", 8)))
    attempts = 1 if reset else max(1, int(record.readback_attempts or 0))
    if not reset and attempts >= max_attempts:
        record.next_readback_at = None
        return

    if delay_seconds is None:
        delay_seconds = _setting(settings, "checkin_readback_initial_delay_seconds", 20)
    delay = max(5.0, float(delay_seconds))
    record.readback_attempts = attempts
    record.next_readback_at = utcnow() + timedelta(seconds=delay)


def _next_delay(attempts: int, settings: Any) -> float:
    initial = max(
        5.0,
        float(_setting(settings, "checkin_readback_initial_delay_seconds", 20)),
    )
    cap = max(
        initial,
        float(_setting(settings, "checkin_readback_max_interval_seconds", 300)),
    )
    return min(cap, initial * (2 ** max(0, attempts - 1)))


def _reschedule(record: CheckinRecord, settings: Any) -> None:
    max_attempts = max(1, int(_setting(settings, "checkin_readback_max_attempts", 8)))
    if record.attend_status is True:
        record.next_readback_at = None
        return
    if record.readback_attempts >= max_attempts:
        record.next_readback_at = None
        record.error_message = "自动回读已停止，考勤仍未确认"
        return
    record.next_readback_at = utcnow() + timedelta(
        seconds=_next_delay(record.readback_attempts, settings)
    )


def _read_one(record_id: int, settings: Any) -> bool:
    cipher = get_cipher()
    with SessionLocal() as db:
        record = db.get(CheckinRecord, record_id)
        if record is None or not record.request_ok or record.next_readback_at is None:
            return False

        max_age = timedelta(
            minutes=max(1, int(_setting(settings, "checkin_readback_max_age_minutes", 45)))
        )
        if record.created_at is not None and record.created_at < utcnow() - max_age:
            record.next_readback_at = None
            record.error_message = "自动回读已过期停止，考勤仍未确认"
            db.commit()
            return False

        account = db.get(Account, record.account_id)
        if (
            account is None
            or account.user_id != record.user_id
            or account.status != "active"
        ):
            record.next_readback_at = None
            db.commit()
            return False

        with account_lock(account.id):
            db.refresh(record)
            if not record.request_ok or record.next_readback_at is None:
                return False
            if record.attend_status is True:
                record.next_readback_at = None
                db.commit()
                return False

            try:
                auth = open_account_session(account, cipher, settings)
            except CookieCipherError:
                account.status = "expired"
                record.next_readback_at = None
                db.commit()
                return False
            except Exception as exc:  # noqa: BLE001
                record.readback_attempts = (record.readback_attempts or 0) + 1
                record.error_message = f"自动回读连接失败：{exc}"
                _reschedule(record, settings)
                db.commit()
                return False

            try:
                try:
                    auth.trace = get_trace(
                        settings, account.id, f"__readback_{record.lesson_id}__"
                    )
                    lesson = Lesson(
                        auth, source=_setting(settings, "checkin_source", 21)
                    )
                    attend = lesson.wait_attend_state(
                        record.classroom_id,
                        record.lesson_id,
                        attempts=2,
                        interval=1.0,
                    )
                    apply_attend(record, attend, None)
                except Exception as exc:  # noqa: BLE001
                    apply_attend(record, {}, exc)
                    if isinstance(exc, CheckinError) and is_session_expired(
                        exc.code, exc.status
                    ):
                        account.status = "expired"
                        record.next_readback_at = None

                record.readback_attempts = (record.readback_attempts or 0) + 1
                if record.next_readback_at is not None:
                    _reschedule(record, settings)
                # 先保存回读结果，再回写轮换后的 Cookie；Cookie 写失败不影响结果。
                db.commit()
                try:
                    persist_session_cookies(db, account, auth, cipher)
                except Exception as exc:  # noqa: BLE001
                    db.rollback()
                    log.warning(
                        "自动回读 Cookie 回写失败 account_id=%s: %s",
                        account.id,
                        exc,
                    )
            finally:
                auth.close()

            if record.attend_status is True:
                log.info(
                    "自动回读确认考勤 record_id=%s account_id=%s",
                    record.id,
                    account.id,
                )
            else:
                log.info(
                    "自动回读未确认 record_id=%s account_id=%s attempts=%s next=%s",
                    record.id,
                    account.id,
                    record.readback_attempts,
                    record.next_readback_at,
                )
            return record.attend_status is True


def run_due_readbacks(now: datetime | None = None) -> list[int]:
    settings = get_settings()
    if not _setting(settings, "checkin_readback_enabled", True):
        return []

    now = now or utcnow()
    with SessionLocal() as db:
        record_ids = list(
            db.scalars(
                select(CheckinRecord.id)
                .where(
                    CheckinRecord.request_ok.is_(True),
                    CheckinRecord.next_readback_at.is_not(None),
                    CheckinRecord.next_readback_at <= now,
                    or_(
                        CheckinRecord.attend_status.is_(None),
                        CheckinRecord.attend_status.is_(False),
                    ),
                )
                .order_by(CheckinRecord.next_readback_at.asc())
                .limit(20)
            )
        )

    confirmed: list[int] = []
    for record_id in record_ids:
        try:
            if _read_one(record_id, settings):
                confirmed.append(record_id)
        except Exception:  # noqa: BLE001
            log.exception("自动回读失败 record_id=%s", record_id)
    return confirmed


class ReadbackScheduler:
    """单进程后台线程，自动补读考勤，避免用户手动点击。"""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        settings = get_settings()
        if not _setting(settings, "checkin_readback_enabled", True):
            log.info("考勤自动回读已关闭")
            return
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="checkin-readback", daemon=True
        )
        self._thread.start()
        log.info(
            "考勤自动回读已启动: 每 %ss 检查一次",
            _setting(settings, "checkin_readback_interval_seconds", 15),
        )

    def _run(self) -> None:
        settings = get_settings()
        while not self._stop.is_set():
            try:
                run_due_readbacks()
            except Exception:  # noqa: BLE001
                log.exception("考勤自动回读检查失败")
            interval = max(
                5,
                int(_setting(settings, "checkin_readback_interval_seconds", 15)),
            )
            if self._stop.wait(interval):
                return

    def stop(self) -> None:
        self._stop.set()
