import httpx
from pathlib import Path
import truststore
import ssl
from rainclass_auth import RainClassAuth
from typing import Optional, Dict, Any



class Lesson:
    def __init__(self):
        self.auth = RainClassAuth()
        self.SOURCE = 21

    def list_on_lessons(self)-> Dict[str, Any]:
        """获取当前正在进行的课程列表"""
        try:
            response = self.auth.client.get("/api/v3/classroom/on-lesson")
            response.raise_for_status()
            data = response.json()

            if data.get("code") != 0:
                raise RuntimeError(f"获取正在进行的课程列表失败: {data.get('msg')}")

            classrooms = data.get("data", {}).get("onLessonClassrooms", [])
            if not classrooms:
                print("当前没有正在进行的课程")
                return {}
            else:
                return classrooms
            # return data["data"]["lessons"]
        finally:
            self.auth.close()

    def checkin_lesson(self, lessonid: str) -> Dict[str, Any]:
        """签到课程"""
        try:
            response = self.auth.client.post("api/v3/lesson/checkin", json={"lessonId": lessonid, "source": self.SOURCE})
            response.raise_for_status()
            data = response.json()

            if data.get("code") != 0:
                raise RuntimeError(f"签到课程失败: {data.get('msg')}")

            return data["data"]
        finally:
            self.auth.close()
