# 该文件通过web端接口获取登录二维码，并轮询登录状态，获取cookies
# 与现存工小湖思路不同，可行性未知，咱不考虑该方式
import httpx
import qrcode
import time
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional, Dict, Any


class RainClassAuth:
    def __init__(self, base_url="https://changjiang.yuketang.cn"):
        self.base_url = base_url.rstrip("/")
        # Web 会话头：xtbz + 同源 Referer。
        # 不再使用 x-client: web, h5 / X-Requested-With / Xt-Agent：
        # 这套 H5 头会让 /api/v3/app/scan 直接 400（见 CourseHelper 逆向报告）。
        self.client = httpx.Client(
            base_url=self.base_url,
            timeout=35.0,
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/142.0.0.0 Safari/537.36",
                "xtbz": "ykt",
                "Referer": self.base_url + "/v2/web/index",
                "Accept": "application/json, text/plain, */*",
            },
        )

    def get_csrf_token(self) -> str :
        """步骤1：获取 csrftoken"""
        response = self.client.get("/v/course_meta/user_info")
        response.raise_for_status()
        csrf_token = response.cookies.get("csrftoken")
        if not csrf_token:
            raise ValueError("未能获取CSRFToken")
        return csrf_token

    def get_qr_info(self) -> Dict[str, Any]:
        """第二步：获取 qrContent 和 token"""
        csrf = self.get_csrf_token()
        # 请求头中携带 CSRF Token [citation:1]
        resp = self.client.get(
            "/api/v3/user/login/app-web-pre-info",
            headers={"X-CSRFToken": csrf},
        )
        resp.raise_for_status()
        data = resp.json()

        if data.get("code") != 0:
            raise RuntimeError(f"获取二维码失败: {data.get('msg')}")

        return {
            "qrContent": data["data"]["qrContent"],
            "token": data["data"]["token"],
        }

    def generate_qr_code(self, qr_content: str, filename: str = "login_qr.png") -> Path:
        """step3 生成二维码图片并保存"""
        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_L,
            box_size=10,
            border=4,
        )
        qr.add_data(qr_content)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        path = Path(filename).resolve()
        img.save(path)
        print(f"登陆二维码已保存为 {path}")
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

    def poll_login_status(self, token: str, interval: float = 2.0, max_attempts : int = 60 ) -> Optional[Dict[str, Any]]:
        """step4: 轮询登录状态"""
        csrf = self.client.cookies.get("csrftoken","")
        url = "/api/v3/user/login/app-web-login"
        for attempt in range(max_attempts):
            response = self.client.post(
                url,
                json={"token": token},
                headers={"X-CSRFToken": csrf}
            )
            response.raise_for_status()
            result = response.json()

            if result.get("code") == 0 and result.get("data"):
                user_data = result["data"]
                print("登录成功！")
                return {
                    "UserID": user_data.get("UserID") or user_data.get("user_id"),
                    "Auth": user_data.get("Auth") or user_data.get("auth"),
                }

                # 未成功则等待后重试
            print(f"等待扫码... ({attempt + 1}/{max_attempts}) code={result.get('code')} msg={result.get('msg')}")
            time.sleep(interval)

        print("轮询超时，二维码可能已失效，请重新获取")
        return None

    def close(self):
        self.client.close()

