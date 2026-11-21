from __future__ import annotations

import logging
import time
from typing import Any

from app.services.yuketang.client import RainClassAuth
from app.services.yuketang.errors import CheckinError

log = logging.getLogger("rainclass.yuketang")


def _payload(response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _code_of(data: dict[str, Any]) -> Any:
    if "code" in data:
        return data.get("code")
    return data.get("errcode")


def _msg_of(data: dict[str, Any]) -> str:
    return str(data.get("msg") or data.get("errmsg") or "")


class Lesson:
    def __init__(self, auth: RainClassAuth, source: int = 21):
        self.auth = auth
        self.client = auth.client
        self.source = source
        # checkin 响应里随 set-auth 头返回，供课堂页使用；不写入日志。
        self.last_bearer_token = ""
        self.last_lesson_token = ""

    def list_on_lessons(self) -> list[dict[str, Any]]:
        response = self.client.get("/api/v3/classroom/on-lesson")
        data = _payload(response)
        code = _code_of(data)

        if not data:
            raise CheckinError(-1, "on-lesson 返回非 JSON", status=response.status_code)
        if response.status_code >= 400 or code not in (0, None):
            raise CheckinError(
                code if code is not None else response.status_code,
                _msg_of(data),
                status=response.status_code,
            )

        classrooms = (data.get("data") or {}).get("onLessonClassrooms") or []
        log.info("进行中课程: %d 门", len(classrooms))
        return classrooms

    def checkin_lesson(self, lesson_id: str) -> dict[str, Any]:
        lesson_id = str(lesson_id)
        log.info("发起签到: lessonId=%s source=%s", lesson_id, self.source)
        response = self.client.post(
            "/api/v3/lesson/checkin",
            json={"lessonId": lesson_id, "source": self.source},
        )
        data = _payload(response)
        if not data:
            raise CheckinError(-1, "签到接口返回非 JSON", status=response.status_code)

        code = _code_of(data)
        if response.status_code >= 400 or code != 0:
            error = CheckinError(
                code if code is not None else response.status_code,
                _msg_of(data),
                status=response.status_code,
            )
            log.warning("签到失败: lessonId=%s %s", lesson_id, error)
            raise error

        payload = data.get("data") or {}
        self.last_bearer_token = (
            response.headers.get("set-auth")
            or response.headers.get("Set-Auth")
            or ""
        )
        self.last_lesson_token = str(payload.get("lessonToken") or "")
        if not payload:
            log.warning("签到接口返回 code=0 但 data 为空: lessonId=%s", lesson_id)
        return payload

    @staticmethod
    def _bearer_headers(bearer_token: str) -> dict[str, str]:
        if not bearer_token:
            raise CheckinError(-1, "缺少课堂凭证")
        return {"Authorization": f"Bearer {bearer_token}"}

    def fetch_presentation(
        self, presentation_id: str, bearer_token: str
    ) -> dict[str, Any]:
        response = self.client.get(
            "/api/v3/lesson/presentation/fetch",
            params={"presentation_id": str(presentation_id)},
            headers=self._bearer_headers(bearer_token),
        )
        data = _payload(response)
        if not data:
            raise CheckinError(-1, "PPT 接口返回非 JSON", status=response.status_code)
        code = _code_of(data)
        if response.status_code >= 400 or code not in (0, None):
            raise CheckinError(
                code if code is not None else response.status_code,
                _msg_of(data),
                status=response.status_code,
            )
        return data.get("data") or {}

    def submit_answer(
        self,
        bearer_token: str,
        *,
        problem_id: str,
        problem_type: int,
        result: Any,
        late: bool,
        dt: int | None,
    ) -> dict[str, Any]:
        now_ms = int(time.time() * 1000)
        answer: Any = result
        if int(problem_type) == 5 and isinstance(result, str):
            # 参考客户端的简答题结构；图片附件暂不启用。
            answer = {
                "content": result,
                "pics": [{"pic": "", "thumb": ""}],
                "videos": [],
            }
        problem = {
            "problemId": str(problem_id),
            "dt": int(dt or now_ms) if late else now_ms,
            "problemType": int(problem_type),
            "result": answer,
        }
        if late:
            problem["retry_times"] = None
            response = self.client.post(
                "/api/v3/lesson/problem/retry",
                json={"problems": [problem]},
                headers=self._bearer_headers(bearer_token),
            )
        else:
            response = self.client.post(
                "/api/v3/lesson/problem/answer",
                json=problem,
                headers=self._bearer_headers(bearer_token),
            )

        data = _payload(response)
        if not data:
            raise CheckinError(-1, "答题接口返回非 JSON", status=response.status_code)
        code = _code_of(data)
        if response.status_code >= 400 or code != 0:
            raise CheckinError(
                code if code is not None else response.status_code,
                _msg_of(data),
                status=response.status_code,
            )
        return data

    def attend_state(self, classroom_id: Any, lesson_id: Any) -> dict[str, Any]:
        """回读学习记录里的 attend_status；签到接口 code=0 不等于考勤计入。"""
        result: dict[str, Any] = {
            "found": False,
            "attend": None,
            "finished": None,
            "title": "",
            "classroomId": str(classroom_id or ""),
            "lessonId": str(lesson_id or ""),
        }
        if not classroom_id or not lesson_id:
            log.warning("缺少 classroomId/lessonId，无法回读考勤")
            return result

        response = self.client.get(
            f"/v2/api/web/logs/learn/{classroom_id}",
            params={"actype": -1, "page": 0, "offset": 20, "sort": -1},
        )
        data = _payload(response)
        if not data:
            raise CheckinError(-1, "考勤回读返回非 JSON", status=response.status_code)

        code = _code_of(data)
        if response.status_code >= 400 or code not in (0, None):
            error = CheckinError(
                code if code is not None else response.status_code,
                _msg_of(data),
                status=response.status_code,
            )
            log.warning("考勤回读失败: classroomId=%s %s", classroom_id, error)
            raise error

        for activity in (data.get("data") or {}).get("activities") or []:
            if str(activity.get("courseware_id")) == str(lesson_id):
                attend = activity.get("attend_status")
                result.update(
                    {
                        "found": True,
                        "attend": bool(attend) if attend is not None else None,
                        "finished": activity.get("is_finished"),
                        "title": activity.get("title") or "",
                    }
                )
                break

        log.info(
            "考勤回读: classroomId=%s lessonId=%s found=%s attend=%s",
            classroom_id,
            lesson_id,
            result["found"],
            result["attend"],
        )
        return result

    def wait_attend_state(
        self,
        classroom_id: Any,
        lesson_id: Any,
        attempts: int = 4,
        interval: float = 1.5,
    ) -> dict[str, Any]:
        last: dict[str, Any] = {}
        for index in range(max(1, attempts)):
            last = self.attend_state(classroom_id, lesson_id)
            if last.get("attend") is True:
                return last
            if index + 1 < attempts:
                time.sleep(interval)
        return last
