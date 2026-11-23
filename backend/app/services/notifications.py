from __future__ import annotations

import logging

from pywebpush import WebPushException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.push import push_error_status, send_web_push
from app.db.base import utcnow
from app.db.models import Notification, PushSubscription

log = logging.getLogger("rainclass.notifications")


def send_push_to_user(db: Session, user_id: int, payload: dict) -> int:
    if not get_settings().push_enabled:
        return 0

    subscriptions = list(
        db.scalars(
            select(PushSubscription).where(PushSubscription.user_id == user_id)
        )
    )
    sent = 0
    for subscription in subscriptions:
        try:
            send_web_push(
                {
                    "endpoint": subscription.endpoint,
                    "keys": {
                        "p256dh": subscription.p256dh,
                        "auth": subscription.auth,
                    },
                },
                payload,
            )
            sent += 1
            subscription.last_used_at = utcnow()
        except WebPushException as exc:
            status = push_error_status(exc)
            if status in (404, 410):
                log.info("推送订阅已失效，删除 subscription_id=%s", subscription.id)
                db.delete(subscription)
            else:
                log.warning("推送发送失败 subscription_id=%s: %s", subscription.id, exc)
        except Exception as exc:  # noqa: BLE001
            log.warning("推送发送异常 subscription_id=%s: %s", subscription.id, exc)
    db.commit()
    return sent


def notify_user(
    db: Session,
    user_id: int,
    *,
    type: str,
    title: str,
    body: str,
    url: str = "/",
    related_account_id: int | None = None,
    tag: str | None = None,
) -> Notification:
    notification = Notification(
        user_id=user_id,
        type=type,
        title=title,
        body=body,
        url=url,
        related_account_id=related_account_id,
    )
    db.add(notification)
    db.commit()
    db.refresh(notification)

    send_push_to_user(
        db,
        user_id,
        {
            "title": title,
            "body": body,
            "url": url,
            "tag": tag or f"{type}-{related_account_id or notification.id}",
        },
    )
    return notification
