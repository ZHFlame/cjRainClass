from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import get_settings
from app.core.push import get_vapid_keys
from app.db.models import PushSubscription
from app.db.session import SessionLocal
from tests.conftest import setup_admin


def test_vapid_keys_are_generated(client: TestClient) -> None:
    setup_admin(client)
    response = client.get("/api/push/public-key")
    assert response.status_code == 200
    public_key = response.json()["public_key"]
    assert len(public_key) > 80
    path = Path(get_settings().vapid_private_key_path)
    assert path.exists()
    assert oct(path.stat().st_mode)[-3:] == "600"
    assert get_vapid_keys().public_key == public_key


def test_subscribe_and_unsubscribe(client: TestClient) -> None:
    csrf = setup_admin(client)
    payload = {
        "endpoint": "https://push.example.com/abc",
        "keys": {"p256dh": "p256dh-value", "auth": "auth-value"},
        "user_agent": "pytest",
    }
    response = client.post(
        "/api/push/subscribe",
        headers={"X-CSRF-Token": csrf},
        json=payload,
    )
    assert response.status_code == 204

    with SessionLocal() as db:
        subscription = db.scalar(select(PushSubscription))
        assert subscription is not None
        assert subscription.endpoint == payload["endpoint"]

    response = client.post(
        "/api/push/unsubscribe",
        headers={"X-CSRF-Token": csrf},
        json={"endpoint": payload["endpoint"]},
    )
    assert response.status_code == 204
    with SessionLocal() as db:
        assert db.scalar(select(PushSubscription)) is None


def test_push_test_requires_subscription(client: TestClient) -> None:
    csrf = setup_admin(client)
    response = client.post(
        "/api/push/test", headers={"X-CSRF-Token": csrf}
    )
    # 测试环境 YKT_PUSH_ENABLED=false
    assert response.status_code == 400
