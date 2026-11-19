import httpx
import ssl
import shutil
import subprocess
import sys
import truststore
from pathlib import Path
from typing import Optional, Dict, Any


class RainClassAuth:
    def __init__(self, base_url="https://changjiang.yuketang.cn"):
        self.client = httpx.Client(
            base_url=base_url,
            timeout=45.0,
            follow_redirects=True,
            # 使用系统信任链，兼容系统代理（如 Clash）的证书
            verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
            headers={
                "Accept": "application/json, text/plain, */*",
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) RainClassroom/7.1.2 Chrome/142.0.7444.265 Electron/39.8.9 Safari/537.36",
                "X-Client": "desktop",
                "desktop-v": "v2",
                "xtbz": "ykt",
            },
        )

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
            return result.get("data") or {}

        print(f"扫码未完成: code={result.get('code')} msg={result.get('msg')}")
        return None

    def get_basic_info(self) -> Dict[str, Any]:
        """登录后获取完整用户信息（依赖登录下发的 sessionid/sid cookie）"""
        response = self.client.get("/api/v3/user/basic-info")
        response.raise_for_status()
        data = response.json()

        if data.get("code") != 0:
            raise RuntimeError(f"获取用户信息失败: {data.get('msg')}")
        return data["data"]

    def close(self):
        self.client.close()
