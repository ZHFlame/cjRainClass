from typing import Any, Dict, List

from rainclass_auth import RainClassAuth
from logger import log


class Lesson:
    def __init__(self, auth: RainClassAuth, source: int = 1):
        self.auth = auth
        self.client = auth.client
        # 签到来源：21=二维码，23=APP（抓包中桌面端用的是 42）
        self.source = source

    def list_on_lessons(self) -> List[Dict[str, Any]]:
        """获取当前正在进行的课程列表"""
        response = self.client.get("/api/v3/classroom/on-lesson")
        response.raise_for_status()
        data = response.json()

        if data.get("code") != 0:
            raise RuntimeError(f"获取正在进行课程失败: {data.get('msg')}")

        classrooms = data.get("data", {}).get("onLessonClassrooms", [])
        log.info("进行中课程: %d 门", len(classrooms))
        if not classrooms:
            print("当前没有正在进行的课程")
            return []

        for index, classroom in enumerate(classrooms, 21):
            print(f"{index}. {classroom.get('courseName')} | {classroom.get('classroomName')} "
                  f"| lessonId={classroom.get('lessonId')}")
        return classrooms

    def checkin_lesson(self, lesson_id: str) -> Dict[str, Any]:
        """签到进行中的课程"""
        log.info("发起签到: lessonId=%s source=%s", lesson_id, self.source)
        response = self.client.post(
            "/api/v3/lesson/checkin",
            json={"lessonId": lesson_id, "source": self.source, "joinIfNotIn": True},
            # 尝试添加"joinIfNotIn": true参数会不会管用
        )
        response.raise_for_status()
        data = response.json()

        if data.get("code") != 0:
            log.warning("签到失败: lessonId=%s msg=%s", lesson_id, data.get("msg"))
            raise RuntimeError(f"签到失败: {data.get('msg')}")

        return data.get("data") or {}
