from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import setup_admin


def test_setup_login_logout_flow(client: TestClient) -> None:
    assert client.get("/api/setup/status").json() == {"initialized": False}

    response = client.post(
        "/api/setup",
        json={"name": "管理员", "student_number": "admin", "password": "password123"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "管理员"
    assert body["student_number"] == "admin"
    assert body["role"] == "admin"
    assert client.get("/api/setup/status").json() == {"initialized": True}

    me = client.get("/api/auth/me").json()
    csrf = me["csrf_token"]
    assert me["name"] == "管理员"
    assert me["role"] == "admin"

    response = client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    assert response.status_code == 200
    assert client.get("/api/auth/me").status_code == 401

    response = client.post(
        "/api/auth/login",
        json={"student_number": "admin", "password": "password123"},
    )
    assert response.status_code == 200
    assert client.get("/api/auth/me").json()["student_number"] == "admin"


def test_setup_is_one_time(client: TestClient) -> None:
    setup_admin(client)
    response = client.post(
        "/api/setup",
        json={"name": "另一个管理员", "student_number": "admin2", "password": "password456"},
    )
    assert response.status_code == 409


def test_wrong_password_is_rejected(client: TestClient) -> None:
    setup_admin(client)
    csrf = client.get("/api/auth/me").json()["csrf_token"]
    client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    response = client.post(
        "/api/auth/login",
        json={"student_number": "admin", "password": "wrong-password"},
    )
    assert response.status_code == 401


def test_state_change_requires_csrf(client: TestClient) -> None:
    setup_admin(client)
    response = client.delete("/api/accounts/999")
    assert response.status_code == 403
    response = client.delete(
        "/api/accounts/999", headers={"X-CSRF-Token": "not-the-token"}
    )
    assert response.status_code == 403


def test_change_password(client: TestClient) -> None:
    csrf = setup_admin(client)
    response = client.post(
        "/api/auth/password",
        headers={"X-CSRF-Token": csrf},
        json={"old_password": "password123", "new_password": "new-password-456"},
    )
    assert response.status_code == 200

    client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    assert (
        client.post(
            "/api/auth/login",
            json={"student_number": "admin", "password": "password123"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/auth/login",
            json={"student_number": "admin", "password": "new-password-456"},
        ).status_code
        == 200
    )
