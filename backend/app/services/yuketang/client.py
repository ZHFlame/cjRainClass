from __future__ import annotations

import logging
import ssl
import time
import uuid
from typing import Any
from urllib.parse import urlparse

import httpx
import truststore

from app.core.logging import redact

log = logging.getLogger("rainclass.yuketang")

# 使用系统信任链，兼容系统代理（如 Clash）的证书。
_DEFAULT_VERIFY = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

# 固定使用 CourseHelper 的 App 静态头（lib/api/api_service.dart:33-45）。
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
SESSION_HEADER_NAMES = (
    "X-CSRFToken",
    "X-UID",
    "sessionid",
    "xtbz",
    "x-client",
    "brand",
    "uuid",
    "buildnumber",
    "xtua",
    "systemversion",
    "incremental",
    "isphysicaldevice",
    "Authorization",
    "Cookie",
)

_IMAGE_HOSTS = {"mp.weixin.qq.com", "weixin.qq.com"}
_MAX_IMAGE_BYTES = 3 * 1024 * 1024


def _is_yuketang(host: str) -> bool:
    return host == "yuketang.cn" or host.endswith(".yuketang.cn")


class RainClassAuth:
    """同步版雨课堂客户端；由 FastAPI 的同步端点在线程池中调用。"""

    def __init__(
        self,
        base_url: str = "https://changjiang.yuketang.cn",
        transport: httpx.BaseTransport | None = None,
        uid: Any = None,
        timeout: float = 45.0,
        verify: bool | str | ssl.SSLContext | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self._host = (urlparse(self.base_url).hostname or "").lower()
        self.uid = str(uid) if uid not in (None, "", 0, "0") else ""
        # 由课堂链路注入；只记录当前课堂的 HTTP/WS，不记录登录流程。
        self.trace: Any = None

        self.client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            follow_redirects=True,
            verify=_DEFAULT_VERIFY if verify is None else verify,
            transport=transport,
            event_hooks={
                "request": [
                    self._inject_session_headers,
                    self._log_request,
                    self._trace_request,
                ],
                "response": [self._log_response, self._trace_response],
            },
            headers=dict(FIXED_HEADERS),
        )

    # ---------- 请求头 ----------

    def set_uid(self, uid: Any) -> None:
        if uid not in (None, "", 0, "0"):
            self.uid = str(uid)

    def _is_primary_url(self, url: httpx.URL) -> bool:
        host = (url.host or "").lower()
        if host == self._host:
            return True
        return _is_yuketang(self._host) and _is_yuketang(host)

    def _cookie_value(self, name: str) -> str:
        for cookie in self.client.cookies.jar:
            if cookie.name == name and cookie.value:
                return cookie.value
        return ""

    def _inject_session_headers(self, request: httpx.Request) -> None:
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
        for cookie in self.client.cookies.jar:
            if cookie.name == "csrftoken" and cookie.value:
                return cookie.value
        return ""

    def ensure_csrf_token(self, force: bool = False) -> str:
        if not force:
            token = self.csrf_token()
            if token:
                return token

        for path in ("/v/course_meta/user_info", "/v2/api/web/courses/list?identity=2"):
            try:
                self.client.get(path, timeout=15)
            except httpx.HTTPError as exc:
                log.warning("获取 csrftoken 的请求失败 path=%s error=%s", path, exc)
                continue
            token = self.csrf_token()
            if token:
                log.debug("已获取服务端下发的 csrftoken")
                return token

        log.warning("未能获取真实 csrftoken；后续请求将不携带 x-csrftoken")
        return ""

    # ---------- 日志 ----------

    @staticmethod
    def _log_request(request: httpx.Request) -> None:
        request.extensions["_log_start"] = time.time()
        log.info("请求 %s %s", request.method, request.url.path)
        if log.isEnabledFor(logging.DEBUG) and request.content:
            body = request.content.decode("utf-8", "replace")[:300]
            log.debug("请求体 %s", redact(body))

    def _trace_request(self, request: httpx.Request) -> None:
        if self.trace is None:
            return
        request_id = uuid.uuid4().hex[:16]
        request.extensions["_trace_id"] = request_id
        try:
            self.trace.http_request(
                request_id,
                request.method,
                str(request.url),
                dict(request.headers),
                request.content,
                request.headers.get("content-type", ""),
            )
        except Exception:  # noqa: BLE001
            log.exception("课堂 trace 请求记录失败")

    def _trace_response(self, response: httpx.Response) -> None:
        if self.trace is None:
            return
        request = response.request
        request_id = request.extensions.get("_trace_id") or uuid.uuid4().hex[:16]
        started = request.extensions.get("_log_start")
        try:
            self.trace.http_response(
                request_id,
                request.method,
                str(request.url),
                response.status_code,
                dict(response.headers),
                response.content,
                response.headers.get("content-type", ""),
                elapsed=time.time() - started if started else None,
                history=[str(item.url) for item in response.history],
            )
        except Exception:  # noqa: BLE001
            log.exception("课堂 trace 响应记录失败")

    @staticmethod
    def _log_response(response: httpx.Response) -> None:
        response.read()
        elapsed = time.time() - response.request.extensions.get("_log_start", time.time())
        content_type = response.headers.get("content-type", "")
        log.info(
            "响应 %s %s %.2fs",
            response.status_code,
            response.request.url.path,
            elapsed,
        )
        if log.isEnabledFor(logging.DEBUG):
            if content_type.startswith("image"):
                body = f"<图片 {len(response.content)} 字节>"
            else:
                body = redact(response.text[:800])
            log.debug("响应体 %s", body)

    # ---------- 登录 ----------

    def get_qr_info(self) -> dict[str, Any]:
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

    def fetch_qr_image(self, qr_image_url: str) -> tuple[bytes, str]:
        """代理下载二维码图片，限制域名、类型和大小。"""
        parsed = urlparse(qr_image_url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not (host in _IMAGE_HOSTS or _is_yuketang(host)):
            raise RuntimeError("二维码图片域名不在白名单内")

        response = self.client.get(qr_image_url, timeout=20, follow_redirects=False)
        if response.is_redirect:
            raise RuntimeError("二维码图片返回了重定向，已拒绝")
        response.raise_for_status()
        content_type = response.headers.get("content-type", "image/jpeg").split(";")[0]
        if not content_type.startswith("image/"):
            raise RuntimeError("二维码地址返回的不是图片")
        if not response.content:
            raise RuntimeError("二维码图片为空")
        if len(response.content) > _MAX_IMAGE_BYTES:
            raise RuntimeError("二维码图片过大")
        return response.content, content_type

    def poll_login_status(self, token: str) -> dict[str, Any] | None:
        """长轮询登录状态；服务端会 hold 约 30 秒。

        返回用户信息表示登录成功；None 表示尚未扫码/二维码过期。
        """
        response = self.client.post("/api/v3/user/login", json={"token": token})
        response.raise_for_status()
        result = response.json()
        if result.get("code") == 0:
            user = result.get("data") or {}
            self.set_uid(user.get("id"))
            self.ensure_csrf_token()
            return user
        log.debug("扫码未完成: code=%s msg=%s", result.get("code"), result.get("msg"))
        return None

    def get_basic_info(self) -> dict[str, Any]:
        response = self.client.get("/api/v3/user/basic-info")
        response.raise_for_status()
        data = response.json()
        if data.get("code") != 0:
            raise RuntimeError(f"获取用户信息失败: {data.get('msg')}")
        info = data["data"]
        self.set_uid(info.get("id"))
        return info

    # ---------- Cookie ----------

    def export_cookies(self) -> dict[str, str]:
        return {c.name: c.value for c in self.client.cookies.jar if c.value}

    def apply_cookies(self, cookies: dict[str, Any]) -> None:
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
        log.debug("已恢复账号 Cookie，共 %d 项", len(cookies))

    # ---------- 会话 ----------

    def validate_session(
        self, *, raise_on_transport: bool = False
    ) -> dict[str, Any] | None:
        """校验会话。

        raise_on_transport=True 时，网络错误/上游 5xx 会抛出异常，供每日巡检
        区分“Cookie 真的失效”和“临时网络故障”，避免误标账号失效。
        """
        self.ensure_csrf_token()
        try:
            response = self.client.get("/api/v3/user/basic-info")
        except httpx.HTTPError as exc:
            if raise_on_transport:
                raise
            log.warning("Cookie 校验请求失败: %s", exc)
            return None

        if response.status_code in (401, 403):
            log.info("Cookie 已失效: HTTP %s", response.status_code)
            return None
        if response.status_code >= 500:
            if raise_on_transport:
                raise RuntimeError(f"上游返回 HTTP {response.status_code}")
            log.warning("Cookie 校验遇到上游 HTTP %s", response.status_code)
            return None

        try:
            data = response.json()
        except ValueError as exc:
            if raise_on_transport:
                raise
            log.warning("Cookie 校验响应不是 JSON: %s", exc)
            return None

        if data.get("code") != 0 or not data.get("data"):
            log.info("Cookie 已失效: code=%s msg=%s", data.get("code"), data.get("msg"))
            return None
        info = data["data"]
        self.set_uid(info.get("id"))
        return info

    def close(self) -> None:
        self.client.close()
