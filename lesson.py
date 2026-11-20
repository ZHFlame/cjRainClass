import time
from typing import Any, Dict, List

from errors import CheckinError
from logger import log
from rainclass_auth import RainClassAuth


def _payload(response) -> Dict[str, Any]:
    """尽量解析 JSON；失败返回空字典，由调用方给出可读错误。"""
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _code_of(data: Dict[str, Any]) -> Any:
    """兼容 v3 的 code 与 v2 web 信封的 errcode。"""
    if "code" in data:
        return data.get("code")
    return data.get("errcode")


def _msg_of(data: Dict[str, Any]) -> str:
    return str(data.get("msg") or data.get("errmsg") or "")


class Lesson:
    def __init__(self, auth: RainClassAuth, source: int = 46):
        '''
        默认 source=46（通用入口）。注意：该值来自 yuketang-auto-checkin 的一次
        实测（2026-11-16），并不是稳定协议；动态码课堂若返回 50070，说明普通入口
        被服务端拒绝，需要 app/scan 兑换真码后以 source=21 提交。
        '''
        self.auth = auth
        self.client = auth.client
        # 签到来源：21=二维码，23=APP（抓包中桌面端用的是 42，46=通用入口）
        self.source = source

    def list_on_lessons(self) -> List[Dict[str, Any]]:
        """获取当前正在进行的课程列表"""
        response = self.client.get("/api/v3/classroom/on-lesson")
        data = _payload(response)
        code = _code_of(data)

        if not data:
            raise CheckinError(-1, "on-lesson 返回非 JSON", status=response.status_code)
        if response.status_code >= 400 or code not in (0, None):
            raise CheckinError(code if code is not None else response.status_code,
                               _msg_of(data), status=response.status_code)

        classrooms = data.get("data", {}).get("onLessonClassrooms", [])
        log.info("进行中课程: %d 门", len(classrooms))
        if not classrooms:
            print("当前没有正在进行的课程")
            return []

        for index, classroom in enumerate(classrooms, 1):
            print(f"{index}. {classroom.get('courseName')} | {classroom.get('classroomName')} "
                  f"| lessonId={classroom.get('lessonId')}")
        return classrooms

    def checkin_lesson(self, lesson_id: str) -> Dict[str, Any]:
        """向进行中的课节提交签到请求。

        注意：code 0 只代表服务端接受了请求，是否计入考勤必须再调用
        attend_state() 回读 attend_status。
        """
        lesson_id = str(lesson_id)
        log.info("发起签到: lessonId=%s source=%s", lesson_id, self.source)
        response = self.client.post(
            "/api/v3/lesson/checkin",
            json={"lessonId": lesson_id, "source": self.source},
            # 不携带 joinIfNotIn：它既不是签到必需字段，也会留下「意图跳过校验」的痕迹
        )
        data = _payload(response)
        if not data:
            raise CheckinError(-1, "签到接口返回非 JSON", status=response.status_code)

        code = _code_of(data)
        if response.status_code >= 400 or code != 0:
            error = CheckinError(code if code is not None else response.status_code,
                                 _msg_of(data), status=response.status_code)
            log.warning("签到失败: lessonId=%s %s", lesson_id, error)
            raise error

        if not data.get("data"):
            log.warning("签到接口返回 code=0 但 data 为空: lessonId=%s", lesson_id)
        return data.get("data") or {}

    def attend_state(self, classroom_id: Any, lesson_id: Any) -> Dict[str, Any]:
        """回读某课节的学习记录，返回 attend_status。

        这是判断「到底算没算上」的依据：签到接口 code 0 不等于考勤计入。
        `/v2/api/web/logs/learn/{classroom_id}` 使用 v2 信封 {errcode,errmsg,data}。
        """
        result: Dict[str, Any] = {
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
            error = CheckinError(code if code is not None else response.status_code,
                                 _msg_of(data), status=response.status_code)
            log.warning("考勤回读失败: classroomId=%s %s", classroom_id, error)
            raise error

        for activity in (data.get("data") or {}).get("activities") or []:
            if str(activity.get("courseware_id")) == str(lesson_id):
                attend = activity.get("attend_status")
                result.update({
                    "found": True,
                    "attend": bool(attend) if attend is not None else None,
                    "finished": activity.get("is_finished"),
                    "title": activity.get("title") or "",
                })
                break

        log.info("考勤回读: classroomId=%s lessonId=%s found=%s attend=%s",
                 classroom_id, lesson_id, result["found"], result["attend"])
        return result

    def wait_attend_state(self, classroom_id: Any, lesson_id: Any,
                          attempts: int = 4, interval: float = 1.5) -> Dict[str, Any]:
        """短轮询考勤回读：服务端写入可能滞后，未计入时重试若干次。

        只读接口，不做写请求重试；全部轮询完仍为 false 就如实返回。
        """
        last: Dict[str, Any] = {}
        for index in range(max(1, attempts)):
            last = self.attend_state(classroom_id, lesson_id)
            if last.get("attend") is True:
                return last
            if index + 1 < attempts:
                time.sleep(interval)
        return last
