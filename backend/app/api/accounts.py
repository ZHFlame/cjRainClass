from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_qr_manager, require_csrf
from app.api.errors import ykt_http_error
from app.config import get_settings
from app.core.crypto import CookieCipherError, get_cipher
from app.db.models import Account, User
from app.db.session import get_db
from app.schemas.auth import AccountOut, QrSessionOut, QrStatusOut
from app.services.account_access import account_authorization_error
from app.services.accounts import AccountService
from app.services.audit import record_audit
from app.services.avatars import AvatarError, fetch_avatar
from app.services.classroom_trace import get_trace
from app.services.locks import account_lock
from app.services.qr_login import QrLoginManager
from app.services.yuketang.errors import CheckinError, is_session_expired
from app.services.yuketang.session import open_account_session, persist_session_cookies

router = APIRouter(prefix="/api/accounts", tags=["accounts"])
log = logging.getLogger("rainclass.accounts")


def _service(db: Session) -> AccountService:
    return AccountService(db, get_cipher())


def _owned(db: Session, user: User, account_id: int) -> Account:
    account = _service(db).get_owned(user.id, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    return account


def _out(user: User, account: Account) -> AccountOut:
    message = account_authorization_error(user, account)
    return AccountOut.model_validate(account).model_copy(
        update={"authorized": not message, "authorization_message": message}
    )


@router.get("", response_model=list[AccountOut])
def list_accounts(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> list[AccountOut]:
    return [_out(user, account) for account in _service(db).list(user.id)]


@router.get("/{account_id}/avatar")
async def account_avatar(
    account_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """代理雨课堂头像，避免浏览器直接访问上游 CDN 和绕过 CSP。"""
    account = _owned(db, user, account_id)
    if not account.avatar_url:
        raise HTTPException(status_code=404, detail="该账号没有头像")
    try:
        content, content_type = await asyncio.to_thread(
            fetch_avatar, account.avatar_url
        )
    except AvatarError as exc:
        log.warning("头像加载失败 account_id=%s: %s", account_id, exc)
        raise HTTPException(status_code=404, detail="头像暂不可用") from exc
    return Response(
        content=content,
        media_type=content_type,
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.post("/qr", response_model=QrSessionOut, status_code=201)
def create_qr_session(
    user: User = Depends(require_csrf),
    manager: QrLoginManager = Depends(get_qr_manager),
) -> QrSessionOut:
    try:
        session = manager.create(user.id)
    except Exception as exc:  # noqa: BLE001
        log.warning("获取登录二维码失败: %s", exc)
        raise HTTPException(status_code=502, detail=f"获取登录二维码失败：{exc}") from exc
    return QrSessionOut(
        login_id=session.id,
        image_url=f"/api/accounts/qr/{session.id}/image",
        expires_at=session.expires_at_dt,
    )


@router.get("/qr/{login_id}", response_model=QrStatusOut)
def qr_status(
    login_id: str,
    user: User = Depends(get_current_user),
    manager: QrLoginManager = Depends(get_qr_manager),
) -> QrStatusOut:
    session = manager.get(login_id, user.id)
    if session is None:
        raise HTTPException(status_code=404, detail="扫码会话不存在或已过期")
    return QrStatusOut(
        status=session.status,
        account_id=session.account_id,
        error=session.error,
        expires_at=session.expires_at_dt,
    )


@router.get("/qr/{login_id}/image")
def qr_image(
    login_id: str,
    user: User = Depends(get_current_user),
    manager: QrLoginManager = Depends(get_qr_manager),
) -> Response:
    session = manager.get(login_id, user.id)
    if session is None:
        raise HTTPException(status_code=404, detail="扫码会话不存在或已过期")
    return Response(
        content=session.image,
        media_type=session.content_type,
        headers={"Cache-Control": "no-store"},
    )


@router.delete("/{account_id}", status_code=204)
def delete_account(
    account_id: int,
    user: User = Depends(require_csrf),
    db: Session = Depends(get_db),
) -> Response:
    account = _owned(db, user, account_id)
    account_name = account.name
    with account_lock(account.id):
        _service(db).delete(account)
    record_audit(
        user_id=user.id,
        action="account.delete",
        message=f"删除雨课堂账号「{account_name}」",
        status="warning",
        account_id=account_id,
        account_name=account_name,
        db=db,
    )
    log.info("删除账号 account_id=%s", account_id)
    return Response(status_code=204)


@router.post("/{account_id}/verify", response_model=AccountOut)
def verify_account(
    account_id: int,
    user: User = Depends(require_csrf),
    db: Session = Depends(get_db),
) -> AccountOut:
    account = _owned(db, user, account_id)
    cipher = get_cipher()
    service = _service(db)
    settings = get_settings()

    with account_lock(account.id):
        try:
            auth = open_account_session(account, cipher, settings)
        except CookieCipherError as exc:
            service.mark_expired(account)
            raise HTTPException(
                status_code=409,
                detail={"code": "COOKIE_INVALID", "message": str(exc)},
            ) from exc

        info = None
        try:
            auth.trace = get_trace(settings, account.id, "__verify__")
            info = auth.validate_session()
            if info:
                persist_session_cookies(db, account, auth, cipher)
        except CheckinError as exc:
            if is_session_expired(exc.code, exc.status):
                service.mark_expired(account)
            raise ykt_http_error(exc) from exc
        finally:
            auth.close()

    if not info:
        service.mark_expired(account)
        raise HTTPException(
            status_code=409,
            detail={
                "code": "YKT_SESSION_EXPIRED",
                "message": "账号登录态已失效，请重新扫码登录",
            },
        )

    service.update_profile(account, info)
    authorization_message = account_authorization_error(user, account)
    if authorization_message:
        account.status = "unauthorized"
        db.commit()
        record_audit(
            user_id=user.id,
            action="account.verify",
            message=f"雨课堂账号「{account.name}」未授权：{authorization_message}",
            status="danger",
            account_id=account.id,
            account_name=account.name,
            db=db,
        )
        raise HTTPException(
            status_code=403,
            detail={
                "code": "YKT_ACCOUNT_UNAUTHORIZED",
                "message": authorization_message,
            },
        )
    record_audit(
        user_id=user.id,
        action="account.verify",
        message=f"校验雨课堂账号「{account.name}」会话成功",
        status="success",
        account_id=account.id,
        account_name=account.name,
        db=db,
    )
    log.info("账号会话校验成功 account_id=%s", account.id)
    return _out(user, account)

