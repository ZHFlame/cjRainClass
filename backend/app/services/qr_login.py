from __future__ import annotations

import logging
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.config import Settings
from app.core.crypto import CookieCipher
from app.db.models import User
from app.db.session import SessionLocal
from app.services.accounts import AccountService
from app.services.audit import record_audit
from app.services.yuketang.client import RainClassAuth

log = logging.getLogger("rainclass.qr")


@dataclass
class QrSession:
    id: str
    user_id: int
    token: str
    image: bytes
    content_type: str
    created_at: float = field(default_factory=time.time)
    expires_at: float = 0.0
    status: str = "pending"  # pending / success / expired / failed
    account_id: int | None = None
    error: str | None = None
    auth: RainClassAuth | None = None

    @property
    def expires_at_dt(self) -> datetime:
        return datetime.fromtimestamp(self.expires_at, tz=UTC)


class QrLoginManager:
    """单进程内的扫码会话；扫码成功后直接加密落库。"""

    def __init__(self, settings: Settings, cipher: CookieCipher):
        self._settings = settings
        self._cipher = cipher
        self._sessions: dict[str, QrSession] = {}
        self._lock = threading.Lock()

    def create(self, user_id: int) -> QrSession:
        auth = RainClassAuth(
            base_url=self._settings.upstream_base_url,
            timeout=self._settings.request_timeout,
        )
        try:
            auth.ensure_csrf_token()
            qr_info = auth.get_qr_info()
            image, content_type = auth.fetch_qr_image(qr_info["qrImage"])
        except Exception:
            auth.close()
            raise

        session = QrSession(
            id=secrets.token_urlsafe(18),
            user_id=user_id,
            token=qr_info["token"],
            image=image,
            content_type=content_type,
            expires_at=time.time() + self._settings.qr_ttl_seconds,
            auth=auth,
        )
        with self._lock:
            self._cleanup_locked()
            self._sessions[session.id] = session

        thread = threading.Thread(
            target=self._worker,
            args=(session,),
            name=f"qr-login-{session.id[:6]}",
            daemon=True,
        )
        thread.start()
        log.info("创建扫码会话 user=%s expires=%ss", user_id, self._settings.qr_ttl_seconds)
        return session

    def get(self, login_id: str, user_id: int) -> QrSession | None:
        with self._lock:
            session = self._sessions.get(login_id)
            if session is None or session.user_id != user_id:
                return None
            return session

    def _set(
        self,
        session: QrSession,
        *,
        status: str,
        account_id: int | None = None,
        error: str | None = None,
    ) -> None:
        with self._lock:
            session.status = status
            if account_id is not None:
                session.account_id = account_id
            if error is not None:
                session.error = error

    def _worker(self, session: QrSession) -> None:
        auth = session.auth
        assert auth is not None
        errors = 0
        try:
            while time.time() < session.expires_at:
                try:
                    user = auth.poll_login_status(session.token)
                    errors = 0
                except Exception as exc:  # noqa: BLE001
                    errors += 1
                    log.warning("扫码轮询失败 (%d/3): %s", errors, exc)
                    if errors >= 3:
                        self._set(session, status="failed", error=f"登录轮询失败: {exc}")
                        return
                    time.sleep(2)
                    continue

                if user:
                    try:
                        info = auth.get_basic_info()
                        cookies = auth.export_cookies()
                        with SessionLocal() as db:
                            user = db.get(User, session.user_id)
                            if user is None:
                                raise ValueError("登录用户不存在")
                            account = AccountService(db, self._cipher).save_login(
                                user, info, cookies
                            )
                            account_id = account.id
                            account_name = account.name
                        self._set(session, status="success", account_id=account_id)
                        record_audit(
                            user_id=session.user_id,
                            action="account.add",
                            message=f"扫码添加雨课堂账号「{account_name}」",
                            status="success",
                            account_id=account_id,
                            account_name=account_name,
                        )
                        log.info("扫码登录成功 account_id=%s", account_id)
                    except PermissionError as exc:
                        self._set(session, status="failed", error=str(exc))
                        record_audit(
                            user_id=session.user_id,
                            action="account.add_rejected",
                            message=f"拒绝添加雨课堂账号：{exc}",
                            status="danger",
                        )
                        log.warning("拒绝添加未授权账号 user_id=%s: %s", session.user_id, exc)
                    except Exception as exc:  # noqa: BLE001
                        log.exception("扫码成功后保存账号失败")
                        self._set(session, status="failed", error=f"保存账号失败: {exc}")
                    return

                time.sleep(2.5)

            self._set(session, status="expired", error="二维码已过期，请刷新")
            log.info("扫码会话过期 login_id=%s", session.id)
        finally:
            try:
                auth.close()
            except Exception:  # noqa: BLE001
                pass
            with self._lock:
                session.auth = None

    def _cleanup_locked(self) -> None:
        now = time.time()
        stale = [
            key
            for key, session in self._sessions.items()
            if session.expires_at + 300 < now
        ]
        for key in stale:
            self._sessions.pop(key, None)

    def shutdown(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
        for session in sessions:
            if session.status == "pending":
                session.status = "expired"
            if session.auth is not None:
                try:
                    session.auth.close()
                except Exception:  # noqa: BLE001
                    pass
