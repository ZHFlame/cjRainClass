from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import setup_admin


def _logout(client: TestClient) -> None:
    csrf = client.get("/api/auth/me").json()["csrf_token"]
    response = client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    assert response.status_code == 200


def _login(client: TestClient, student_number: str, password: str) -> str:
    response = client.post(
        "/api/auth/login",
        json={"student_number": student_number, "password": password},
    )
    assert response.status_code == 200, response.text
    return client.get("/api/auth/me").json()["csrf_token"]


def test_admin_creates_and_manages_user(client: TestClient) -> None:
    csrf = setup_admin(client)

    response = client.get("/api/admin/users")
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["role"] == "admin"

    response = client.post(
        "/api/admin/users",
        headers={"X-CSRF-Token": csrf},
        json={"name": "张三", "student_number": "20260001", "password": "user-pass-123"},
    )
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["name"] == "张三"
    assert created["student_number"] == "20260001"
    assert created["role"] == "user"
    assert created["is_active"] is True

    duplicate = client.post(
        "/api/admin/users",
        headers={"X-CSRF-Token": csrf},
        json={"name": "李四", "student_number": "20260001", "password": "user-pass-123"},
    )
    assert duplicate.status_code == 409

    _logout(client)
    user_csrf = _login(client, "20260001", "user-pass-123")
    me = client.get("/api/auth/me").json()
    assert me["name"] == "张三"
    assert me["role"] == "user"

    assert client.get("/api/admin/users").status_code == 403
    assert (
        client.post(
            "/api/admin/users",
            headers={"X-CSRF-Token": user_csrf},
            json={"name": "王五", "student_number": "20260002", "password": "user-pass-123"},
        ).status_code
        == 403
    )
    # 普通用户只能看到自己的雨课堂账号
    assert client.get("/api/accounts").json() == []

    _logout(client)
    admin_csrf = _login(client, "admin", "password123")

    response = client.patch(
        f"/api/admin/users/{created['id']}",
        headers={"X-CSRF-Token": admin_csrf},
        json={"name": "张三丰", "password": "new-user-pass-456"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "张三丰"

    _logout(client)
    user_csrf = _login(client, "20260001", "new-user-pass-456")
    assert client.get("/api/auth/me").json()["name"] == "张三丰"
    _logout(client)

    admin_csrf = _login(client, "admin", "password123")
    response = client.patch(
        f"/api/admin/users/{created['id']}",
        headers={"X-CSRF-Token": admin_csrf},
        json={"is_active": False},
    )
    assert response.status_code == 200
    assert response.json()["is_active"] is False

    _logout(client)
    blocked = client.post(
        "/api/auth/login",
        json={"student_number": "20260001", "password": "new-user-pass-456"},
    )
    assert blocked.status_code == 403

    admin_csrf = _login(client, "admin", "password123")
    response = client.patch(
        f"/api/admin/users/{created['id']}",
        headers={"X-CSRF-Token": admin_csrf},
        json={"is_active": True},
    )
    assert response.status_code == 200

    response = client.delete(
        f"/api/admin/users/{created['id']}",
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert response.status_code == 204
    assert len(client.get("/api/admin/users").json()) == 1


def test_admin_cannot_delete_or_disable_self(client: TestClient) -> None:
    csrf = setup_admin(client)
    me = client.get("/api/auth/me").json()

    assert (
        client.delete(
            f"/api/admin/users/{me['id']}", headers={"X-CSRF-Token": csrf}
        ).status_code
        == 400
    )
    assert (
        client.patch(
            f"/api/admin/users/{me['id']}",
            headers={"X-CSRF-Token": csrf},
            json={"is_active": False},
        ).status_code
        == 400
    )


def test_admin_endpoints_require_admin(client: TestClient) -> None:
    csrf = setup_admin(client)
    client.post(
        "/api/admin/users",
        headers={"X-CSRF-Token": csrf},
        json={"name": "普通用户", "student_number": "20260003", "password": "user-pass-123"},
    )
    _logout(client)
    user_csrf = _login(client, "20260003", "user-pass-123")
    assert client.get("/api/admin/users").status_code == 403
    assert (
        client.delete(
            "/api/admin/users/1", headers={"X-CSRF-Token": user_csrf}
        ).status_code
        == 403
    )
