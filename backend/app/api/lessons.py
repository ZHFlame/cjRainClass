from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.errors import ykt_http_error
from app.api.guards import ensure_account_authorized
from app.config import get_settings
from app.core.crypto import CookieCipherError, get_cipher
from app.db.models import User
from app.db.session import get_db
from app.services.accounts import AccountService
from app.services.classroom_trace import get_trace
from app.services.locks import account_lock
from app.services.yuketang.errors import CheckinError, is_session_expired
from app.services.yuketang.lesson import Lesson
from app.services.yuketang.session import open_account_session, persist_session_cookies

router = APIRouter(tags=["lessons"])


@router.get("/api/accounts/{account_id}/lessons")
def on_lessons(
    account_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    cipher = get_cipher()
    service = AccountService(db, cipher)
    account = service.get_owned(user.id, account_id)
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
            auth.trace = get_trace(settings, account.id, "__lessons__")
            lesson = Lesson(auth, source=settings.checkin_source)
            classrooms = lesson.list_on_lessons()
            persist_session_cookies(db, account, auth, cipher)
        except CheckinError as exc:
            if is_session_expired(exc.code, exc.status):
                service.mark_expired(account)
            raise ykt_http_error(exc) from exc
        finally:
            auth.close()

    return {"account_id": account.id, "classrooms": classrooms}
