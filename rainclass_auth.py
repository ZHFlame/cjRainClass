import httpx
import ssl
import shutil
import subprocess
import sys
import time
import json
import truststore
from pathlib import Path
from typing import Optional, Dict, Any

from logger import log


class RainClassAuth:
    def __init__(self, base_url="https://changjiang.yuketang.cn"):
        self.cookie_path = Path("./CookiesData/cookies.json")
        self.client = httpx.Client(
            base_url=base_url,
            timeout=45.0,
            follow_redirects=True,
            # 使用系统信任链，兼容系统代理（如 Clash）的证书
            verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
            event_hooks={"request": [self._log_request], "response": [self._log_response]},
            headers={
                "Accept": "application/json, text/plain, */*",
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) RainClassroom/7.1.2 Chrome/142.0.7444.265 Electron/39.8.9 Safari/537.36",
                "X-Client": "desktop",
                "desktop-v": "v2",
                "xtbz": "ykt",
            },
        )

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
            return result.get("data") or {}

        print(f"扫码未完成: code={result.get('code')} msg={result.get('msg')}")
        log.info("扫码未完成: code=%s msg=%s", result.get("code"), result.get("msg"))
        return None

    def get_basic_info(self) -> Dict[str, Any]:
        """登录后获取完整用户信息（依赖登录下发的 sessionid/sid cookie）"""
        response = self.client.get("/api/v3/user/basic-info")
        response.raise_for_status()
        data = response.json()

        if data.get("code") != 0:
            raise RuntimeError(f"获取用户信息失败: {data.get('msg')}")
        return data["data"]

    def save_cookies(self) -> None:
        """把当前 client 的 cookie jar 落盘"""
        self.cookie_path.parent.mkdir(parents=True, exist_ok=True)
        data ={
            "user_info": self.get_basic_info(),
            "cookies": {c.name: c.value for c in self.client.cookies.jar},
            "saved_at": int(time.time()),
            }

        self.cookie_path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
        print(f"登录态已保存: {self.cookie_path}")
        log.info("登录态已保存: %s (user id=%s)", self.cookie_path,
                 data["user_info"].get("id"))

    def load_cookies(self) -> bool:
        """从磁盘恢复 cookie 到 client；返回是否成功加载"""
        if not self.cookie_path.exists():
            return False
        try:
            data = json.loads(self.cookie_path.read_text())
            cookies = data.get("cookies") or {}
            if not isinstance(cookies, dict) or not cookies:
                return False
            for name, value in cookies.items():
                self.client.cookies.set(name, value)
            # 关键：set 之后确认真的写进 jar 了
            print(f"已恢复 cookie: {list(cookies.keys())}")
            log.info("已恢复 cookie: %s", list(cookies.keys()))
            return True
        except Exception as e:
            print(f"恢复 cookie 失败: {e}")
            log.warning("恢复 cookie 失败: %s", e)
            return False

    def clear_cookies(self) -> None:
        self.client.cookies.clear()
        if self.cookie_path.exists():
            self.cookie_path.unlink()
        print("已清除本地登录态")
    def close(self):
        self.client.close()
