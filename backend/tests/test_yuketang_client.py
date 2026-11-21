from __future__ import annotations

import httpx
import pytest

from app.services.yuketang.client import RainClassAuth

BASE = "https://changjiang.yuketang.cn"


def make_auth(handler, uid=None) -> RainClassAuth:
    return RainClassAuth(
        base_url=BASE,
        transport=httpx.MockTransport(handler),
        uid=uid,
    )


def test_session_headers_are_injected() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["headers"] = request.headers
        return httpx.Response(200, json={"code": 0, "data": {"id": 1}})

    auth = make_auth(handler, uid=59053419)
    auth.apply_cookies({"sessionid": "s1", "csrftoken": "csrf"})
    auth.client.get("/api/v3/user/basic-info")

    headers = seen["headers"]
    assert headers.get("x-client") == "app"
    assert headers.get("user-agent") == "Android"
    assert headers.get("x-csrftoken") == "csrf"
    assert headers.get("x-uid") == "59053419"
    assert headers.get("sessionid") == "s1"
    auth.close()


def test_foreign_domain_gets_no_session_headers() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["headers"] = request.headers
        return httpx.Response(200, content=b"img", headers={"content-type": "image/png"})

    auth = make_auth(handler, uid=1)
    auth.apply_cookies({"sessionid": "secret", "csrftoken": "secret-csrf"})
    content, content_type = auth.fetch_qr_image(
        "https://mp.weixin.qq.com/cgi-bin/showqrcode?ticket=x"
    )
    assert content == b"img"
    assert content_type == "image/png"

    headers = seen["headers"]
    for name in ("cookie", "xtbz", "x-csrftoken", "x-client", "x-uid", "sessionid"):
        assert name not in headers
    auth.close()


def test_qr_image_rejects_non_whitelisted_host() -> None:
    auth = make_auth(lambda request: httpx.Response(200, content=b"img"))
    with pytest.raises(RuntimeError):
        auth.fetch_qr_image("https://evil.example.com/qr.png")
    with pytest.raises(RuntimeError):
        auth.fetch_qr_image("http://mp.weixin.qq.com/qr.png")
    auth.close()


def test_get_qr_info_and_login_poll() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v3/user/login/pre-info":
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "qrContent": "http://weixin.qq.com/q/x",
                        "qrImage": "https://mp.weixin.qq.com/qr.png",
                        "token": "qr-token",
                    },
                },
            )
        if request.url.path == "/api/v3/user/login":
            return httpx.Response(200, json={"code": 0, "data": {"id": 9, "name": "T"}})
        return httpx.Response(200, json={"code": 0})

    auth = make_auth(handler)
    info = auth.get_qr_info()
    assert info["token"] == "qr-token"
    user = auth.poll_login_status("qr-token")
    assert user == {"id": 9, "name": "T"}
    assert auth.uid == "9"
    auth.close()
