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
