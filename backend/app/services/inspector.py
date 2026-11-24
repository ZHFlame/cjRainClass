from __future__ import annotations

import logging
import threading
from datetime import timedelta

from sqlalchemy import or_, select

from app.config import get_settings
from app.core.crypto import get_cipher
from app.db.base import utcnow
from app.db.models import Account, User
from app.db.session import SessionLocal
from app.services.account_access import account_authorization_error
from app.services.accounts import AccountService
from app.services.locks import account_lock
from app.services.notifications import notify_user
from app.services.yuketang.session import open_account_session, persist_session_cookies

log = logging.getLogger("rainclass.inspector")


def inspect_accounts_once(limit: int | None = None) -> dict[str, int]:
    """巡检一批到期账号：只在 Cookie 真失效时标记 expired 并通知。"""
    settings = get_settings()
    stats = {"checked": 0, "valid": 0, "expired": 0, "unauthorized": 0, "errors": 0}
    if not settings.inspect_enabled:
        return stats

    cipher = get_cipher()
    due_before = utcnow() - timedelta(hours=max(1.0, settings.inspect_interval_hours))
    max_accounts = max(1, limit or settings.inspect_limit)

    with SessionLocal() as db:
        accounts = list(
            db.scalars(
                select(Account)
                .where(
                    Account.status == "active",
                    or_(
                        Account.last_inspected_at.is_(None),
                        Account.last_inspected_at < due_before,
                    ),
                )
                .order_by(Account.id)
                .limit(max_accounts)
            )
        )
        if not accounts:
            log.info("账号巡检: 没有到期账号")
            return stats

        for account in accounts:
            stats["checked"] += 1
            with account_lock(account.id):
                try:
                    auth = open_account_session(account, cipher, settings)
                except Exception as exc:  # noqa: BLE001
                    log.warning("巡检打开账号失败 account_id=%s: %s", account.id, exc)
                    account.last_inspected_at = utcnow()
                    db.commit()
                    stats["errors"] += 1
                    continue

                try:
                    try:
                        info = auth.validate_session(raise_on_transport=True)
                    except Exception as exc:  # noqa: BLE001
                        # 网络/上游临时故障：保留 active，等下一轮再试。
                        log.warning("巡检网络/上游异常 account_id=%s: %s", account.id, exc)
                        account.last_inspected_at = utcnow()
                        db.commit()
                        stats["errors"] += 1
                        continue

                    account.last_inspected_at = utcnow()
                    if info:
                        try:
                            persist_session_cookies(
                                db, account, auth, cipher, commit=False
                            )
                        except Exception as exc:  # noqa: BLE001
                            log.warning("巡检 Cookie 回写失败 account_id=%s: %s", account.id, exc)
                        AccountService(db, cipher).update_profile(account, info)
                        user = db.get(User, account.user_id)
                        message = (
                            account_authorization_error(user, account)
                            if user is not None
                            else "登录用户不存在"
                        )
                        if message:
                            account.status = "unauthorized"
                            db.commit()
                            notify_user(
                                db,
                                account.user_id,
                                type="account_unauthorized",
                                title="雨课堂账号未授权",
                                body=f"账号「{account.name}」{message}，已暂停使用。",
                                url="/accounts",
                                related_account_id=account.id,
                            )
                            stats["unauthorized"] += 1
                            log.info(
                                "巡检发现未授权账号 account_id=%s: %s",
                                account.id,
                                message,
                            )
                        else:
                            stats["valid"] += 1
                            log.info("巡检账号有效 account_id=%s", account.id)
                    else:
                        account.status = "expired"
                        db.commit()
                        notify_user(
                            db,
                            account.user_id,
                            type="account_expired",
                            title="雨课堂账号登录态已失效",
                            body=f"账号「{account.name}」需要重新扫码登录，签到功能已暂停。",
                            url="/accounts",
                            related_account_id=account.id,
                        )
                        stats["expired"] += 1
                        log.info("巡检发现账号失效 account_id=%s", account.id)
                finally:
                    auth.close()

    log.info("账号巡检完成: %s", stats)
    return stats


class CookieInspector:
    """单进程后台线程；每天检查一次即将过期的账号。"""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        settings = get_settings()
        if not settings.inspect_enabled:
            log.info("账号巡检已关闭")
            return
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="cookie-inspector", daemon=True
        )
        self._thread.start()
        log.info(
            "账号巡检已启动: 首次延迟 %ss，周期 %.1fh",
            settings.inspect_initial_delay_seconds,
            settings.inspect_interval_hours,
        )

    def _run(self) -> None:
        settings = get_settings()
        if self._stop.wait(settings.inspect_initial_delay_seconds):
            return
        while not self._stop.is_set():
            try:
                inspect_accounts_once()
            except Exception:  # noqa: BLE001
                log.exception("账号巡检执行失败")
            interval = max(60.0, settings.inspect_interval_hours * 3600)
            if self._stop.wait(interval):
                return

    def stop(self) -> None:
        self._stop.set()
