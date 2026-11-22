from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_csrf
from app.config import get_settings
from app.core.push import get_vapid_keys
from app.db.models import PushSubscription, User
from app.db.session import get_db
from app.schemas.notifications import (
    PushPublicKeyOut,
    PushSubscribeRequest,
    PushTestOut,
    PushUnsubscribeRequest,
)
from app.services.notifications import send_push_to_user

router = APIRouter(prefix="/api/push", tags=["push"])
log = logging.getLogger("rainclass.push")


@router.get("/public-key", response_model=PushPublicKeyOut)
def public_key(user: User = Depends(get_current_user)) -> PushPublicKeyOut:
    return PushPublicKeyOut(public_key=get_vapid_keys().public_key)


@router.post("/subscribe", status_code=204)
def subscribe(
    payload: PushSubscribeRequest,
    request: Request,
    user: User = Depends(require_csrf),
    db: Session = Depends(get_db),
) -> Response:
    subscription = db.scalar(
        select(PushSubscription).where(
            PushSubscription.endpoint == payload.endpoint
        )
    )
    user_agent = payload.user_agent or request.headers.get("user-agent", "")[:255]
    if subscription is None:
        subscription = PushSubscription(
            user_id=user.id,
            endpoint=payload.endpoint,
            p256dh=payload.keys.p256dh,
            auth=payload.keys.auth,
            user_agent=user_agent,
        )
        db.add(subscription)
    else:
        subscription.user_id = user.id
        subscription.p256dh = payload.keys.p256dh
        subscription.auth = payload.keys.auth
        subscription.user_agent = user_agent
    db.commit()
    log.info("推送订阅已保存 user_id=%s", user.id)
    return Response(status_code=204)


@router.post("/unsubscribe", status_code=204)
def unsubscribe(
    payload: PushUnsubscribeRequest,
    user: User = Depends(require_csrf),
    db: Session = Depends(get_db),
) -> Response:
    subscription = db.scalar(
        select(PushSubscription).where(
            PushSubscription.endpoint == payload.endpoint,
            PushSubscription.user_id == user.id,
        )
    )
    if subscription is not None:
        db.delete(subscription)
        db.commit()
    return Response(status_code=204)


@router.post("/test", response_model=PushTestOut)
def test_push(
    user: User = Depends(require_csrf),
    db: Session = Depends(get_db),
) -> PushTestOut:
    if not get_settings().push_enabled:
        raise HTTPException(status_code=400, detail="推送功能未启用")
    sent = send_push_to_user(
        db,
        user.id,
        {
            "title": "RainClass",
            "body": "测试通知：推送配置成功。",
            "url": "/settings",
            "tag": "push-test",
        },
    )
    if sent == 0:
        raise HTTPException(status_code=400, detail="没有可用的推送订阅，请先开启推送")
    return PushTestOut(sent=sent)
