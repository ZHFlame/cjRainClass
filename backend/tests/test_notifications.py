from __future__ import annotations

from fastapi.testclient import TestClient

from app.db.models import Notification
from app.db.session import SessionLocal
from tests.conftest import setup_admin


def _create_notification(user_id: int = 1, title: str = "测试通知") -> int:
    with SessionLocal() as db:
        notification = Notification(
            user_id=user_id,
            type="account_expired",
            title=title,
            body="账号需要重新扫码",
            url="/accounts",
        )
        db.add(notification)
        db.commit()
        db.refresh(notification)
        return notification.id


def test_list_and_mark_notifications(client: TestClient) -> None:
    csrf = setup_admin(client)
    notification_id = _create_notification()

    response = client.get("/api/notifications")
    assert response.status_code == 200
    data = response.json()
    assert data["unread_count"] == 1
    assert data["items"][0]["title"] == "测试通知"

    response = client.post(
        f"/api/notifications/{notification_id}/read",
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json()["read_at"] is not None
    assert client.get("/api/notifications").json()["unread_count"] == 0

    _create_notification(title="第二条")
    _create_notification(title="第三条")
    response = client.post(
        "/api/notifications/read-all", headers={"X-CSRF-Token": csrf}
    )
    assert response.status_code == 200
    assert response.json()["updated"] == 2
    assert client.get("/api/notifications").json()["unread_count"] == 0


def test_notifications_are_scoped_to_user(client: TestClient) -> None:
    csrf = setup_admin(client)
    notification_id = _create_notification(title="管理员通知")
    client.post(
        "/api/admin/users",
        headers={"X-CSRF-Token": csrf},
        json={"name": "普通用户", "student_number": "20260001", "password": "user-pass-123"},
    )

    admin_csrf = client.get("/api/auth/me").json()["csrf_token"]
    client.post("/api/auth/logout", headers={"X-CSRF-Token": admin_csrf})
    client.post(
        "/api/auth/login",
        json={"student_number": "20260001", "password": "user-pass-123"},
    )
    assert client.get("/api/notifications").json()["items"] == []

    user_csrf = client.get("/api/auth/me").json()["csrf_token"]
    assert (
        client.post(
            f"/api/notifications/{notification_id}/read",
            headers={"X-CSRF-Token": user_csrf},
        ).status_code
        == 404
    )
