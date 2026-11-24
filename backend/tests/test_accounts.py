from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.api import accounts as accounts_api
from app.core.crypto import get_cipher
from app.db.models import Account, User
from app.db.session import SessionLocal
from app.services.accounts import AccountService
from tests.conftest import setup_admin


def _create_account(
    cookies: dict | None = None, school_number: str = "admin"
) -> int:
    with SessionLocal() as db:
        account = Account(
            user_id=1,
            ykt_uid="59053419",
            name="测试用户",
            school_number=school_number,
            cookies_enc=get_cipher().encrypt(cookies or {"sessionid": "old-cookie"}),
            status="active",
        )
        db.add(account)
        db.commit()
        db.refresh(account)
        return account.id


def test_account_list_never_exposes_cookies(client: TestClient) -> None:
    setup_admin(client)
    _create_account({"sessionid": "super-secret-session"})

    response = client.get("/api/accounts")
    assert response.status_code == 200
    data = response.json()
    assert data[0]["name"] == "测试用户"
    assert "cookies" not in data[0]
    assert "super-secret-session" not in response.text
    # 时间必须带时区，前端才能正确换算成本地时间。
    assert data[0]["created_at"].endswith("Z") or "+00:00" in data[0]["created_at"]

    with SessionLocal() as db:
        stored = db.get(Account, data[0]["id"])
        assert stored is not None
        assert "super-secret-session" not in stored.cookies_enc


def test_qr_routes_with_fake_manager(client: TestClient, monkeypatch) -> None:
    csrf = setup_admin(client)

    class FakeSession:
        id = "fake-login"
        image = b"\x89PNG\r\n\x1a\nfake"
        content_type = "image/png"
        status = "success"
        account_id = 1
        error = None
        expires_at_dt = datetime.now(UTC)

    from app.main import app

    fake = FakeSession()
    monkeypatch.setattr(app.state.qr_manager, "create", lambda user_id: fake)
    monkeypatch.setattr(
        app.state.qr_manager, "get", lambda login_id, user_id: fake
    )

    response = client.post(
        "/api/accounts/qr", headers={"X-CSRF-Token": csrf}
    )
    assert response.status_code == 201
    body = response.json()
    assert body["login_id"] == "fake-login"

    image = client.get(body["image_url"])
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"

    status = client.get("/api/accounts/qr/fake-login")
    assert status.status_code == 200
    assert status.json()["status"] == "success"


def test_verify_account_updates_profile_and_cookies(
    client: TestClient, monkeypatch
) -> None:
    csrf = setup_admin(client)
    account_id = _create_account({"sessionid": "old-cookie"})

    class FakeAuth:
        def validate_session(self):
            return {
                "id": "59053419",
                "name": "新名字",
                "schoolNumber": "admin",
                "school": "测试大学",
                "avatar": "http://qn-sx.yuketang.cn/tougao_pic_test.png",
            }

        def export_cookies(self):
            return {"sessionid": "rotated-cookie"}

        def close(self):
            pass

    monkeypatch.setattr(
        accounts_api, "open_account_session", lambda *args, **kwargs: FakeAuth()
    )

    response = client.post(
        f"/api/accounts/{account_id}/verify",
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "新名字"
    assert response.json()["has_avatar"] is True

    with SessionLocal() as db:
        account = db.get(Account, account_id)
        assert account is not None
        assert account.status == "active"
        assert account.avatar_url == (
            "https://qn-sx.yuketang.cn/tougao_pic_test.png"
        )
        assert get_cipher().decrypt(account.cookies_enc)["sessionid"] == "rotated-cookie"


def test_verify_expired_account_marks_expired(
    client: TestClient, monkeypatch
) -> None:
    csrf = setup_admin(client)
    account_id = _create_account()

    class FakeAuth:
        def validate_session(self):
            return None

        def export_cookies(self):
            return {}

        def close(self):
            pass

    monkeypatch.setattr(
        accounts_api, "open_account_session", lambda *args, **kwargs: FakeAuth()
    )
    response = client.post(
        f"/api/accounts/{account_id}/verify",
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 409
    with SessionLocal() as db:
        account = db.get(Account, account_id)
        assert account is not None
        assert account.status == "expired"


def test_delete_account(client: TestClient) -> None:
    csrf = setup_admin(client)
    account_id = _create_account()
    response = client.delete(
        f"/api/accounts/{account_id}", headers={"X-CSRF-Token": csrf}
    )
    assert response.status_code == 204
    assert client.get("/api/accounts").json() == []


def test_account_avatar_is_proxied(
    client: TestClient, monkeypatch
) -> None:
    setup_admin(client)
    account_id = _create_account()
    with SessionLocal() as db:
        account = db.get(Account, account_id)
        assert account is not None
        account.avatar_url = "https://qn-sx.yuketang.cn/avatar.png"
        db.commit()

    monkeypatch.setattr(
        accounts_api,
        "fetch_avatar",
        lambda url: (b"\x89PNG\r\n\x1a\navatar", "image/png"),
    )
    response = client.get(f"/api/accounts/{account_id}/avatar")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(b"\x89PNG")
    assert "max-age=3600" in response.headers["cache-control"]


def test_account_avatar_missing_returns_404(client: TestClient) -> None:
    setup_admin(client)
    account_id = _create_account()
    response = client.get(f"/api/accounts/{account_id}/avatar")
    assert response.status_code == 404


def test_account_authorization_mismatch_blocks_use(client: TestClient) -> None:
    setup_admin(client)
    account_id = _create_account(school_number="20260001")

    listed = client.get("/api/accounts").json()[0]
    assert listed["authorized"] is False
    assert "学号" in listed["authorization_message"]

    response = client.get(f"/api/accounts/{account_id}/lessons")
    assert response.status_code == 403, response.text
    assert response.json()["detail"]["code"] == "YKT_ACCOUNT_UNAUTHORIZED"


def test_verify_mismatched_account_marks_unauthorized(
    client: TestClient, monkeypatch
) -> None:
    csrf = setup_admin(client)
    account_id = _create_account(school_number="20260001")

    class FakeAuth:
        def validate_session(self):
            return {
                "id": "59053419",
                "name": "别人",
                "schoolNumber": "20260002",
                "school": "测试大学",
            }

        def export_cookies(self):
            return {"sessionid": "rotated-cookie"}

        def close(self):
            pass

    monkeypatch.setattr(
        accounts_api, "open_account_session", lambda *args, **kwargs: FakeAuth()
    )
    response = client.post(
        f"/api/accounts/{account_id}/verify",
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "YKT_ACCOUNT_UNAUTHORIZED"

    with SessionLocal() as db:
        account = db.get(Account, account_id)
        assert account is not None
        assert account.status == "unauthorized"


def test_save_login_rejects_other_students_account(client: TestClient) -> None:
    setup_admin(client)
    with SessionLocal() as db:
        user = db.get(User, 1)
        assert user is not None
        with pytest.raises(PermissionError):
            AccountService(db, get_cipher()).save_login(
                user,
                {"id": "999", "name": "别人", "schoolNumber": "20260002"},
                {"sessionid": "x"},
            )
        assert db.query(Account).count() == 0
