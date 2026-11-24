from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import get_settings
from app.core.crypto import get_cipher
from app.db.base import utcnow
from app.db.models import Account, Notification
from app.db.session import SessionLocal
from app.services import inspector as inspector_api
from tests.conftest import setup_admin


def _create_account(name: str = "测试用户") -> int:
    with SessionLocal() as db:
        account = Account(
            user_id=1,
            ykt_uid="59053419",
            name=name,
            school_number="admin",
            cookies_enc=get_cipher().encrypt({"sessionid": "old-cookie"}),
            status="active",
            last_verified_at=utcnow(),
        )
        db.add(account)
        db.commit()
        db.refresh(account)
        return account.id


class FakeAuth:
    def __init__(self, result=None, error: Exception | None = None):
        self.result = result
        self.error = error

    def validate_session(self, *, raise_on_transport: bool = False):
        if self.error:
            raise self.error
        return self.result

    def export_cookies(self):
        return {"sessionid": "rotated-cookie"}

    def close(self):
        pass


def _patch(monkeypatch, auth: FakeAuth) -> None:
    monkeypatch.setattr(
        inspector_api, "open_account_session", lambda *args, **kwargs: auth
    )
    settings = get_settings()
    monkeypatch.setattr(settings, "inspect_enabled", True)


def test_inspection_keeps_valid_account_active(
    client: TestClient, monkeypatch
) -> None:
    setup_admin(client)
    account_id = _create_account()
    _patch(monkeypatch, FakeAuth({"id": "59053419", "name": "新名字", "schoolNumber": "admin"}))

    stats = inspector_api.inspect_accounts_once()
    assert stats["valid"] == 1
    with SessionLocal() as db:
        account = db.get(Account, account_id)
        assert account is not None
        assert account.status == "active"
        assert account.last_inspected_at is not None
        assert account.name == "新名字"


def test_inspection_marks_expired_and_notifies(
    client: TestClient, monkeypatch
) -> None:
    setup_admin(client)
    account_id = _create_account()
    _patch(monkeypatch, FakeAuth(None))

    stats = inspector_api.inspect_accounts_once()
    assert stats["expired"] == 1
    with SessionLocal() as db:
        account = db.get(Account, account_id)
        assert account is not None
        assert account.status == "expired"
        notification = db.scalar(select(Notification))
        assert notification is not None
        assert notification.type == "account_expired"


def test_transport_error_does_not_expire_account(
    client: TestClient, monkeypatch
) -> None:
    setup_admin(client)
    account_id = _create_account()
    _patch(monkeypatch, FakeAuth(error=RuntimeError("network down")))

    stats = inspector_api.inspect_accounts_once()
    assert stats["errors"] == 1
    with SessionLocal() as db:
        account = db.get(Account, account_id)
        assert account is not None
        assert account.status == "active"
        assert account.last_inspected_at is not None
        assert db.scalar(select(Notification)) is None
