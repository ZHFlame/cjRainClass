"""离线测试：用 httpx.MockTransport 验证本次五项改动，不访问真实雨课堂。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import account_store  # noqa: E402
from errors import CheckinError, is_session_expired  # noqa: E402
from lesson import Lesson  # noqa: E402
from rainclass_auth import RainClassAuth  # noqa: E402

BASE = "https://changjiang.yuketang.cn"


def make_auth(handler, uid=None):
    return RainClassAuth(
        base_url=BASE,
        transport=httpx.MockTransport(handler),
        uid=uid,
    )


class HeaderTests(unittest.TestCase):
    def _capture(self, path="/api/v3/user/basic-info", cookies=None, uid=59053419):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["headers"] = request.headers
            return httpx.Response(200, json={"code": 0, "data": {"id": 1}})

        auth = make_auth(handler, uid=uid)
        auth.apply_cookies(cookies or {"sessionid": "s1", "csrftoken": "csrf"})
        auth.client.get(path)
        return auth, seen["headers"]

    def test_fixed_coursehelper_headers(self):
        auth, headers = self._capture()

        # CourseHelper 的固定 App 头
        self.assertEqual(headers.get("x-client"), "app")
        self.assertEqual(headers.get("user-agent"), "Android")
        self.assertEqual(headers.get("brand"), "google Pixel 9 Pro")
        self.assertEqual(headers.get("xtua"), "client=app&tag=1.3.3&platform=Android")
        self.assertEqual(headers.get("isphysicaldevice"), "true")
        self.assertEqual(headers.get("xtbz"), "ykt")

        # 不再混入 web / 桌面 / H5 头
        self.assertNotIn("referer", headers)
        self.assertNotIn("desktop-v", headers)
        self.assertNotIn("origin", headers)
        self.assertNotIn("x-requested-with", headers)
        self.assertNotIn("xt-agent", headers)

        # CookieInterceptor 的三样注入头
        self.assertEqual(headers.get("x-csrftoken"), "csrf")
        self.assertEqual(headers.get("x-uid"), "59053419")
        self.assertEqual(headers.get("sessionid"), "s1")
        self.assertEqual(auth.uid, "59053419")

    def test_no_uid_means_no_x_uid_header(self):
        _, headers = self._capture(uid=None)
        self.assertNotIn("x-uid", headers)
        self.assertEqual(headers.get("x-client"), "app")

    def test_csrf_token_is_fetched_from_server(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/v/course_meta/user_info":
                return httpx.Response(
                    200, json={"code": 0},
                    headers={"set-cookie": "csrftoken=real-token; Path=/"},
                )
            seen["headers"] = request.headers
            return httpx.Response(200, json={"code": 0, "data": {"id": 9, "name": "T"}})

        auth = make_auth(handler)
        auth.apply_cookies({"sessionid": "s1"})
        self.assertTrue(auth.validate_session())
        # 真实 csrftoken 必须来自服务端下发，而不是随机伪造
        self.assertEqual(seen["headers"].get("x-csrftoken"), "real-token")

        # validate 从 basic-info 拿到 id 后，下一次请求带上 x-uid
        auth.client.get("/api/v3/user/basic-info")
        self.assertEqual(seen["headers"].get("x-uid"), "9")

    def test_foreign_domain_gets_no_session_headers(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["headers"] = request.headers
            return httpx.Response(200, content=b"img", headers={"content-type": "image/png"})

        auth = make_auth(handler, uid=1)
        auth.apply_cookies({"sessionid": "secret", "csrftoken": "secret-csrf"})
        auth.client.get("https://mp.weixin.qq.com/cgi-bin/showqrcode?ticket=x")

        headers = seen["headers"]
        for name in ("cookie", "xtbz", "x-csrftoken", "authorization",
                     "x-client", "brand", "xtua", "isphysicaldevice",
                     "x-uid", "sessionid"):
            self.assertNotIn(name, headers, msg=f"敏感头 {name} 不应发往第三方域名")

    def test_apply_cookies_binds_domain(self):
        auth = make_auth(lambda request: httpx.Response(200, json={"code": 0}))
        auth.apply_cookies({"sessionid": "s1"})
        # 绑定到 changjiang 域后，第三方域不会带上这枚 cookie
        foreign = auth.client.build_request("GET", "https://mp.weixin.qq.com/x")
        self.assertNotIn("sessionid=s1", foreign.headers.get("cookie", ""))
        same = auth.client.build_request("GET", "/x")
        self.assertIn("sessionid=s1", same.headers.get("cookie", ""))


class CookieRotationTests(unittest.TestCase):
    def test_rotated_cookie_is_exported_and_persisted(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/v/course_meta/user_info":
                return httpx.Response(
                    200, json={"code": 0},
                    headers={"set-cookie": "csrftoken=t1; Path=/"},
                )
            return httpx.Response(
                200, json={"code": 0, "data": {"id": 1}},
                headers={"set-cookie": "sessionid=rotated; Path=/"},
            )

        auth = make_auth(handler)
        auth.apply_cookies({"sessionid": "old"})
        self.assertTrue(auth.validate_session())
        self.assertEqual(auth.export_cookies().get("sessionid"), "rotated")

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "1.json"
            path.write_text(json.dumps({
                "user_info": {"id": 1},
                "cookies": {"sessionid": "old"},
                "saved_at": 1,
            }))
            account = {"path": path, "user_info": {"id": 1},
                       "cookies": {"sessionid": "old"}, "saved_at": 1}

            written = account_store.update_cookies(account, auth.export_cookies())
            self.assertEqual(written, path)

            data = json.loads(path.read_text())
            self.assertEqual(data["cookies"]["sessionid"], "rotated")
            self.assertIn("rotated_at", data)
            self.assertEqual(data["saved_at"], 1)
            self.assertEqual(oct(path.stat().st_mode)[-3:], "600")

            # 无变化时不应重复写盘
            self.assertIsNone(account_store.update_cookies(account, auth.export_cookies()))


class AttendanceTests(unittest.TestCase):
    def test_attend_state_reads_v2_envelope(self):
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertIn("/v2/api/web/logs/learn/26000001", str(request.url))
            self.assertIn("actype=-1", str(request.url))
            return httpx.Response(200, json={
                "errcode": 0,
                "data": {"activities": [
                    {"courseware_id": "999", "attend_status": False, "title": "别的课"},
                    {"courseware_id": "111", "attend_status": True,
                     "is_finished": True, "title": "本次课"},
                ]},
            })

        lesson = Lesson(make_auth(handler))
        state = lesson.attend_state("26000001", "111")
        self.assertTrue(state["found"])
        self.assertIs(state["attend"], True)
        self.assertEqual(state["title"], "本次课")

    def test_wait_attend_state_polls_until_true(self):
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(200, json={
                "errcode": 0,
                "data": {"activities": [
                    {"courseware_id": "111", "attend_status": calls["n"] >= 2},
                ]},
            })

        lesson = Lesson(make_auth(handler))
        state = lesson.wait_attend_state("26000001", "111", attempts=3, interval=0)
        self.assertIs(state["attend"], True)
        self.assertGreaterEqual(calls["n"], 2)

    def test_missing_classroom_id_does_not_crash(self):
        lesson = Lesson(make_auth(lambda request: httpx.Response(500)))
        state = lesson.attend_state("", "111")
        self.assertFalse(state["found"])
        self.assertIsNone(state["attend"])


class ErrorMappingTests(unittest.TestCase):
    def test_50070_maps_to_dynamic_qr_hint(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={
                "code": 50070, "msg": "DYNAMIC_QR_CHECK_IN_REFUSED",
            })

        lesson = Lesson(make_auth(handler))
        with self.assertRaises(CheckinError) as ctx:
            lesson.checkin_lesson("111")
        error = ctx.exception
        self.assertEqual(error.code, 50070)
        self.assertIn("动态二维码", str(error))
        self.assertIn("source=21", str(error))

    def test_http_401_and_50000_are_session_errors(self):
        self.assertTrue(is_session_expired(None, 401))
        self.assertTrue(is_session_expired(50000))
        self.assertTrue(is_session_expired(401000))
        self.assertFalse(is_session_expired(50070))

    def test_non_json_checkin_response_is_reported(self):
        lesson = Lesson(make_auth(
            lambda request: httpx.Response(200, text="<html>eportal</html>")))
        with self.assertRaises(CheckinError) as ctx:
            lesson.checkin_lesson("111")
        self.assertEqual(ctx.exception.code, -1)


class IntegrationTests(unittest.TestCase):
    def test_use_accounts_persists_rotation_and_jitters(self):
        import main as app
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "1.json"
            path.write_text(json.dumps({
                "user_info": {"id": 1, "name": "T"},
                "cookies": {"sessionid": "old"},
                "saved_at": 1,
            }))
            account = {"path": path, "user_info": {"id": 1, "name": "T"},
                       "cookies": {"sessionid": "old"}, "saved_at": 1}
            classroom = {"courseName": "C", "classroomId": "26000001", "lessonId": "111"}

            class FakeAuth:
                def __init__(self):
                    self.cookies = {"sessionid": "old"}

                def apply_cookies(self, cookies):
                    self.cookies = dict(cookies)

                def set_uid(self, uid):
                    self.uid = uid

                def validate_session(self):
                    return {"name": "T"}

                def export_cookies(self):
                    self.cookies["sessionid"] = "rotated"
                    return dict(self.cookies)

                def close(self):
                    pass

            class FakeLesson:
                def __init__(self, auth):
                    pass

                def list_on_lessons(self):
                    return [classroom]

                def checkin_lesson(self, lesson_id):
                    return {"role": 5}

                def wait_attend_state(self, classroom_id, lesson_id):
                    return {"attend": True, "found": True, "classroomId": classroom_id}

            reasons = []
            with mock.patch.object(app.account_store, "list_accounts", return_value=[account]), \
                    mock.patch.object(app, "choose_accounts", return_value=[account]), \
                    mock.patch.object(app, "choose_lessons", return_value=[classroom]), \
                    mock.patch.object(app, "jitter",
                                      side_effect=lambda gap, reason: reasons.append(reason)), \
                    mock.patch.object(app, "RainClassAuth", FakeAuth), \
                    mock.patch.object(app, "Lesson", FakeLesson):
                app.use_accounts()

            data = json.loads(path.read_text())
            self.assertEqual(data["cookies"]["sessionid"], "rotated")
            self.assertEqual(reasons, ["校验会话前", "查询进行中课堂前", "提交签到前"])


if __name__ == "__main__":
    unittest.main()
