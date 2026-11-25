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
            school_number="admin",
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


def test_sanitize_problem_keeps_question_images_without_answers() -> None:
    problem = sanitize_problem(
        {
            "prob": "p-img",
            "problemType": 5,
            "body": '<p>看图作答</p><img src="//qn-sc0.yuketang.cn/a.png">',
            "pic": "https://qn-sc0.yuketang.cn/b.png",
            "pics": [{"pic": "https://qn-sc0.yuketang.cn/c.png"}],
            "options": [
                {
                    "key": "A",
                    "value": "选项图",
                    "image": "https://qn-sc0.yuketang.cn/option.png",
                }
            ],
            "answers": ["secret"],
        }
    )
    assert problem is not None
    assert "answers" not in problem
    assert problem["problemId"] == "p-img"
    assert "https://qn-sc0.yuketang.cn/a.png" in problem["images"]
    assert "https://qn-sc0.yuketang.cn/b.png" in problem["images"]
    assert "https://qn-sc0.yuketang.cn/c.png" in problem["images"]
    assert problem["options"][0]["image"].endswith("option.png")


def test_room_preview_marks_published_and_unpublished() -> None:
    manager = SimpleNamespace(
        settings=SimpleNamespace(upstream_base_url=BASE, upstream_ws_url="")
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
        source=46,
    )
    room = ClassroomRoom(manager, credentials)
    room._slides = [
        {
            "index": 1,
            "image": "https://qn-scd1.yuketang.cn/1.png",
            "thumbnail": "https://qn-scd1.yuketang.cn/1.png",
            "problem": {"problemId": "q1", "problemType": 1, "body": "已发布", "options": []},
        },
        {
            "index": 2,
            "image": "https://qn-scd1.yuketang.cn/2.png",
            "thumbnail": "https://qn-scd1.yuketang.cn/2.png",
            "problem": {"problemId": "q2", "problemType": 1, "body": "未发布", "options": []},
        },
    ]
    room._slide_index = 1
    room._unlock_problem("q1", limit=30, dt=1_700_000_000_000)
    snapshot = room.snapshot()
    assert snapshot["source"] == 46
    assert snapshot["width"] == 1280
    preview = {item["problemId"]: item for item in snapshot["preview_problems"]}
    assert preview["q1"]["published"] is True
    assert preview["q2"]["published"] is False
    assert preview["q2"]["body"] == "未发布"
    assert snapshot["slides"][0]["image_url"].endswith("/image?v=0")


def test_unlock_problem_can_use_payload_outside_presentation() -> None:
    manager = SimpleNamespace(
        settings=SimpleNamespace(upstream_base_url=BASE, upstream_ws_url="")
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
    room._initialized = True
    room._handle_unlock(
        {
            "problem": {
                "prob": "standalone",
                "problemType": 5,
                "body": "独立推送的题",
                "limit": 60,
                "dt": 1_700_000_000_000,
            }
        }
    )
    active = room.problem_for_answer("standalone")
    assert active is not None
    assert active["body"] == "独立推送的题"
    assert active["deadline_ms"] == 1_700_000_060_000


def test_submitted_map_only_keeps_success_and_answer(client) -> None:
    from app.api.classrooms import _last_attempt_map, _submitted_map
    from app.db.models import ClassroomAnswer

    setup_admin(client)
    cipher = get_cipher()
    with SessionLocal() as db:
        account = Account(
            user_id=1,
            ykt_uid="1001",
            name="测试",
            school_number="admin",
            cookies_enc=cipher.encrypt({"sessionid": "x"}),
            status="active",
        )
        db.add(account)
        db.flush()
        db.add(
            ClassroomAnswer(
                user_id=1,
                account_id=account.id,
                lesson_id="l1",
                problem_id="q1",
                problem_type=5,
                answer_json=json.dumps("成功答案", ensure_ascii=False),
                late=False,
                attempt=1,
                success=True,
                response_code=0,
                response_message="ok",
            )
        )
        db.add(
            ClassroomAnswer(
                user_id=1,
                account_id=account.id,
                lesson_id="l1",
                problem_id="q1",
                problem_type=5,
                answer_json=json.dumps("失败答案", ensure_ascii=False),
                late=False,
                attempt=2,
                success=False,
                response_code=500,
                response_message="failed",
            )
        )
        db.commit()
        account_id = account.id

    submitted = _submitted_map(1, account_id, "l1")
    assert submitted["q1"]["answer"] == "成功答案"
    assert submitted["q1"]["attempt"] == 1
    last = _last_attempt_map(1, account_id, "l1")
    assert last["q1"]["success"] is False
    assert last["q1"]["answer"] == "失败答案"


def test_snapshot_includes_checkin_state(client) -> None:
    from app.api.classrooms import _snapshot_with_answers
    from app.db.models import CheckinRecord

    setup_admin(client)
    cipher = get_cipher()
    with SessionLocal() as db:
        account = Account(
            user_id=1,
            ykt_uid="1001",
            name="测试",
            school_number="admin",
            cookies_enc=cipher.encrypt({"sessionid": "x"}),
            status="active",
        )
        db.add(account)
        db.flush()
        db.add(
            CheckinRecord(
                user_id=1,
                account_id=account.id,
                lesson_id="l1",
                classroom_id="c1",
                request_ok=True,
                attend_status=True,
                source=46,
            )
        )
        db.commit()
        account_id = account.id

    snapshot = _snapshot_with_answers(
        {
            "active_problem": None,
            "unlocked_problems": [],
            "preview_problems": [],
        },
        1,
        account_id,
        "l1",
    )
    assert snapshot["checkin"]["request_ok"] is True
    assert snapshot["checkin"]["attend_status"] is True
    assert snapshot["checkin"]["source"] == 46


def test_room_for_user_reuses_live_room() -> None:
    import asyncio
    from types import SimpleNamespace

    from app.api.classrooms import _room_for_user

    room = SimpleNamespace(
        credentials=SimpleNamespace(user_id=7),
        touch=lambda: None,
    )

    class Manager:
        async def get(self, account_id: int, lesson_id: str):
            assert (account_id, lesson_id) == (3, "l1")
            return room

    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(classroom_manager=Manager()))
    )
    user = SimpleNamespace(id=7)
    assert asyncio.run(_room_for_user(request, user, 3, "l1")) is room


def test_active_problem_carries_source_slide_index() -> None:
    manager = SimpleNamespace(
        settings=SimpleNamespace(upstream_base_url=BASE, upstream_ws_url="")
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
            "index": 9,
            "image": "https://qn-scd1.yuketang.cn/9.png",
            "thumbnail": "https://qn-scd1.yuketang.cn/9.png",
            "problem": {
                "problemId": "q9",
                "problemType": 1,
                "body": "题干",
                "score": 5,
                "options": [{"key": "A", "value": "甲"}],
                "blanks": [],
                "dt": None,
            },
        }
    ]
    room._slide_index = 9
    room._unlock_problem("q9", limit=30, dt=1_700_000_000_000)
    active = room.snapshot()["active_problem"]
    assert active is not None
    assert active["slide_index"] == 9


def test_option_positions_follow_slide_layout() -> None:
    """两列 PPT 的选项顺序是列优先，前端需要按 shape 坐标还原视觉顺序。"""
    normalized = normalize_presentation(
        {
            "title": "两列选项",
            "slides": [
                {
                    "index": 1,
                    "coverAlt": "https://qn-scd1.yuketang.cn/1.png",
                    "shapes": [
                        {
                            "Text": "一直增大",
                            "Left": 180.0,
                            "Top": 338.0,
                            "Width": 200.0,
                            "Height": 40.0,
                        },
                        {
                            "Text": "一直减小",
                            "Left": 567.0,
                            "Top": 345.0,
                            "Width": 200.0,
                            "Height": 40.0,
                        },
                        {
                            "Text": "先增大后减小",
                            "Left": 180.0,
                            "Top": 405.0,
                            "Width": 300.0,
                            "Height": 40.0,
                        },
                        {
                            "Text": "先减小后增大",
                            "Left": 567.0,
                            "Top": 409.0,
                            "Width": 300.0,
                            "Height": 40.0,
                        },
                    ],
                    "problem": {
                        "problemId": "layout",
                        "problemType": 1,
                        "body": "",
                        "options": [
                            {"key": "A", "value": "一直增大"},
                            {"key": "B", "value": "先增大后减小"},
                            {"key": "C", "value": "一直减小"},
                            {"key": "D", "value": "先减小后增大"},
                        ],
                    },
                }
            ],
        }
    )
    problem = normalized["slides"][0]["problem"]
    assert problem is not None
    positions = {item["key"]: (item["left"], item["top"]) for item in problem["options"]}
    # A/C 在第一行，B/D 在第二行；按 top/left 排序后是 A、C、B、D。
    assert positions["A"] == (180.0, 338.0)
    assert positions["C"] == (567.0, 345.0)
    assert positions["B"] == (180.0, 405.0)
    assert positions["D"] == (567.0, 409.0)


def test_room_keeps_multiple_presentations() -> None:
    manager = SimpleNamespace(
        settings=SimpleNamespace(upstream_base_url=BASE, upstream_ws_url="")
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
    room._presentation_order = ["p1", "p2"]
    room._presentations = {
        "p1": {
            "title": "第一个课件",
            "width": 1280,
            "height": 720,
            "slides": [
                {
                    "index": 1,
                    "image": "https://qn-scd1.yuketang.cn/p1-1.png",
                    "thumbnail": "https://qn-scd1.yuketang.cn/p1-1.png",
                }
            ],
        },
        "p2": {
            "title": "第二个课件",
            "width": 1280,
            "height": 720,
            "slides": [
                {
                    "index": 1,
                    "image": "https://qn-scd1.yuketang.cn/p2-1.png",
                    "thumbnail": "https://qn-scd1.yuketang.cn/p2-1.png",
                }
            ],
        },
    }
    room._presentation_revisions = {"p1": 1, "p2": 2}
    room._presentation_id = "p2"
    room._slides = room._presentations["p2"]["slides"]

    snapshot = room.snapshot()
    assert [item["id"] for item in snapshot["presentations"]] == ["p1", "p2"]
    assert snapshot["presentations"][0]["title"] == "第一个课件"
    assert "p=p1" in snapshot["presentations"][0]["slides"][0]["image_url"]
    assert "p=p2" in snapshot["slides"][0]["image_url"]
    assert snapshot["presentation_count"] == 2
    assert room.slide_image_url(1, presentation_id="p1").endswith("/p1-1.png")


def test_unlock_merges_option_positions_from_slide() -> None:
    manager = SimpleNamespace(
        settings=SimpleNamespace(upstream_base_url=BASE, upstream_ws_url="")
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
    room._slides = [
        {
            "index": 1,
            "image": "https://qn-scd1.yuketang.cn/1.png",
            "thumbnail": "https://qn-scd1.yuketang.cn/1.png",
            "problem": {
                "problemId": "q1",
                "problemType": 1,
                "body": "",
                "options": [
                    {"key": "A", "value": "一直增大", "left": 180.0, "top": 338.0},
                    {"key": "B", "value": "先增大后减小", "left": 180.0, "top": 405.0},
                    {"key": "C", "value": "一直减小", "left": 567.0, "top": 345.0},
                    {"key": "D", "value": "先减小后增大", "left": 567.0, "top": 409.0},
                ],
            },
        }
    ]
    room._slide_index = 1
    room._handle_unlock(
        {
            "problem": {
                "prob": "q1",
                "problemType": 1,
                "body": "",
                "limit": 60,
                "dt": 1_700_000_000_000,
                "options": [
                    {"key": "A", "value": "一直增大"},
                    {"key": "B", "value": "先增大后减小"},
                    {"key": "C", "value": "一直减小"},
                    {"key": "D", "value": "先减小后增大"},
                ],
            }
        }
    )
    active = room.problem_for_answer("q1")
    assert active is not None
    positions = {item["key"]: item["left"] for item in active["options"]}
    assert positions == {"A": 180.0, "B": 180.0, "C": 567.0, "D": 567.0}
    assert active["presentation_id"] is None or isinstance(active["presentation_id"], str)
