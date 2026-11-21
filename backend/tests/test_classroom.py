from __future__ import annotations

import json
from types import SimpleNamespace

import httpx

from app.api.classrooms import _normalize_result
from app.core.crypto import get_cipher
from app.db.models import Account, CheckinRecord
from app.db.session import SessionLocal
from app.schemas.classroom import ClassroomAnswerRequest
from app.services.classroom import load_credentials, save_credentials
from app.services.classroom_rooms import ClassroomRoom, RoomCredentials
from app.services.yuketang.classroom import normalize_presentation, sanitize_problem
from app.services.yuketang.client import RainClassAuth
from app.services.yuketang.lesson import Lesson
from tests.conftest import setup_admin

BASE = "https://changjiang.yuketang.cn"


def make_lesson(handler) -> Lesson:
    auth = RainClassAuth(
        base_url=BASE,
        transport=httpx.MockTransport(handler),
        uid="1001",
    )
    return Lesson(auth)


def test_checkin_captures_bearer_and_lesson_token() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["json"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"code": 0, "data": {"lessonToken": "lesson-token"}},
            headers={"set-auth": "bearer-token"},
        )

    lesson = make_lesson(handler)
    payload = lesson.checkin_lesson("lesson-1")
    assert payload["lessonToken"] == "lesson-token"
    assert lesson.last_bearer_token == "bearer-token"
    assert lesson.last_lesson_token == "lesson-token"
    assert seen["json"] == {"lessonId": "lesson-1", "source": 21}
    lesson.auth.close()


def test_presentation_uses_bearer_and_parses_slides() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        seen["presentation_id"] = request.url.params.get("presentation_id")
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "title": "测试课件",
                    "slides": [
                        {
                            "index": 1,
                            "coverAlt": "https://qn-scd1.yuketang.cn/slide-1.png",
                            "problem": {
                                "problemId": "p1",
                                "problemType": 2,
                                "body": "题干",
                                "options": [{"key": "A", "value": "甲"}],
                                "answers": [["A"]],
                                "blanks": [{"num": 1, "answers": ["秘密"]}],
                            },
                        }
                    ],
                },
            },
        )

    lesson = make_lesson(handler)
    data = lesson.fetch_presentation("presentation-1", "bearer-token")
    assert seen["auth"] == "Bearer bearer-token"
    assert seen["presentation_id"] == "presentation-1"
    normalized = normalize_presentation(data)
    assert normalized["slides"][0]["image"].endswith("slide-1.png")
    problem = normalized["slides"][0]["problem"]
    assert problem is not None
    assert "answers" not in problem
    assert problem["options"] == [{"key": "A", "value": "甲"}]
    lesson.auth.close()


def test_sanitize_problem_drops_correct_answers() -> None:
    problem = sanitize_problem(
        {
            "problemId": "p1",
            "problemType": 4,
            "body": "填空题",
            "score": 10,
            "answers": ["A"],
            "blanks": [{"num": 1, "answers": ["secret"], "score": 5}],
        }
    )
    assert problem is not None
    assert "answers" not in problem
    assert "answers" not in problem["blanks"][0]


def test_answer_payloads_normal_and_late(monkeypatch) -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"path": request.url.path, "body": json.loads(request.content)})
        return httpx.Response(200, json={"code": 0, "data": {}})

    lesson = make_lesson(handler)
    monkeypatch.setattr("app.services.yuketang.lesson.time.time", lambda: 1_700_000_000.123)
    lesson.submit_answer(
        "bearer-token",
        problem_id="p1",
        problem_type=2,
        result=["A", "C"],
        late=False,
        dt=None,
    )
    lesson.submit_answer(
        "bearer-token",
        problem_id="p2",
        problem_type=1,
        result=["B"],
        late=True,
        dt=1_699_999_000_000,
    )
    assert seen[0]["path"] == "/api/v3/lesson/problem/answer"
    assert seen[0]["body"]["dt"] == 1_700_000_000_123
    assert seen[0]["body"]["result"] == ["A", "C"]
    assert seen[1]["path"] == "/api/v3/lesson/problem/retry"
    assert seen[1]["body"]["problems"][0]["dt"] == 1_699_999_000_000
    assert seen[1]["body"]["problems"][0]["retry_times"] is None
    lesson.auth.close()


def test_room_unlock_deadline_extend_and_submit() -> None:
    manager = SimpleNamespace(
        settings=SimpleNamespace(
            upstream_base_url=BASE,
            upstream_ws_url="",
        )
    )
    credentials = RoomCredentials(
        account_id=1,
        user_id=1,
        lesson_id="l1",
        classroom_id="c1",
        course_name="测试",
        classroom_name="测试班",
        ykt_uid="1001",
        bearer_token="bearer",
        lesson_token="lesson",
    )
    room = ClassroomRoom(manager, credentials)
    room._slides = [
        {
            "index": 1,
            "image": "https://qn-scd1.yuketang.cn/1.png",
            "thumbnail": "https://qn-scd1.yuketang.cn/1.png",
            "problem": {
                "problemId": "q1",
                "problemType": 2,
                "body": "题干",
                "score": 10,
                "options": [{"key": "A", "value": "甲"}],
                "blanks": [],
                "dt": None,
            },
        }
    ]
    room._slide_index = 1
    room._unlock_problem("q1", limit=30, dt=1_700_000_000_000)
    active = room.snapshot()["active_problem"]
    assert active is not None
    assert active["problemId"] == "q1"
    assert active["deadline_ms"] == 1_700_000_030_000

    room._handle_extend({"problem": {"prob": "q1", "extend": 10}})
    assert room.snapshot()["active_problem"]["extended_seconds"] == 10
    assert room.snapshot()["active_problem"]["deadline_ms"] == 1_700_000_040_000

    room.mark_submitted("q1", late=True, success=True)
    assert room.snapshot()["active_problem"]["submitted"]["late"] is True
    assert room.problem_for_answer("q1")["problemId"] == "q1"
    assert room.snapshot()["unlocked_problems"][0]["problemId"] == "q1"
    assert room.problem_for_answer("missing") is None


def test_credentials_are_encrypted_roundtrip(client) -> None:
    setup_admin(client)
    cipher = get_cipher()
    with SessionLocal() as db:
        account = Account(
            user_id=1,
            ykt_uid="1001",
            name="测试",
            cookies_enc=cipher.encrypt({"sessionid": "x"}),
            status="active",
        )
        db.add(account)
        db.flush()
        record = CheckinRecord(
            user_id=1,
            account_id=account.id,
            lesson_id="l1",
            classroom_id="c1",
        )
        db.add(record)
        db.flush()
        assert save_credentials(record, cipher, "bearer", "lesson") is True
        assert "bearer" not in (record.bearer_token_enc or "")
        assert load_credentials(record, cipher) == ("bearer", "lesson")
        db.commit()


def test_normalize_answer_for_fill_and_short_answer() -> None:
    fill_active = {
        "problemType": 4,
        "options": [],
        "blanks": [{"num": 1}, {"num": 2}],
    }
    fill = _normalize_result(
        ClassroomAnswerRequest(problem_id="p1", problem_type=4, result="hello"),
        fill_active,
    )
    assert fill == ["hello", ""]

    short_active = {"problemType": 5, "options": [], "blanks": []}
    short = _normalize_result(
        ClassroomAnswerRequest(problem_id="p2", problem_type=5, result=" 答案 "),
        short_active,
    )
    assert short == " 答案 "


def test_short_answer_payload_wraps_content() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"code": 0, "data": {}})

    lesson = make_lesson(handler)
    lesson.submit_answer(
        "bearer-token",
        problem_id="p3",
        problem_type=5,
        result="我的答案",
        late=False,
        dt=None,
    )
    assert seen[0]["result"] == {
        "content": "我的答案",
        "pics": [{"pic": "", "thumb": ""}],
        "videos": [],
    }
    lesson.auth.close()
