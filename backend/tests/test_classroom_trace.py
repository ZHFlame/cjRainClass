from __future__ import annotations

import json

from app.config import Settings
from app.services.classroom_trace import get_trace


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_trace_redacts_tokens_and_preserves_protocol_shape(tmp_path) -> None:
    settings = Settings(
        data_dir=tmp_path,
        classroom_trace=True,
        classroom_trace_dir=tmp_path / "trace",
    )
    trace = get_trace(settings, 1, "lesson-1")
    assert trace is not None

    trace.http_request(
        "req-1",
        "POST",
        "https://changjiang.yuketang.cn/api/v3/lesson/checkin?token=secret&lessonId=l1",
        {"Cookie": "sessionid=secret", "set-auth": "bearer-secret"},
        json.dumps({"lessonId": "l1", "source": 21}).encode(),
        "application/json",
    )
    trace.http_response(
        "req-1",
        "POST",
        "https://changjiang.yuketang.cn/api/v3/lesson/checkin",
        200,
        {"set-auth": "bearer-secret"},
        json.dumps(
            {"code": 0, "data": {"lessonToken": "lesson-secret"}}
        ).encode(),
        "application/json",
    )
    trace.ws("send", {"op": "hello", "userid": "1001", "auth": "lesson-secret"})
    trace.ws(
        "recv",
        json.dumps(
            {
                "op": "unlockproblem",
                "problem": {
                    "prob": "p1",
                    "problemType": 2,
                    "body": "题干",
                    "limit": 30,
                    "answers": [["A"]],
                },
            },
            ensure_ascii=False,
        ),
    )

    text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in trace.directory.glob("*.jsonl")
    )
    assert "secret" not in text
    assert "1001" not in text
    assert "<redacted>" in text

    http_events = read_jsonl(trace.directory / "http.jsonl")
    assert http_events[0]["url"].endswith("lessonId=l1")
    assert http_events[0]["headers"]["Cookie"] == "<redacted>"
    assert http_events[1]["body"]["data"]["lessonToken"] == "<redacted>"
    ws_events = read_jsonl(trace.directory / "ws.jsonl")
    assert ws_events[0]["payload"]["auth"] == "<redacted>"
    received = ws_events[1]["payload"]
    assert received["problem"]["prob"] == "p1"
    assert received["problem"]["limit"] == 30
    assert received["problem"]["answers"] == [["<redacted:text len=1>"]]


def test_trace_disabled_returns_none(tmp_path) -> None:
    settings = Settings(
        data_dir=tmp_path,
        classroom_trace=False,
        classroom_trace_dir=tmp_path / "trace",
    )
    assert get_trace(settings, 1, "l1") is None


def test_auth_hooks_capture_classroom_http(tmp_path) -> None:
    import httpx

    from app.services.yuketang.client import RainClassAuth
    from app.services.yuketang.lesson import Lesson

    settings = Settings(
        data_dir=tmp_path,
        classroom_trace=True,
        classroom_trace_dir=tmp_path / "trace",
    )
    trace = get_trace(settings, 1, "l1")
    assert trace is not None

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"code": 0, "data": {"lessonToken": "lesson-secret"}},
            headers={"set-auth": "bearer-secret"},
        )

    auth = RainClassAuth(
        base_url="https://changjiang.yuketang.cn",
        transport=httpx.MockTransport(handler),
        uid="1001",
    )
    auth.trace = trace
    try:
        Lesson(auth, source=21).checkin_lesson("l1")
    finally:
        auth.close()

    events = read_jsonl(trace.directory / "http.jsonl")
    assert [event["kind"] for event in events] == ["request", "response"]
    assert events[0]["body"]["lessonId"] == "l1"
    assert events[1]["body"]["data"]["lessonToken"] == "<redacted>"
    assert events[1]["headers"]["set-auth"] == "<redacted>"


def test_frontend_events_are_redacted(tmp_path) -> None:
    settings = Settings(
        data_dir=tmp_path,
        classroom_trace=True,
        classroom_trace_dir=tmp_path / "trace",
    )
    trace = get_trace(settings, 1, "l1")
    assert trace is not None
    trace.frontend(
        "session-1",
        "submit_start",
        {"problem_id": "p1", "text": "我的答案", "answer_len": 4},
        ts=123,
    )
    events = read_jsonl(trace.directory / "frontend.jsonl")
    assert events[0]["session_id"] == "session-1"
    assert events[0]["event"] == "submit_start"
    assert events[0]["data"]["problem_id"] == "p1"
    assert events[0]["data"]["text"] == "<redacted:text len=4>"
    assert "我的答案" not in (trace.directory / "frontend.jsonl").read_text(
        encoding="utf-8"
    )


def test_frontend_trace_endpoint_is_noop_when_disabled(client) -> None:
    from app.core.crypto import get_cipher
    from app.db.models import Account
    from app.db.session import SessionLocal
    from tests.conftest import setup_admin

    csrf = setup_admin(client)
    with SessionLocal() as db:
        account = Account(
            user_id=1,
            ykt_uid="1001",
            name="测试",
            school_number="admin",
            cookies_enc=get_cipher().encrypt({"sessionid": "x"}),
            status="active",
        )
        db.add(account)
        db.commit()
        account_id = account.id

    response = client.post(
        f"/api/accounts/{account_id}/lessons/l1/classroom/trace-events",
        json={
            "session_id": "s1",
            "events": [{"event": "page_open", "data": {"x": 1}}],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json()["enabled"] is False


def test_frontend_trace_endpoint_writes_when_enabled(client, monkeypatch, tmp_path) -> None:
    from app.api import classrooms as classrooms_api
    from app.core.crypto import get_cipher
    from app.db.models import Account
    from app.db.session import SessionLocal
    from tests.conftest import setup_admin

    csrf = setup_admin(client)
    settings = Settings(
        data_dir=tmp_path,
        classroom_trace=True,
        classroom_trace_dir=tmp_path / "trace",
    )
    monkeypatch.setattr(classrooms_api, "get_settings", lambda: settings)

    with SessionLocal() as db:
        account = Account(
            user_id=1,
            ykt_uid="1001",
            name="测试",
            school_number="admin",
            cookies_enc=get_cipher().encrypt({"sessionid": "x"}),
            status="active",
        )
        db.add(account)
        db.commit()
        account_id = account.id

    response = client.post(
        f"/api/accounts/{account_id}/lessons/l2/classroom/trace-events",
        json={
            "session_id": "s2",
            "events": [
                {"event": "submit_start", "ts": 1, "data": {"text": "秘密"}}
            ],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json()["enabled"] is True
    files = list((tmp_path / "trace").glob("*/frontend.jsonl"))
    assert files
    assert "秘密" not in files[0].read_text(encoding="utf-8")


def test_ws_handshake_is_traced_and_redacted(tmp_path) -> None:
    from types import SimpleNamespace

    from app.services.classroom_rooms import ClassroomRoom, RoomCredentials

    settings = Settings(
        data_dir=tmp_path,
        classroom_trace=True,
        classroom_trace_dir=tmp_path / "trace",
    )
    manager = SimpleNamespace(
        settings=settings,
        upstream_base_url="https://changjiang.yuketang.cn",
        upstream_ws_url="",
    )
    room = ClassroomRoom(
        manager,
        RoomCredentials(
            account_id=1,
            user_id=1,
            lesson_id="l1",
            classroom_id="c1",
            course_name="测试",
            classroom_name="测试班",
            ykt_uid="1001",
            bearer_token="bearer",
            lesson_token="lesson",
        ),
    )
    ws = SimpleNamespace(
        request=SimpleNamespace(
            path="/wsapp/",
            headers={"Cookie": "sessionid=secret", "User-Agent": "Android"},
        ),
        response=SimpleNamespace(
            status_code=101,
            headers={"set-auth": "bearer-secret"},
        ),
        subprotocol=None,
        remote_address=("127.0.0.1", 1234),
    )
    room._trace_handshake(ws)
    events = read_jsonl(room.trace.directory / "ws.jsonl")
    handshake = events[-1]["payload"]
    assert handshake["status"] == 101
    assert handshake["request_headers"]["Cookie"] == "<redacted>"
    assert handshake["response_headers"]["set-auth"] == "<redacted>"
