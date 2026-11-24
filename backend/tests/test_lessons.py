from __future__ import annotations

from fastapi.testclient import TestClient

from app.api import lessons as lessons_api
from app.core.crypto import get_cipher
from app.db.models import Account
from app.db.session import SessionLocal
from app.services.yuketang.errors import CheckinError
from tests.conftest import setup_admin


def _create_account() -> int:
    with SessionLocal() as db:
        account = Account(
            user_id=1,
            ykt_uid="59053419",
            name="测试用户",
            school_number="admin",
            cookies_enc=get_cipher().encrypt({"sessionid": "old-cookie"}),
        )
        db.add(account)
        db.commit()
        db.refresh(account)
        return account.id


class FakeAuth:
    def export_cookies(self):
        return {"sessionid": "rotated-cookie"}

    def close(self):
        pass


class FakeLesson:
    def __init__(self, *args, **kwargs):
        pass

    def list_on_lessons(self):
        return [
            {
                "classroomId": "26000001",
                "classroomName": "上午班",
                "courseName": "复变函数",
                "lessonId": "111",
            }
        ]


def _patch(monkeypatch, lesson_cls=FakeLesson):
    monkeypatch.setattr(
        lessons_api, "open_account_session", lambda *args, **kwargs: FakeAuth()
    )
    monkeypatch.setattr(lessons_api, "Lesson", lesson_cls)


def test_list_on_lessons(client: TestClient, monkeypatch) -> None:
    setup_admin(client)
    account_id = _create_account()
    _patch(monkeypatch)

    response = client.get(f"/api/accounts/{account_id}/lessons")
    assert response.status_code == 200, response.text
    assert response.json()["classrooms"][0]["courseName"] == "复变函数"


def test_list_on_lessons_session_expired(
    client: TestClient, monkeypatch
) -> None:
    setup_admin(client)
    account_id = _create_account()

    class ExpiredLesson(FakeLesson):
        def list_on_lessons(self):
            raise CheckinError(50000, "session expired")

    _patch(monkeypatch, ExpiredLesson)
    response = client.get(f"/api/accounts/{account_id}/lessons")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "YKT_SESSION_EXPIRED"
    with SessionLocal() as db:
        account = db.get(Account, account_id)
        assert account is not None
        assert account.status == "expired"
