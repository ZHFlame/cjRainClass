from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api import checkins as checkins_api
from app.core.crypto import get_cipher
from app.db.models import Account, CheckinRecord
from app.db.session import SessionLocal
from app.services.yuketang.errors import CheckinError, is_dynamic_qr_error
from tests.conftest import setup_admin


def _create_account() -> int:
    with SessionLocal() as db:
        account = Account(
            user_id=1,
            ykt_uid="59053419",
            name="测试用户",
            school_number="admin",
            cookies_enc=get_cipher().encrypt({"sessionid": "old-cookie"}),
            status="active",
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


class SuccessLesson:
    last_source = None

    def __init__(self, *args, source=21, **kwargs):
        self.source = source
        SuccessLesson.last_source = source

    def checkin_lesson(self, lesson_id):
        return {"role": 5}

    def wait_attend_state(self, classroom_id, lesson_id):
        return {"found": True, "attend": True}


def _patch(monkeypatch, lesson_cls=SuccessLesson):
    monkeypatch.setattr(
        checkins_api, "open_account_session", lambda *args, **kwargs: FakeAuth()
    )
    monkeypatch.setattr(checkins_api, "Lesson", lesson_cls)


def _payload(account_id: int, source: int | None = None) -> dict:
    data = {
        "account_id": account_id,
        "classroom_id": "26000001",
        "lesson_id": "111",
        "course_name": "复变函数",
        "classroom_name": "上午班",
    }
    if source is not None:
        data["source"] = source
    return data


def test_checkin_success_and_idempotent(client: TestClient, monkeypatch) -> None:
    csrf = setup_admin(client)
    account_id = _create_account()
    _patch(monkeypatch)

    response = client.post(
        "/api/checkins", headers={"X-CSRF-Token": csrf}, json=_payload(account_id)
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["request_ok"] is True
    assert body["attend_status"] is True
    assert body["already"] is False
    assert "考勤已计入" in body["message"]

    response = client.post(
        "/api/checkins", headers={"X-CSRF-Token": csrf}, json=_payload(account_id)
    )
    assert response.status_code == 200
    assert response.json()["already"] is True

    with SessionLocal() as db:
        records = db.query(CheckinRecord).all()
        assert len(records) == 1
        assert records[0].attend_status is True


def test_checkin_readback_false_is_reported(client: TestClient, monkeypatch) -> None:
    csrf = setup_admin(client)
    account_id = _create_account()

    class FalseLesson(SuccessLesson):
        def wait_attend_state(self, classroom_id, lesson_id):
            return {"found": True, "attend": False}

    _patch(monkeypatch, FalseLesson)
    response = client.post(
        "/api/checkins", headers={"X-CSRF-Token": csrf}, json=_payload(account_id)
    )
    assert response.status_code == 200
    assert response.json()["request_ok"] is True
    assert response.json()["attend_status"] is False
    assert "尚未计入" in response.json()["message"]


def test_checkin_false_schedules_automatic_readback(
    client: TestClient, monkeypatch
) -> None:
    csrf = setup_admin(client)
    account_id = _create_account()

    class FalseLesson(SuccessLesson):
        def wait_attend_state(self, classroom_id, lesson_id):
            return {"found": True, "attend": False}

    _patch(monkeypatch, FalseLesson)
    monkeypatch.setattr(
        checkins_api,
        "get_settings",
        lambda: SimpleNamespace(
            checkin_source=21,
            dynamic_checkin_source=46,
            checkin_readback_enabled=True,
            checkin_readback_initial_delay_seconds=20,
            checkin_readback_max_attempts=8,
        ),
    )

    response = client.post(
        "/api/checkins", headers={"X-CSRF-Token": csrf}, json=_payload(account_id)
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["attend_status"] is False
    assert body["readback_attempts"] == 1
    assert body["next_readback_at"] is not None


def test_checkin_session_expired_marks_account(client: TestClient, monkeypatch) -> None:
    csrf = setup_admin(client)
    account_id = _create_account()

    class ExpiredLesson(SuccessLesson):
        def checkin_lesson(self, lesson_id):
            raise CheckinError(50000, "session expired")

    _patch(monkeypatch, ExpiredLesson)
    response = client.post(
        "/api/checkins", headers={"X-CSRF-Token": csrf}, json=_payload(account_id)
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "YKT_SESSION_EXPIRED"

    with SessionLocal() as db:
        account = db.get(Account, account_id)
        assert account is not None
        assert account.status == "expired"
        record = db.query(CheckinRecord).one()
        assert record.request_ok is False
        assert record.error_code == 50000


def test_checkin_history_is_scoped_to_user(client: TestClient, monkeypatch) -> None:
    csrf = setup_admin(client)
    account_id = _create_account()
    _patch(monkeypatch)
    client.post(
        "/api/checkins", headers={"X-CSRF-Token": csrf}, json=_payload(account_id)
    )

    history = client.get("/api/checkins").json()
    assert len(history) == 1
    assert history[0]["lesson_id"] == "111"


def _create_record(account_id: int, *, request_ok: bool = True, attend=None) -> int:
    with SessionLocal() as db:
        record = CheckinRecord(
            user_id=1,
            account_id=account_id,
            classroom_id="26000001",
            lesson_id="111",
            course_name="复变函数",
            classroom_name="上午班",
            request_ok=request_ok,
            attend_status=attend,
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return record.id


def test_refresh_attend_state_does_not_resubmit(
    client: TestClient, monkeypatch
) -> None:
    csrf = setup_admin(client)
    account_id = _create_account()
    record_id = _create_record(account_id, attend=False)

    class RefreshedLesson(SuccessLesson):
        def checkin_lesson(self, lesson_id):
            raise AssertionError("重新回读不应提交签到")

        def wait_attend_state(self, classroom_id, lesson_id, **kwargs):
            return {"found": True, "attend": True}

    _patch(monkeypatch, RefreshedLesson)
    response = client.post(
        f"/api/checkins/{record_id}/refresh",
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["attend_status"] is True
    assert "考勤已计入" in body["message"]

    with SessionLocal() as db:
        record = db.get(CheckinRecord, record_id)
        assert record is not None
        assert record.attend_status is True


def test_refresh_requires_successful_checkin(client: TestClient) -> None:
    csrf = setup_admin(client)
    account_id = _create_account()
    record_id = _create_record(account_id, request_ok=False)

    response = client.post(
        f"/api/checkins/{record_id}/refresh",
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 400


def test_refresh_missing_record(client: TestClient) -> None:
    csrf = setup_admin(client)
    response = client.post(
        "/api/checkins/99999/refresh",
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 404


def test_refresh_session_expired_marks_account(
    client: TestClient, monkeypatch
) -> None:
    csrf = setup_admin(client)
    account_id = _create_account()
    record_id = _create_record(account_id, attend=False)

    class ExpiredReadback(SuccessLesson):
        def wait_attend_state(self, classroom_id, lesson_id, **kwargs):
            raise CheckinError(50000, "session expired")

    _patch(monkeypatch, ExpiredReadback)
    response = client.post(
        f"/api/checkins/{record_id}/refresh",
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "YKT_SESSION_EXPIRED"

    with SessionLocal() as db:
        account = db.get(Account, account_id)
        assert account is not None
        assert account.status == "expired"
        record = db.get(CheckinRecord, record_id)
        assert record is not None
        assert record.error_code == 50000


def test_dynamic_qr_error_requires_confirmation_and_retries_with_46(
    client: TestClient, monkeypatch
) -> None:
    csrf = setup_admin(client)
    account_id = _create_account()

    class DynamicQRLesson(SuccessLesson):
        def checkin_lesson(self, lesson_id):
            if self.source == 21:
                raise CheckinError(50070, "DYNAMIC_QR_CHECK_IN_REFUSED")
            return {"role": 5}

    _patch(monkeypatch, DynamicQRLesson)

    response = client.post(
        "/api/checkins", headers={"X-CSRF-Token": csrf}, json=_payload(account_id)
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "YKT_DYNAMIC_QR_REQUIRED"
    assert detail["requires_dynamic_source"] is True
    assert "动态二维码" in detail["message"]
    assert SuccessLesson.last_source == 21

    with SessionLocal() as db:
        record = db.query(CheckinRecord).one()
        assert record.request_ok is False
        assert record.error_code == 50070

    response = client.post(
        "/api/checkins",
        headers={"X-CSRF-Token": csrf},
        json=_payload(account_id, source=46),
    )
    assert response.status_code == 200, response.text
    assert response.json()["request_ok"] is True
    assert SuccessLesson.last_source == 46
    with SessionLocal() as db:
        record = db.query(CheckinRecord).one()
        assert record.request_ok is True


def test_dynamic_qr_error_on_source_46_is_generic_error(
    client: TestClient, monkeypatch
) -> None:
    csrf = setup_admin(client)
    account_id = _create_account()

    class AlwaysDynamic(SuccessLesson):
        def checkin_lesson(self, lesson_id):
            raise CheckinError(50070, "DYNAMIC_QR_CHECK_IN_REFUSED")

    _patch(monkeypatch, AlwaysDynamic)
    response = client.post(
        "/api/checkins",
        headers={"X-CSRF-Token": csrf},
        json=_payload(account_id, source=46),
    )
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "YKT_ERROR"


def test_checkin_rejects_unknown_source(client: TestClient) -> None:
    csrf = setup_admin(client)
    account_id = _create_account()
    response = client.post(
        "/api/checkins",
        headers={"X-CSRF-Token": csrf},
        json=_payload(account_id, source=99),
    )
    assert response.status_code == 422


def test_dynamic_qr_error_detection() -> None:
    assert is_dynamic_qr_error(50070)
    assert is_dynamic_qr_error(51201)
    assert is_dynamic_qr_error(None, "动态二维码签到")
    assert is_dynamic_qr_error(None, "DYNAMIC_QR_CHECK_IN_REFUSED")
    assert not is_dynamic_qr_error(50000, "session expired")
