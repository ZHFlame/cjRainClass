from __future__ import annotations

import logging
import random
import threading
import time as time_module
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.core.crypto import CookieCipherError, get_cipher
from app.db.base import utcnow
from app.db.models import Account, CheckinRecord, PlanRun, User, UserPlan
from app.db.session import SessionLocal
from app.services.account_access import account_authorization_error
from app.services.audit import record_audit
from app.services.classroom import save_credentials
from app.services.classroom_trace import get_trace
from app.services.locks import account_lock
from app.services.notifications import notify_user
from app.services.readback import schedule_readback
from app.services.yuketang.errors import (
    CheckinError,
    is_dynamic_qr_error,
    is_session_expired,
)
from app.services.yuketang.lesson import Lesson
from app.services.yuketang.session import open_account_session, persist_session_cookies

log = logging.getLogger("rainclass.plans")

PLAN_DEFS: dict[str, dict[str, Any]] = {
    "morning": {
        "label": "8 点巡课",
        "hour": 8,
        "minute": 0,
        "description": "每天 08:00 检查进行中的课堂，自动签到尚未签到的课程。",
    },
    "afternoon": {
        "label": "14 点巡课",
        "hour": 14,
        "minute": 0,
        "description": "每天 14:00 检查进行中的课堂，自动签到尚未签到的课程。",
    },
}


def plan_timezone():
    settings = get_settings()
    return timezone(timedelta(hours=settings.plan_utc_offset_hours))


def _local_now(now: datetime | None = None) -> datetime:
    tz = plan_timezone()
    if now is None:
        return datetime.now(tz)
    if now.tzinfo is None:
        return now.replace(tzinfo=tz)
    return now.astimezone(tz)


def plan_target(plan_key: str, day: date):
    definition = PLAN_DEFS[plan_key]
    return datetime.combine(
        day,
        time(definition["hour"], definition["minute"]),
        tzinfo=plan_timezone(),
    )


def _text(item: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = item.get(key)
        if value not in (None, ""):
            return str(value)
    return ""


def _attend_error(attend: dict[str, Any]) -> str:
    if not attend.get("found"):
        return "学习记录中没有找到该课节"
    if attend.get("attend") is None:
        return "学习记录里没有 attend_status 字段"
    return ""


def _inter_account_delay(settings: Any) -> float:
    """在账号之间加入随机等待，降低集中请求触发风控的概率。"""
    low = max(
        0.0, float(getattr(settings, "plan_account_delay_min_seconds", 5.0))
    )
    high = max(
        low,
        float(getattr(settings, "plan_account_delay_max_seconds", 15.0)),
    )
    return random.uniform(low, high) if high > 0 else 0.0


class _GlobalCheckinThrottle:
    """进程级全局签到节流器。

    所有雨课堂账号（跨用户、同一用户多个账号、同一账号多个课堂）在真正发起
    签到请求前都要经过这里：任意两次签到请求之间至少间隔
    ``plan_account_delay_min_seconds`` 到 ``plan_account_delay_max_seconds``
    之间的随机秒数，避免所有用户在同一时刻集中请求触发风控。

    单进程 uvicorn 部署下由 module-level 单例 ``_checkin_throttle`` 提供；
    锁保证后台巡课线程与直接调用并发时节流依然生效。多进程 / 多 worker
    部署不在覆盖范围内。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def wait_before_checkin(
        self,
        settings: Any,
        *,
        account_id: int | None = None,
        covered: bool = False,
    ) -> float:
        """发起签到前等待一个全局随机间隔，返回实际等待秒数。

        ``covered=True`` 表示账号级随机等待（:meth:`wait_between_accounts`）
        已经提供了本账号首次签到所需的间隔，此时不再重复等待，避免同一用户
        多个账号时出现双重长等待。
        """
        if covered:
            return 0.0
        interval = _inter_account_delay(settings)
        if interval <= 0:
            return 0.0
        log.info("全局签到节流 等待%.1fs account_id=%s", interval, account_id)
        # 持锁 sleep：并发调用时也保证任意两个签到请求的发起时刻被随机间隔开。
        with self._lock:
            time_module.sleep(interval)
        return interval

    def wait_between_accounts(self, delay_seconds: float) -> None:
        """账号级随机等待；与签到节流共用同一把锁串行执行。"""
        if delay_seconds <= 0:
            return
        with self._lock:
            time_module.sleep(delay_seconds)


# 进程级单例：所有巡课任务（run_due_plans 顺序处理的所有用户）共享同一节奏。
_checkin_throttle = _GlobalCheckinThrottle()


def _wait_before_checkin(
    settings: Any, *, account_id: int | None, covered: bool = False
) -> float:
    """签到前统一入口：任何账号的签到请求都必须经过全局节流器。"""
    return _checkin_throttle.wait_before_checkin(
        settings, account_id=account_id, covered=covered
    )


class AccountPlanResult:
    def __init__(self) -> None:
        self.checked = 0
        self.skipped = 0
        self.failed = 0
        self.notes: list[str] = []


def _process_account(
    user_id: int,
    account_id: int,
    *,
    plan_key: str,
    account_paced: bool = False,
) -> AccountPlanResult:
    result = AccountPlanResult()
    settings = get_settings()
    cipher = get_cipher()
    # 账号级随机等待可能已经覆盖本账号第一次签到前的全局间隔。
    first_checkin_covered = account_paced

    with SessionLocal() as db:
        account = db.get(Account, account_id)
        if account is None or account.user_id != user_id or account.status != "active":
            result.failed = 1
            result.notes.append("账号不可用或登录态已失效")
            return result

        with account_lock(account.id):
            try:
                auth = open_account_session(account, cipher, settings)
            except CookieCipherError:
                account.status = "expired"
                db.commit()
                result.failed = 1
                result.notes.append(f"账号「{account.name}」Cookie 无法解密")
                return result
            except Exception as exc:  # noqa: BLE001
                result.failed = 1
                result.notes.append(f"账号「{account.name}」连接失败：{exc}")
                return result

            try:
                auth.trace = get_trace(settings, account.id, f"__plan_{plan_key}__")
                lesson = Lesson(auth, source=settings.checkin_source)
                try:
                    rooms = lesson.list_on_lessons()
                except CheckinError as exc:
                    if is_session_expired(exc.code, exc.status):
                        account.status = "expired"
                        db.commit()
                    result.failed = 1
                    result.notes.append(f"账号「{account.name}」读取课程失败：{exc}")
                    return result
                except Exception as exc:  # noqa: BLE001
                    result.failed = 1
                    result.notes.append(f"账号「{account.name}」读取课程失败：{exc}")
                    return result

                try:
                    persist_session_cookies(db, account, auth, cipher, commit=False)
                    db.commit()
                except Exception as exc:  # noqa: BLE001
                    db.rollback()
                    log.warning("巡课 Cookie 回写失败 account_id=%s: %s", account.id, exc)

                seen: set[str] = set()
                for room in rooms:
                    if not isinstance(room, dict):
                        continue
                    lesson_id = _text(
                        room,
                        "lessonId",
                        "lesson_id",
                        "coursewareId",
                        "courseware_id",
                    )
                    if not lesson_id or lesson_id in seen:
                        continue
                    seen.add(lesson_id)
                    classroom_id = _text(room, "classroomId", "classroom_id")
                    course_name = _text(room, "courseName", "course_name", "title")
                    classroom_name = _text(room, "classroomName", "classroom_name")

                    record = db.scalar(
                        select(CheckinRecord).where(
                            CheckinRecord.account_id == account.id,
                            CheckinRecord.lesson_id == lesson_id,
                        )
                    )
                    if record is not None and record.request_ok:
                        if record.attend_status is not True:
                            schedule_readback(record, settings=settings)
                            db.commit()
                        result.skipped += 1
                        continue
                    if record is None:
                        record = CheckinRecord(
                            user_id=user_id,
                            account_id=account.id,
                            lesson_id=lesson_id,
                        )
                        db.add(record)
                    record.classroom_id = classroom_id[:64]
                    record.course_name = course_name[:255]
                    record.classroom_name = classroom_name[:255]
                    record.source = settings.checkin_source
                    # 先提交记录，避免网络请求期间长时间持有 SQLite 写事务。
                    db.commit()

                    # 所有账号共享同一个全局节流节奏；只在真正发起签到前等待。
                    _wait_before_checkin(
                        settings,
                        account_id=account.id,
                        covered=first_checkin_covered,
                    )
                    first_checkin_covered = False
                    try:
                        lesson.checkin_lesson(lesson_id)
                    except CheckinError as exc:
                        record.request_ok = False
                        record.attend_status = None
                        record.error_code = exc.code
                        record.error_message = str(exc)
                        record.readback_attempts = 0
                        record.next_readback_at = None
                        db.commit()
                        result.failed += 1
                        if is_dynamic_qr_error(exc.code, exc.server_msg):
                            result.notes.append(
                                f"「{course_name or lesson_id}」需要动态二维码，请手动签到"
                            )
                        elif is_session_expired(exc.code, exc.status):
                            account.status = "expired"
                            db.commit()
                            result.notes.append(f"账号「{account.name}」登录态已失效")
                            break
                        else:
                            result.notes.append(f"「{course_name or lesson_id}」签到失败：{exc}")
                        continue
                    except Exception as exc:  # noqa: BLE001
                        record.request_ok = False
                        record.attend_status = None
                        record.error_message = f"签到异常：{exc}"
                        record.readback_attempts = 0
                        record.next_readback_at = None
                        db.commit()
                        result.failed += 1
                        result.notes.append(f"「{course_name or lesson_id}」签到异常：{exc}")
                        continue

                    record.request_ok = True
                    record.source = lesson.source
                    record.error_code = None
                    record.error_message = ""
                    bearer = getattr(lesson, "last_bearer_token", "")
                    lesson_token = getattr(lesson, "last_lesson_token", "")
                    if bearer and lesson_token:
                        save_credentials(record, cipher, bearer, lesson_token)

                    try:
                        attend = lesson.wait_attend_state(
                            classroom_id,
                            lesson_id,
                            attempts=3,
                            interval=1.0,
                        )
                        record.attend_status = attend.get("attend")
                        record.error_message = _attend_error(attend)
                    except Exception as exc:  # noqa: BLE001
                        # 签到请求已经成功，回读失败不影响本次自动签到结果。
                        record.error_message = f"考勤回读失败：{exc}"
                        if isinstance(exc, CheckinError) and is_session_expired(
                            exc.code, exc.status
                        ):
                            account.status = "expired"
                            record.next_readback_at = None
                        else:
                            schedule_readback(record, settings=settings, reset=True)
                    else:
                        schedule_readback(record, settings=settings, reset=True)
                    db.commit()
                    result.checked += 1

                try:
                    persist_session_cookies(db, account, auth, cipher)
                except Exception as exc:  # noqa: BLE001
                    db.rollback()
                    log.warning("巡课 Cookie 回写失败 account_id=%s: %s", account.id, exc)
            finally:
                auth.close()

    return result


def _execute_plan(user_id: int, plan_key: str) -> tuple[str, int, int, int, str]:
    """返回 status, checked, skipped, failed, message。"""
    settings = get_settings()
    with SessionLocal() as db:
        user = db.get(User, user_id)
        accounts = list(
            db.scalars(
                select(Account)
                .where(Account.user_id == user_id, Account.status == "active")
                .order_by(Account.id)
            )
        )
    if user is None:
        return "failed", 0, 0, 1, "用户不存在"
    account_ids: list[int] = []
    unauthorized: list[str] = []
    for account in accounts:
        message = account_authorization_error(user, account)
        if message:
            unauthorized.append(f"「{account.name}」{message}")
        else:
            account_ids.append(account.id)
    if not account_ids:
        if unauthorized:
            return "failed", 0, 0, len(unauthorized), "；".join(unauthorized[:3])
        return "empty", 0, 0, 0, "没有可用的雨课堂账号"

    checked = 0
    skipped = 0
    failed = 0
    notes: list[str] = []
    if unauthorized:
        notes.append("未授权账号已跳过：" + "；".join(unauthorized[:3]))
    for index, account_id in enumerate(account_ids):
        account_paced = False
        if index > 0:
            delay = _inter_account_delay(settings)
            if delay > 0:
                log.info(
                    "巡课账号间等待 %.1fs user_id=%s account_id=%s",
                    delay,
                    user_id,
                    account_id,
                )
                # 账号级随机等待走全局节流器，并覆盖该账号首次签到的间隔。
                _checkin_throttle.wait_between_accounts(delay)
                account_paced = True
        try:
            result = _process_account(
                user_id,
                account_id,
                plan_key=plan_key,
                account_paced=account_paced,
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("巡课处理账号失败 account_id=%s", account_id)
            failed += 1
            notes.append(f"账号 #{account_id} 处理失败：{exc}")
            continue
        checked += result.checked
        skipped += result.skipped
        failed += result.failed
        notes.extend(result.notes)

    if checked == 0 and skipped == 0 and failed == 0:
        summary = "当前没有进行中的课堂"
        if notes:
            summary += "；" + "；".join(notes[:4])
        return "empty", 0, 0, 0, summary[:1200]
    if failed > 0:
        status = "partial" if checked > 0 or skipped > 0 else "failed"
    elif checked > 0 or skipped > 0:
        status = "success"
    else:
        status = "empty"

    if checked == 0 and failed == 0 and skipped > 0:
        summary = f"进行中的 {skipped} 个课堂均已签到"
    else:
        summary = f"成功签到 {checked} 个，跳过 {skipped} 个，失败 {failed} 个"
    if notes:
        summary += "；" + "；".join(notes[:4])
        if len(notes) > 4:
            summary += f"；另有 {len(notes) - 4} 条"
    return status, checked, skipped, failed, summary[:1200]


def _claim_run(user_id: int, plan_key: str, run_date: date) -> int | None:
    with SessionLocal() as db:
        existing = db.scalar(
            select(PlanRun.id).where(
                PlanRun.user_id == user_id,
                PlanRun.plan == plan_key,
                PlanRun.run_date == run_date,
            )
        )
        if existing is not None:
            return None
        run = PlanRun(
            user_id=user_id,
            plan=plan_key,
            run_date=run_date,
            status="running",
            started_at=utcnow(),
        )
        db.add(run)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return None
        return run.id


def _finish_run(
    run_id: int,
    status: str,
    checked: int,
    skipped: int,
    failed: int,
    message: str,
) -> None:
    with SessionLocal() as db:
        run = db.get(PlanRun, run_id)
        if run is None:
            return
        run.status = status
        run.checked = checked
        run.skipped = skipped
        run.failed = failed
        run.message = message
        run.finished_at = utcnow()
        db.commit()


def _notify_plan(
    user_id: int,
    plan_key: str,
    status: str,
    checked: int,
    skipped: int,
    failed: int,
    message: str,
) -> None:
    if checked == 0 and failed == 0:
        return
    definition = PLAN_DEFS[plan_key]
    title = f"{definition['label']}自动签到"
    if checked > 0:
        body = f"已自动签到 {checked} 个课堂"
        if skipped:
            body += f"，{skipped} 个已签过"
        if failed:
            body += f"，{failed} 个失败"
        body += "。"
    else:
        body = f"自动签到失败 {failed} 个课堂。"
    if failed and "动态二维码" in message:
        body += "有课堂需要动态二维码，请手动进入课堂签到。"
    try:
        with SessionLocal() as db:
            notify_user(
                db,
                user_id,
                type="plan_checkin",
                title=title,
                body=body,
                url="/plans",
            )
    except Exception:  # noqa: BLE001
        log.exception("发送巡课通知失败 user_id=%s plan=%s", user_id, plan_key)


def run_due_plans(now: datetime | None = None) -> list[dict[str, Any]]:
    settings = get_settings()
    if not settings.plan_enabled:
        return []
    local_now = _local_now(now)
    today = local_now.date()
    executed: list[dict[str, Any]] = []
    grace = timedelta(minutes=max(1, settings.plan_grace_minutes))

    for plan_key in PLAN_DEFS:
        target = plan_target(plan_key, today)
        if local_now < target or local_now - target > grace:
            continue
        with SessionLocal() as db:
            rows = list(
                db.execute(
                    select(UserPlan)
                    .join(User, User.id == UserPlan.user_id)
                    .where(
                        UserPlan.plan == plan_key,
                        UserPlan.enabled.is_(True),
                        User.is_active.is_(True),
                    )
                ).scalars()
            )
        for plan in rows:
            if plan.joined_at is not None and plan.joined_at > target.astimezone(UTC):
                continue
            run_id = _claim_run(plan.user_id, plan_key, today)
            if run_id is None:
                continue
            try:
                status, checked, skipped, failed, message = _execute_plan(plan.user_id, plan_key)
            except Exception as exc:  # noqa: BLE001
                log.exception("巡课执行失败 user_id=%s plan=%s", plan.user_id, plan_key)
                status, checked, skipped, failed = "failed", 0, 0, 1
                message = f"执行异常：{exc}"[:1200]
            _finish_run(run_id, status, checked, skipped, failed, message)
            record_audit(
                user_id=plan.user_id,
                action="plan.run",
                message=f"{PLAN_DEFS[plan_key]['label']}：{message}",
                status=(
                    "success"
                    if status == "success"
                    else "info"
                    if status == "empty"
                    else "warning"
                    if status == "partial"
                    else "danger"
                ),
            )
            _notify_plan(plan.user_id, plan_key, status, checked, skipped, failed, message)
            executed.append(
                {
                    "user_id": plan.user_id,
                    "plan": plan_key,
                    "status": status,
                    "checked": checked,
                    "skipped": skipped,
                    "failed": failed,
                    "message": message,
                }
            )
            log.info(
                "巡课完成 user_id=%s plan=%s status=%s checked=%s skipped=%s failed=%s",
                plan.user_id,
                plan_key,
                status,
                checked,
                skipped,
                failed,
            )
    return executed


class PlanScheduler:
    """单进程后台线程，每 30 秒检查一次 8 点/14 点巡课计划。"""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        settings = get_settings()
        if not settings.plan_enabled:
            log.info("巡课计划已关闭")
            return
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="plan-scheduler", daemon=True)
        self._thread.start()
        log.info(
            "巡课计划已启动: 每 %ss 检查一次，时区 UTC+%s，全局账号签到间隔 %.0f-%.0fs",
            settings.plan_check_interval_seconds,
            settings.plan_utc_offset_hours,
            settings.plan_account_delay_min_seconds,
            settings.plan_account_delay_max_seconds,
        )

    def _run(self) -> None:
        settings = get_settings()
        while not self._stop.is_set():
            try:
                run_due_plans()
            except Exception:  # noqa: BLE001
                log.exception("巡课计划检查失败")
            if self._stop.wait(max(5, settings.plan_check_interval_seconds)):
                return

    def stop(self) -> None:
        self._stop.set()
