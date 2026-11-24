from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.crypto import get_cipher
from app.db.models import Account, CheckinRecord, ClassroomAnswer
from app.db.session import SessionLocal
from app.services.audit import record_audit
from tests.conftest import setup_admin


def _create_user(client: TestClient, csrf: str) -> dict:
    response = client.post(
        "/api/admin/users",
        headers={"X-CSRF-Token": csrf},
        json={"name": "张三", "student_number": "20260001", "password": "user-pass-123"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _seed_activity(user_id: int) -> None:
    cipher = get_cipher()
    with SessionLocal() as db:
        account = Account(
            user_id=user_id,
            ykt_uid="ykt-1001",
            name="雨课堂张三",
            school_number="20260001",
            cookies_enc=cipher.encrypt({"sessionid": "x"}),
            status="active",
        )
        db.add(account)
        db.flush()
        db.add(
            CheckinRecord(
                user_id=user_id,
                account_id=account.id,
                classroom_id="c1",
                lesson_id="l1",
                course_name="高等数学",
                classroom_name="一班",
                request_ok=True,
                attend_status=True,
                source=21,
            )
        )
        db.add(
            ClassroomAnswer(
                user_id=user_id,
                account_id=account.id,
                lesson_id="l1",
                problem_id="p1",
                problem_type=1,
                answer_json='["A"]',
                late=False,
                attempt=1,
                success=True,
                response_code=0,
                response_message="OK",
            )
        )
        db.commit()


def test_admin_sees_all_users_activity(client: TestClient) -> None:
    csrf = setup_admin(client)
    user = _create_user(client, csrf)
    _seed_activity(user["id"])
    record_audit(
        user_id=user["id"],
        action="account.add",
        message="扫码添加雨课堂账号「雨课堂张三」",
        status="success",
        account_name="雨课堂张三",
    )

    response = client.get("/api/admin/logs")
    assert response.status_code == 200, response.text
    logs = response.json()
    kinds = {item["kind"] for item in logs}
    assert {"audit", "checkin", "answer"}.issubset(kinds)

    checkin = next(item for item in logs if item["kind"] == "checkin")
    assert checkin["user_name"] == "张三"
    assert checkin["student_number"] == "20260001"
    assert checkin["account_name"] == "雨课堂张三"
    assert checkin["status"] == "success"
    assert checkin["label"] == "签到"

    answer = next(item for item in logs if item["kind"] == "answer")
    assert answer["user_name"] == "张三"
    assert answer["message"].startswith("单选题")
    assert answer["detail"].startswith("题目 p1")

    add_log = next(item for item in logs if item["action"] == "account.add")
    assert add_log["user_name"] == "张三"
    assert add_log["account_name"] == "雨课堂张三"

    admin_audit = next(item for item in logs if item["action"] == "admin.user_create")
    assert admin_audit["user_name"] == "管理员"
    assert "20260001" in admin_audit["message"]

    # 时间倒序。
    timestamps = [item["created_at"] for item in logs]
    assert timestamps == sorted(timestamps, reverse=True)

    filtered = client.get(f"/api/admin/logs?user_id={user['id']}")
    assert filtered.status_code == 200
    assert filtered.json()
    assert all(item["user_id"] == user["id"] for item in filtered.json())

    only_answer = client.get("/api/admin/logs?kind=answer")
    assert only_answer.status_code == 200
    assert only_answer.json()
    assert all(item["kind"] == "answer" for item in only_answer.json())


def test_admin_logs_include_auth_actions_and_reject_non_admin(client: TestClient) -> None:
    csrf = setup_admin(client)
    user = _create_user(client, csrf)

    client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    login = client.post(
        "/api/auth/login",
        json={"student_number": "20260001", "password": "user-pass-123"},
    )
    assert login.status_code == 200
    user_csrf = client.get("/api/auth/me").json()["csrf_token"]
    assert client.get("/api/admin/logs").status_code == 403
    client.post("/api/auth/logout", headers={"X-CSRF-Token": user_csrf})

    # 故意输错密码，产生登录失败记录。
    bad = client.post(
        "/api/auth/login",
        json={"student_number": "20260001", "password": "wrong-password"},
    )
    assert bad.status_code == 401

    admin_login = client.post(
        "/api/auth/login",
        json={"student_number": "admin", "password": "password123"},
    )
    assert admin_login.status_code == 200

    response = client.get("/api/admin/logs?kind=audit&limit=100")
    assert response.status_code == 200
    actions = {item["action"] for item in response.json()}
    assert {"auth.login", "auth.logout", "auth.login_failed"}.issubset(actions)
    failed = next(item for item in response.json() if item["action"] == "auth.login_failed")
    assert failed["status"] == "danger"
    assert failed["user_id"] == user["id"]


def test_empty_plan_log_is_displayed_as_info(client: TestClient) -> None:
    setup_admin(client)
    record_audit(
        user_id=1,
        action="plan.run",
        message="8 点巡课：当前没有进行中的课堂",
        status="warning",
    )
    response = client.get("/api/admin/logs?kind=audit")
    assert response.status_code == 200
    item = next(row for row in response.json() if row["action"] == "plan.run")
    assert item["status"] == "info"
