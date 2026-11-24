from __future__ import annotations

import json
from datetime import UTC, date, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.crypto import get_cipher
from app.db.models import Account, AuditLog, CheckinRecord, PlanRun, User, UserPlan
from app.db.session import SessionLocal
from app.services import plans
from tests.conftest import setup_admin


def test_user_can_join_and_leave_plans(client: TestClient) -> None:
    csrf = setup_admin(client)

    response = client.get("/api/plans")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["timezone"] == "UTC+8"
    assert [item["key"] for item in data["plans"]] == ["morning", "afternoon"]
    assert all(item["enabled"] is False for item in data["plans"])

    response = client.put(
        "/api/plans/morning",
        headers={"X-CSRF-Token": csrf},
        json={"enabled": True},
    )
    assert response.status_code == 200, response.text
    morning = response.json()
    assert morning["enabled"] is True
    assert morning["joined_at"] is not None
    assert morning["time"] == "08:00"

    response = client.put(
        "/api/plans/morning",
        headers={"X-CSRF-Token": csrf},
        json={"enabled": False},
    )
    assert response.status_code == 200
    assert response.json()["enabled"] is False

    assert (
        client.put(
            "/api/plans/evening",
            headers={"X-CSRF-Token": csrf},
            json={"enabled": True},
        ).status_code
        == 422
    )


def test_due_plan_runs_once_per_day(monkeypatch) -> None:
    with SessionLocal() as db:
        user = User(
            username="planner",
            name="计划用户",
            password_hash="x",
            role="user",
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        user_id = user.id

    target = plans.plan_target("morning", date(2026, 11, 23))
    with SessionLocal() as db:
        db.add(
            UserPlan(
                user_id=user_id,
                plan="morning",
                enabled=True,
                joined_at=target.astimezone(UTC) - timedelta(hours=1),
            )
        )
        db.commit()

    monkeypatch.setattr(
        plans,
        "get_settings",
        lambda: SimpleNamespace(
            plan_enabled=True,
            plan_grace_minutes=90,
            plan_utc_offset_hours=8,
        ),
    )
    calls: list[tuple[int, str]] = []

    def fake_execute(user_id: int, plan_key: str):
        calls.append((user_id, plan_key))
        return "success", 1, 0, 0, "成功签到 1 个"

    monkeypatch.setattr(plans, "_execute_plan", fake_execute)
    monkeypatch.setattr(plans, "_notify_plan", lambda *args: None)

    executed = plans.run_due_plans(now=target + timedelta(minutes=5))
    assert len(executed) == 1
    assert executed[0]["checked"] == 1
    assert calls == [(user_id, "morning")]

    # 同一天再次检查不会重复执行。
    assert plans.run_due_plans(now=target + timedelta(minutes=10)) == []
    assert calls == [(user_id, "morning")]

    with SessionLocal() as db:
        runs = list(db.scalars(select(PlanRun).where(PlanRun.user_id == user_id)))
    assert len(runs) == 1
    assert runs[0].status == "success"
    assert runs[0].checked == 1


def test_plan_after_grace_or_joined_late_does_not_run(monkeypatch) -> None:
    with SessionLocal() as db:
        user = User(
            username="late-planner",
            name="晚加入用户",
            password_hash="x",
            role="user",
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        user_id = user.id

    target = plans.plan_target("afternoon", date(2026, 11, 23))
    with SessionLocal() as db:
        db.add(
            UserPlan(
                user_id=user_id,
                plan="afternoon",
                enabled=True,
                joined_at=target.astimezone(UTC) + timedelta(minutes=10),
            )
        )
        db.commit()

    monkeypatch.setattr(
        plans,
        "get_settings",
        lambda: SimpleNamespace(
            plan_enabled=True,
            plan_grace_minutes=90,
            plan_utc_offset_hours=8,
        ),
    )
    monkeypatch.setattr(
        plans, "_execute_plan", lambda *args: (_ for _ in ()).throw(AssertionError())
    )
    # 加入时间晚于计划时间，不补跑今天。
    assert plans.run_due_plans(now=target + timedelta(minutes=20)) == []
    # 超过补跑窗口也不执行。
    assert plans.run_due_plans(now=target + timedelta(minutes=120)) == []


def test_auto_checkin_records_success(monkeypatch) -> None:
    cipher = get_cipher()
    with SessionLocal() as db:
        user = User(
            username="auto-checkin",
            name="自动签到用户",
            password_hash="x",
            role="user",
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        user_id = user.id
        account = Account(
            user_id=user_id,
            ykt_uid="auto-1",
            name="自动账号",
            school_number="auto-checkin",
            cookies_enc=cipher.encrypt({"sessionid": "x"}),
            status="active",
        )
        db.add(account)
        db.commit()
        db.refresh(account)
        account_id = account.id

    class FakeAuth:
        def export_cookies(self):
            return {"sessionid": "x"}

        def close(self):
            return None

    class FakeLesson:
        source = 21
        last_bearer_token = "bearer"
        last_lesson_token = "lesson"

        def __init__(self, auth, source=21):
            self.auth = auth

        def list_on_lessons(self):
            return [
                {
                    "lessonId": "l1",
                    "classroomId": "c1",
                    "courseName": "高等数学",
                    "classroomName": "一班",
                }
            ]

        def checkin_lesson(self, lesson_id):
            assert lesson_id == "l1"
            return {"lessonToken": "lesson"}

        def wait_attend_state(self, classroom_id, lesson_id, **kwargs):
            assert (classroom_id, lesson_id) == ("c1", "l1")
            return {"found": True, "attend": True}

    monkeypatch.setattr(
        plans,
        "get_settings",
        lambda: SimpleNamespace(
            checkin_source=21,
            plan_enabled=True,
            plan_grace_minutes=90,
            plan_utc_offset_hours=8,
        ),
    )
    monkeypatch.setattr(plans, "open_account_session", lambda *args: FakeAuth())
    monkeypatch.setattr(plans, "Lesson", FakeLesson)
    monkeypatch.setattr(plans, "persist_session_cookies", lambda *args, **kwargs: False)

    result = plans._process_account(user_id, account_id, plan_key="morning")
    assert result.checked == 1
    assert result.failed == 0

    with SessionLocal() as db:
        record = db.scalar(select(CheckinRecord).where(CheckinRecord.account_id == account_id))
        assert record is not None
        assert record.request_ok is True
        assert record.attend_status is True
        assert record.course_name == "高等数学"
        assert record.source == 21
        assert record.bearer_token_enc


def test_empty_plan_run_is_not_warning(client, monkeypatch) -> None:
    with SessionLocal() as db:
        user = User(
            username="empty-planner",
            name="空计划用户",
            password_hash="x",
            role="user",
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        user_id = user.id

    target = plans.plan_target("morning", date(2026, 11, 23))
    with SessionLocal() as db:
        db.add(
            UserPlan(
                user_id=user_id,
                plan="morning",
                enabled=True,
                joined_at=target.astimezone(UTC) - timedelta(hours=1),
            )
        )
        db.commit()

    monkeypatch.setattr(
        plans,
        "get_settings",
        lambda: SimpleNamespace(
            plan_enabled=True,
            plan_grace_minutes=90,
            plan_utc_offset_hours=8,
        ),
    )
    monkeypatch.setattr(
        plans,
        "_execute_plan",
        lambda *args: ("empty", 0, 0, 0, "当前没有进行中的课堂"),
    )
    monkeypatch.setattr(plans, "_notify_plan", lambda *args: None)

    executed = plans.run_due_plans(now=target + timedelta(minutes=5))
    assert executed[0]["status"] == "empty"

    with SessionLocal() as db:
        row = db.scalar(
            select(AuditLog)
            .where(AuditLog.action == "plan.run")
            .order_by(AuditLog.id.desc())
        )
        assert row is not None
        detail = json.loads(row.detail)
        assert detail["status"] == "info"
