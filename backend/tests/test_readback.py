from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.core.crypto import get_cipher
from app.db.base import utcnow
from app.db.models import Account, CheckinRecord, User
from app.db.session import SessionLocal
from app.services import plans, readback


def _settings(**overrides):
    values = {
        "checkin_readback_enabled": True,
        "checkin_readback_initial_delay_seconds": 20,
        "checkin_readback_interval_seconds": 15,
        "checkin_readback_max_attempts": 4,
        "checkin_readback_max_interval_seconds": 300,
        "checkin_readback_max_age_minutes": 45,
        "checkin_source": 21,
        "plan_account_delay_min_seconds": 5.0,
        "plan_account_delay_max_seconds": 5.0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeAuth:
    trace = None

    def export_cookies(self):
        return {"sessionid": "rotated"}

    def close(self):
        return None


class FakeLesson:
    def __init__(self, auth, source=21):
        self.auth = auth
        self.source = source

    def wait_attend_state(self, classroom_id, lesson_id, attempts=0, interval=0):
        return {"found": True, "attend": True}


def _create_record(*, attend=False, next_delay=-1, attempts=1) -> int:
    cipher = get_cipher()
    with SessionLocal() as db:
        user = User(
            username=f"readback-{utcnow().timestamp()}",
            name="回读用户",
            password_hash="x",
            role="user",
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        account = Account(
            user_id=user.id,
            ykt_uid=f"readback-{utcnow().timestamp()}",
            name="回读账号",
            cookies_enc=cipher.encrypt({"sessionid": "x"}),
            status="active",
        )
        db.add(account)
        db.commit()
        db.refresh(account)
        record = CheckinRecord(
            user_id=user.id,
            account_id=account.id,
            classroom_id="c1",
            lesson_id="l1",
            course_name="线性代数",
            classroom_name="二班",
            request_ok=True,
            attend_status=attend,
            readback_attempts=attempts,
            next_readback_at=utcnow() + timedelta(seconds=next_delay),
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return record.id


def test_schedule_readback_resets_retry_window() -> None:
    settings = _settings()
    record = CheckinRecord(
        user_id=1,
        account_id=1,
        classroom_id="c1",
        lesson_id="l1",
        request_ok=True,
        attend_status=False,
        readback_attempts=7,
    )
    before = utcnow()
    readback.schedule_readback(record, settings=settings, reset=True)
    assert record.readback_attempts == 1
    assert record.next_readback_at is not None
    assert record.next_readback_at >= before + timedelta(seconds=19)

    record.attend_status = True
    readback.schedule_readback(record, settings=settings, reset=True)
    assert record.next_readback_at is None


def test_due_readback_confirms_attendance(
    client: TestClient, monkeypatch
) -> None:
    record_id = _create_record(attend=False)
    monkeypatch.setattr(readback, "get_settings", lambda: _settings())
    monkeypatch.setattr(readback, "open_account_session", lambda *args: FakeAuth())
    monkeypatch.setattr(readback, "Lesson", FakeLesson)
    monkeypatch.setattr(readback, "persist_session_cookies", lambda *args, **kwargs: False)

    confirmed = readback.run_due_readbacks()

    assert confirmed == [record_id]
    with SessionLocal() as db:
        record = db.get(CheckinRecord, record_id)
        assert record is not None
        assert record.attend_status is True
        assert record.next_readback_at is None
        assert record.readback_attempts == 2


def test_due_readback_retries_when_not_counted(
    client: TestClient, monkeypatch
) -> None:
    record_id = _create_record(attend=False)

    class FalseLesson(FakeLesson):
        def wait_attend_state(self, classroom_id, lesson_id, attempts=0, interval=0):
            return {"found": True, "attend": False}

    monkeypatch.setattr(readback, "get_settings", lambda: _settings())
    monkeypatch.setattr(readback, "open_account_session", lambda *args: FakeAuth())
    monkeypatch.setattr(readback, "Lesson", FalseLesson)
    monkeypatch.setattr(readback, "persist_session_cookies", lambda *args, **kwargs: False)

    assert readback.run_due_readbacks() == []

    with SessionLocal() as db:
        record = db.get(CheckinRecord, record_id)
        assert record is not None
        assert record.attend_status is False
        assert record.next_readback_at is not None
        assert record.readback_attempts == 2


def test_due_readback_stops_at_max_attempts(
    client: TestClient, monkeypatch
) -> None:
    record_id = _create_record(attend=False, attempts=3)

    class FalseLesson(FakeLesson):
        def wait_attend_state(self, classroom_id, lesson_id, attempts=0, interval=0):
            return {"found": True, "attend": False}

    monkeypatch.setattr(readback, "get_settings", lambda: _settings())
    monkeypatch.setattr(readback, "open_account_session", lambda *args: FakeAuth())
    monkeypatch.setattr(readback, "Lesson", FalseLesson)
    monkeypatch.setattr(readback, "persist_session_cookies", lambda *args, **kwargs: False)

    readback.run_due_readbacks()

    with SessionLocal() as db:
        record = db.get(CheckinRecord, record_id)
        assert record is not None
        assert record.readback_attempts == 4
        assert record.next_readback_at is None
        assert "自动回读已停止" in record.error_message


def test_plan_checkin_waits_between_accounts(
    client: TestClient, monkeypatch
) -> None:
    cipher = get_cipher()
    with SessionLocal() as db:
        user = User(
            username="delay-plan-user",
            name="延时用户",
            password_hash="x",
            role="user",
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        user_id = user.id
        for index in range(3):
            db.add(
                Account(
                    user_id=user_id,
                    ykt_uid=f"delay-{index}",
                    name=f"延时账号 {index}",
                    school_number="delay-plan-user",
                    cookies_enc=cipher.encrypt({"sessionid": "x"}),
                    status="active",
                )
            )
        db.commit()

    monkeypatch.setattr(plans, "get_settings", lambda: _settings())
    monkeypatch.setattr(
        plans,
        "_process_account",
        lambda *args, **kwargs: SimpleNamespace(
            checked=0, skipped=0, failed=0, notes=[]
        ),
    )
    sleeps: list[float] = []
    monkeypatch.setattr(plans.time_module, "sleep", lambda value: sleeps.append(value))

    plans._execute_plan(user_id, "morning")

    # 三个账号之间只等待两次。
    assert sleeps == [5.0, 5.0]


def test_plan_account_delay_range() -> None:
    settings = _settings(
        plan_account_delay_min_seconds=2.0,
        plan_account_delay_max_seconds=4.0,
    )
    values = [plans._inter_account_delay(settings) for _ in range(20)]
    assert all(2.0 <= value <= 4.0 for value in values)
    assert len(set(values)) > 1
