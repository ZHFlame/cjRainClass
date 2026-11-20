import httpx
import ssl
import shutil
import subprocess
import sys
import time
import truststore
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from logger import log

# 固定使用 CourseHelper 的 App 静态头（lib/api/api_service.dart:33-45）。
# 不再分 web/app/desktop 多套 profile，也不按端点自动切换。
FIXED_HEADERS = {
    "User-Agent": "Android",
    "brand": "google Pixel 9 Pro",
    "buildnumber": "1610",
    "xtua": "client=app&tag=1.3.3&platform=Android",
    "systemversion": "16",
    "incremental": "14624737",
    "Accept": "application/json",
    "isphysicaldevice": "true",
    "xtbz": "ykt",
    "x-client": "app",
}

# 只属于雨课堂会话的头：发往第三方域名时必须剥离
SESSION_HEADER_NAMES = ("X-CSRFToken", "X-UID", "sessionid", "xtbz",
                        "x-client", "brand", "uuid", "buildnumber", "xtua",
                        "systemversion", "incremental", "isphysicaldevice",
                        "Authorization", "Cookie")


class RainClassAuth:
    def __init__(self, base_url: str = "https://changjiang.yuketang.cn",
                 transport: Optional[httpx.BaseTransport] = None,
                 uid: Any = None):
        self.base_url = base_url.rstrip("/")
        self._host = (urlparse(self.base_url).hostname or "").lower()
        self.uid = str(uid) if uid not in (None, "", 0, "0") else ""

        self.client = httpx.Client(
            base_url=self.base_url,
            timeout=45.0,
            follow_redirects=True,
            # 使用系统信任链，兼容系统代理（如 Clash）的证书
            verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
            transport=transport,
            event_hooks={
                "request": [self._inject_session_headers, self._log_request],
                "response": [self._log_response],
            },
            headers=dict(FIXED_HEADERS),
        )

    # ---------- 请求头 ----------

    def set_uid(self, uid: Any) -> None:
        """记录账号用户 ID，供 x-uid 头使用。"""
        if uid not in (None, "", 0, "0"):
            self.uid = str(uid)

    def _is_primary_url(self, url: httpx.URL) -> bool:
        host = (url.host or "").lower()
        if host == self._host:
            return True

        def is_yuketang(name: str) -> bool:
            return name == "yuketang.cn" or name.endswith(".yuketang.cn")

        return is_yuketang(self._host) and is_yuketang(host)

    def _cookie_value(self, name: str) -> str:
        for cookie in self.client.cookies.jar:
            if cookie.name == name and cookie.value:
                return cookie.value
        return ""

    def _inject_session_headers(self, request: httpx.Request) -> None:
        """固定头之外只补三样：真实 csrftoken、x-uid、重复的 sessionid。

        发往第三方域名（如 mp.weixin.qq.com）时，把这些会话头全部剥掉。
        """
        if not self._is_primary_url(request.url):
            for name in SESSION_HEADER_NAMES:
                if name in request.headers:
                    request.headers.pop(name)
            return

        token = self.csrf_token()
        if token:
            request.headers["X-CSRFToken"] = token
        if self.uid and "x-uid" not in request.headers:
            request.headers["X-UID"] = self.uid
        sessionid = self._cookie_value("sessionid")
        if sessionid and "sessionid" not in request.headers:
            request.headers["sessionid"] = sessionid

    # ---------- CSRF ----------

    def csrf_token(self) -> str:
        """返回 cookie jar 里真实下发的 csrftoken，没有则返回空串。"""
        for cookie in self.client.cookies.jar:
            if cookie.name == "csrftoken" and cookie.value:
                return cookie.value
        return ""

    def ensure_csrf_token(self, force: bool = False) -> str:
        """确保拿到服务端下发的真实 csrftoken。

        优先复用 cookie 里的值；没有则访问会下发 csrftoken 的页面接口。
        不再伪造随机 token：伪造值既过不了 CSRF 校验，也会让客户端指纹不一致。
        """
        if not force:
            token = self.csrf_token()
            if token:
                return token

        for path in ("/v/course_meta/user_info", "/v2/api/web/courses/list?identity=2"):
            try:
                self.client.get(path, timeout=15)
            except httpx.HTTPError as e:
                log.warning("获取 csrftoken 的请求失败 %s: %s", path, e)
                continue
            token = self.csrf_token()
            if token:
                log.info("已从服务端获取真实 csrftoken（来源 %s）", path)
                return token

        log.warning("未能获取真实 csrftoken；后续请求将不携带 x-csrftoken")
        return ""

    # ---------- 日志 ----------

    @staticmethod
    def _log_request(request: httpx.Request) -> None:
        request.extensions["_log_start"] = time.time()
        body = request.content.decode("utf-8", "replace")[:300]
        log.info("请求 %s %s %s", request.method, request.url, body)

    @staticmethod
    def _log_response(response: httpx.Response) -> None:
        # response hook 在响应体读取前触发，先读出来才能记录内容
        response.read()
        elapsed = time.time() - response.request.extensions.get("_log_start", time.time())
        content_type = response.headers.get("content-type", "")
        if content_type.startswith("image"):
            body = f"<图片 {len(response.content)} 字节>"
        else:
            body = response.text[:800]
        log.info("响应 %s %s %.2fs %s",
                 response.status_code, response.request.url, elapsed, body)

    # ---------- 登录 ----------

    def get_qr_info(self) -> Dict[str, Any]:
        """获取 qrContent 和 token"""
        response = self.client.get("/api/v3/user/login/pre-info")
        response.raise_for_status()
        data = response.json()

        if data.get("code") != 0:
            raise RuntimeError(f"获取二维码失败: {data.get('msg')}")

        return {
            "qrContent": data["data"]["qrContent"],
            "qrImage": data["data"]["qrImage"],
            "token": data["data"]["token"],
        }

    def download_qr_image(self, qr_image_url: str, filename: str = "login_qr.png") -> Path:
        """step3 下载接口返回的二维码图片并保存"""
        resp = self.client.get(qr_image_url)
        resp.raise_for_status()
        content_type = resp.headers.get("content-type", "")
        # Quick Look 依赖扩展名选择解析器，需与实际格式一致
        ext = ".png" if "png" in content_type else ".jpg"
        path = Path(filename).with_suffix(ext).resolve()
        path.write_bytes(resp.content)
        print(f"登录二维码已保存为 {path}")
        return path

    def display_qr_code(self, path: Path) -> Optional[subprocess.Popen]:
        """在弹窗中显示二维码，返回进程句柄，关闭窗口用 .terminate()"""
        if sys.platform == "darwin" and shutil.which("qlmanage"):
            proc = subprocess.Popen(
                ["qlmanage", "-p", str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            print("已弹出二维码窗口，请用手机扫码")
            return proc

        print(f"当前平台不支持弹窗，请手动打开二维码: {path}")
        return None

    def close_qr_window(self, proc: Optional[subprocess.Popen]) -> None:
        if proc and proc.poll() is None:
            proc.terminate()
            print("已关闭二维码窗口")

    def poll_login_status(self, token: str) -> Optional[Dict[str, Any]]:
        """step4: 长轮询登录状态（服务端会 hold 约30秒）

        返回用户信息表示登录成功；返回 None 表示二维码超时，需要重新获取。
        """
        response = self.client.post("/api/v3/user/login", json={"token": token})
        response.raise_for_status()
        result = response.json()

        if result.get("code") == 0:
            print("登录成功！")
            log.info("登录成功: %s", result.get("data"))
            user = result.get("data") or {}
            self.set_uid(user.get("id"))
            # 登录后会话可能重新下发 csrftoken，重新读一次
            self.ensure_csrf_token()
            return user

        print(f"扫码未完成: code={result.get('code')} msg={result.get('msg')}")
        log.info("扫码未完成: code=%s msg=%s", result.get("code"), result.get("msg"))
        return None

    def login_by_qr(self, max_attempts: int = 3) -> Optional[Dict[str, Any]]:
        """完整扫码登录流程：取码 → 弹窗展示 → 长轮询，二维码过期则重新获取"""
        preview = None
        # 先确保有真实 csrftoken 再走登录接口
        self.ensure_csrf_token()
        try:
            for attempt in range(1, max_attempts + 1):
                qr_info = self.get_qr_info()
                # pre-info 响应也可能下发 csrftoken，提交登录前再确认一次
                self.ensure_csrf_token()
                print(f"qrImage: {qr_info['qrImage']}")

                path = self.download_qr_image(qr_info["qrImage"])
                preview = self.display_qr_code(path)

                user = self.poll_login_status(qr_info["token"])
                self.close_qr_window(preview)
                preview = None
                if user:
                    return user

                if attempt < max_attempts:
                    print(f"二维码已过期，重新获取 ({attempt}/{max_attempts})")
            print("多次刷新后仍未扫码，放弃登录")
            log.warning("多次刷新后仍未扫码，放弃登录")
            return None
        finally:
            self.close_qr_window(preview)

    def get_basic_info(self) -> Dict[str, Any]:
        """登录后获取完整用户信息（依赖登录下发的 sessionid/sid cookie）"""
        response = self.client.get("/api/v3/user/basic-info")
        response.raise_for_status()
        data = response.json()

        if data.get("code") != 0:
            raise RuntimeError(f"获取用户信息失败: {data.get('msg')}")
        info = data["data"]
        self.set_uid(info.get("id"))
        return info

    # ---------- Cookie ----------

    def export_cookies(self) -> Dict[str, str]:
        """导出当前 client 的 cookie jar 为 {name: value}（含服务端轮换后的新值）"""
        return {c.name: c.value for c in self.client.cookies.jar if c.value}

    def apply_cookies(self, cookies: Dict[str, Any]) -> None:
        """清空现有 cookie，再恢复指定账号的 cookie。

        显式绑定 domain，避免无 domain 的 cookie 被 httpx 发送到第三方域名。
        """
        self.client.cookies.clear()
        for name, raw in cookies.items():
            if name.startswith("__"):
                continue
            if isinstance(raw, dict):
                value = raw.get("value")
                domain = raw.get("domain") or self._host
                path = raw.get("path") or "/"
            else:
                value = raw
                domain = self._host
                path = "/"
            if value in (None, ""):
                continue
            self.client.cookies.set(str(name), str(value), domain=str(domain), path=str(path))
        log.info("已恢复 cookie: %s", list(cookies.keys()))

    # ---------- 会话 ----------

    def validate_session(self) -> Optional[Dict[str, Any]]:
        """校验当前 cookie 是否有效：有效返回用户信息，失效返回 None"""
        self.ensure_csrf_token()
        try:
            response = self.client.get("/api/v3/user/basic-info")
            data = response.json()
        except (httpx.HTTPError, ValueError) as e:
            log.warning("cookie 校验请求失败: %s", e)
            return None

        if data.get("code") != 0 or not data.get("data"):
            log.info("cookie 已失效: code=%s msg=%s", data.get("code"), data.get("msg"))
            return None
        info = data["data"]
        self.set_uid(info.get("id"))
        return info

    def close(self):
        self.client.close()
