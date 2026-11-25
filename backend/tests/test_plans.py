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
    sleeps: list[float] = []
    monkeypatch.setattr(plans.time_module, "sleep", lambda value: sleeps.append(value))

    result = plans._process_account(user_id, account_id, plan_key="morning")
    assert result.checked == 1
    assert result.failed == 0
    # 真正发起签到前等待了一个全局随机间隔（测试 settings 缺字段时默认 5-15s）。
    assert len(sleeps) == 1
    assert 5.0 <= sleeps[0] <= 15.0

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


def _plan_settings(**overrides: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "checkin_source": 21,
        "checkin_readback_enabled": False,
        "plan_enabled": True,
        "plan_grace_minutes": 90,
        "plan_utc_offset_hours": 8,
        # 固定为 5s，方便断言全局节流产生的等待时长。
        "plan_account_delay_min_seconds": 5.0,
        "plan_account_delay_max_seconds": 5.0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _create_plan_user(username: str, *, accounts: int = 1) -> tuple[int, list[int]]:
    cipher = get_cipher()
    with SessionLocal() as db:
        user = User(
            username=username,
            name=f"节流用户 {username}",
            password_hash="x",
            role="user",
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        account_ids: list[int] = []
        for index in range(accounts):
            account = Account(
                user_id=user.id,
                ykt_uid=f"{username}-a{index}",
                name=f"节流账号 {username}-{index}",
                # 账号必须与用户学号（username）一致才视为已授权。
                school_number=username,
                cookies_enc=cipher.encrypt({"sessionid": "x"}),
                status="active",
            )
            db.add(account)
            db.commit()
            db.refresh(account)
            account_ids.append(account.id)
    return user.id, account_ids


def _install_throttle_fakes(
    monkeypatch,
    events: list[tuple[str, object]],
    *,
    lessons_per_account: int = 1,
) -> None:
    """替换雨课堂网络层，并把 sleep 记录进 events（不产生真实等待）。"""

    class FakeAuth:
        def __init__(self, tag: str) -> None:
            self.tag = tag
            self.trace = None

        def export_cookies(self) -> dict[str, str]:
            return {"sessionid": "x"}

        def close(self) -> None:
            return None

    class FakeLesson:
        source = 21
        last_bearer_token = "bearer"
        last_lesson_token = "lesson"

        def __init__(self, auth: FakeAuth, source: int = 21) -> None:
            self.auth = auth
            self.source = source

        def list_on_lessons(self) -> list[dict[str, str]]:
            return [
                {
                    "lessonId": f"{self.auth.tag}-l{index}",
                    "classroomId": f"{self.auth.tag}-c{index}",
                    "courseName": "测试课程",
                    "classroomName": "测试班级",
                }
                for index in range(lessons_per_account)
            ]

        def checkin_lesson(self, lesson_id: str) -> dict[str, str]:
            events.append(("checkin", self.auth.tag))
            return {"lessonToken": "lesson"}

        def wait_attend_state(self, classroom_id, lesson_id, **kwargs):
            return {"found": True, "attend": True}

    monkeypatch.setattr(
        plans,
        "open_account_session",
        lambda account, cipher, settings: FakeAuth(account.ykt_uid),
    )
    monkeypatch.setattr(plans, "Lesson", FakeLesson)
    monkeypatch.setattr(plans, "persist_session_cookies", lambda *args, **kwargs: False)
    monkeypatch.setattr(
        plans.time_module,
        "sleep",
        lambda seconds: events.append(("sleep", seconds)),
    )


def test_global_throttle_spaces_checkins_across_users(
    client: TestClient, monkeypatch
) -> None:
    user_a, accounts_a = _create_plan_user("throttle-a")
    user_b, accounts_b = _create_plan_user("throttle-b")
    target = plans.plan_target("morning", date(2026, 11, 23))
    with SessionLocal() as db:
        for user_id in (user_a, user_b):
            db.add(
                UserPlan(
                    user_id=user_id,
                    plan="morning",
                    enabled=True,
                    joined_at=target.astimezone(UTC) - timedelta(hours=1),
                )
            )
        db.commit()

    events: list[tuple[str, object]] = []
    _install_throttle_fakes(monkeypatch, events)
    monkeypatch.setattr(plans, "get_settings", lambda: _plan_settings())
    monkeypatch.setattr(plans, "_notify_plan", lambda *args: None)

    executed = plans.run_due_plans(now=target + timedelta(minutes=5))

    assert {item["user_id"] for item in executed} == {user_a, user_b}
    assert all(item["status"] == "success" for item in executed)
    # 跨用户顺序执行时，每个签到请求前都有一个全局随机等待。
    assert [kind for kind, _ in events] == ["sleep", "checkin", "sleep", "checkin"]
    assert [value for kind, value in events if kind == "sleep"] == [5.0, 5.0]
    checkin_tags = [value for kind, value in events if kind == "checkin"]
    assert set(checkin_tags) == {"throttle-a-a0", "throttle-b-a0"}

    with SessionLocal() as db:
        records = list(
            db.scalars(
                select(CheckinRecord).where(
                    CheckinRecord.account_id.in_(
                        [accounts_a[0], accounts_b[0]]
                    )
                )
            )
        )
    assert len(records) == 2
    assert all(record.request_ok for record in records)


def test_global_throttle_covers_same_user_accounts(client: TestClient, monkeypatch) -> None:
    user_id, account_ids = _create_plan_user("throttle-multi", accounts=2)
    events: list[tuple[str, object]] = []
    _install_throttle_fakes(monkeypatch, events)

    waits: list[tuple[int | None, bool]] = []
    original_wait = plans._wait_before_checkin

    def spy(settings, *, account_id=None, covered=False):
        waits.append((account_id, covered))
        return original_wait(settings, account_id=account_id, covered=covered)

    monkeypatch.setattr(plans, "_wait_before_checkin", spy)
    monkeypatch.setattr(plans, "get_settings", lambda: _plan_settings())

    status, checked, skipped, failed, _message = plans._execute_plan(user_id, "morning")

    assert (status, checked, skipped, failed) == ("success", 2, 0, 0)
    # 同一用户的多个账号也全部经过全局节流入口；第二个账号的首次签到
    # 由账号级随机等待覆盖，因此没有双重等待。
    assert waits == [(account_ids[0], False), (account_ids[1], True)]
    assert events == [
        ("sleep", 5.0),
        ("checkin", "throttle-multi-a0"),
        ("sleep", 5.0),
        ("checkin", "throttle-multi-a1"),
    ]


def test_global_throttle_waits_only_before_checkin(
    client: TestClient, monkeypatch
) -> None:
    user_id, account_ids = _create_plan_user("throttle-empty")
    events: list[tuple[str, object]] = []
    _install_throttle_fakes(monkeypatch, events, lessons_per_account=0)
    monkeypatch.setattr(plans, "get_settings", lambda: _plan_settings())

    result = plans._process_account(user_id, account_ids[0], plan_key="morning")

    assert (result.checked, result.skipped, result.failed) == (0, 0, 0)
    # 没有需要签到的课堂时不产生任何额外等待。
    assert events == []


def test_global_throttle_default_interval_and_covered(monkeypatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(plans.time_module, "sleep", lambda value: sleeps.append(value))

    # 测试里的 SimpleNamespace 缺少延迟字段时使用 5-15s 默认值。
    waited = plans._wait_before_checkin(SimpleNamespace(), account_id=1)
    assert 5.0 <= waited <= 15.0
    assert sleeps == [waited]

    # 账号级等待已覆盖时不再重复等待。
    assert plans._wait_before_checkin(SimpleNamespace(), account_id=2, covered=True) == 0.0
    assert sleeps == [waited]

    # 配置为 0 时不等待。
    zero_settings = SimpleNamespace(
        plan_account_delay_min_seconds=0.0,
        plan_account_delay_max_seconds=0.0,
    )
    assert plans._wait_before_checkin(zero_settings, account_id=3) == 0.0
    assert sleeps == [waited]
