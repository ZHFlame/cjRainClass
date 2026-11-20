"""多账号 cookie 的本地存取：每个账号一个 JSON 文件，放在 CookiesData/accounts 下。"""
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List

from logger import log

ACCOUNT_DIR = Path(__file__).resolve().parent / "CookiesData" / "accounts"


def _account_path(uid: Any) -> Path:
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(uid))
    return ACCOUNT_DIR / f"{safe_id}.json"


def _write_account_file(path: Path, data: Dict[str, Any]) -> None:
    """原子写入并收紧权限，避免崩溃留下半个文件或明文被其他用户读取。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)


def save_account(user_info: Dict[str, Any], cookies: Dict[str, str]) -> Path:
    """保存（或覆盖）一个账号的 user_info 与 cookies"""
    if not cookies:
        raise ValueError("cookies 为空，无法保存")
    data = {
        "user_info": user_info,
        "cookies": dict(cookies),
        "saved_at": int(time.time()),
    }
    path = _account_path(user_info.get("id") or user_info.get("schoolNumber") or "unknown")
    _write_account_file(path, data)
    log.info("账号已保存: %s (user id=%s)", path, user_info.get("id"))
    return path


def update_cookies(account: Dict[str, Any], cookies: Dict[str, str]) -> Path:
    """把服务端轮换后的新 cookie 落盘。

    每轮响应都可能刷新 sessionid；只保存登录时那份会让下一次运行拿着旧值。
    返回写入路径；无变化或缺少路径时返回 None。
    """
    path = account.get("path")
    if not path or not cookies:
        return None
    path = Path(path)

    data: Dict[str, Any] = {}
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = {}

    if data.get("cookies") == cookies:
        return None

    if not data.get("user_info"):
        data["user_info"] = account.get("user_info") or {}
    data.setdefault("saved_at", int(account.get("saved_at") or time.time()))
    data["cookies"] = dict(cookies)
    data["rotated_at"] = int(time.time())
    _write_account_file(path, data)
    account["cookies"] = dict(cookies)
    log.info("cookie 已轮换落盘: %s", path)
    return path


def list_accounts() -> List[Dict[str, Any]]:
    """读取全部已保存账号，按保存时间倒序；损坏或缺少 cookies 的文件会被跳过"""
    if not ACCOUNT_DIR.exists():
        return []
    accounts = []
    for path in ACCOUNT_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError) as e:
            log.warning("读取账号文件失败，已跳过 %s: %s", path, e)
            continue
        if not isinstance(data.get("cookies"), dict) or not data["cookies"]:
            continue
        data["path"] = path
        accounts.append(data)
    accounts.sort(key=lambda a: a.get("saved_at") or 0, reverse=True)
    return accounts


def load_account(account: Dict[str, Any]) -> Dict[str, str]:
    """返回账号文件中的 cookies 字典"""
    return account.get("cookies") or {}
