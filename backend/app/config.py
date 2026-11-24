from __future__ import annotations

import os
import secrets
from functools import lru_cache
from pathlib import Path

from cryptography.fernet import Fernet
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]


def _read_or_create(path: Path, factory) -> str:
    """读取密钥文件；不存在时生成并收紧权限。"""
    try:
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return value
    except FileNotFoundError:
        pass

    value = factory()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return value


def _new_secret() -> str:
    return secrets.token_urlsafe(48)


def _new_fernet_key() -> str:
    return Fernet.generate_key().decode()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="YKT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "RainClass"
    version: str = "0.1.0"
    data_dir: Path = Field(default=ROOT_DIR / "data")
    database_url: str = ""
    secret_key: str = ""
    encryption_key: str = ""
    host: str = "127.0.0.1"
    port: int = 8000
    cookie_secure: bool = False
    session_max_age: int = 7 * 24 * 3600
    upstream_base_url: str = "https://changjiang.yuketang.cn"
    # 留空时从 upstream_base_url 推导为 wss://<host>/wsapp/
    upstream_ws_url: str = ""
    classroom_idle_seconds: int = 1800
    classroom_ws_proxy: bool = True
    # 真实课堂联调：记录脱敏后的 HTTP/WS 帧，默认关闭。
    classroom_trace: bool = False
    classroom_trace_dir: Path | None = None
    checkin_source: int = 21
    dynamic_checkin_source: int = 46
    request_timeout: float = 45.0
    qr_ttl_seconds: int = 180
    log_level: str = "INFO"
    inspect_enabled: bool = True
    inspect_initial_delay_seconds: int = 60
    inspect_interval_hours: float = 24.0
    inspect_limit: int = 100
    plan_enabled: bool = True
    plan_check_interval_seconds: int = 30
    plan_grace_minutes: int = 90
    plan_utc_offset_hours: int = 8
    # 自动巡课时多个账号之间随机等待，避免同一时间集中请求。
    plan_account_delay_min_seconds: float = 5.0
    plan_account_delay_max_seconds: float = 15.0
    # 签到成功后自动回读考勤；未计入时后台继续重试，无需用户手动点击。
    checkin_readback_enabled: bool = True
    checkin_readback_initial_delay_seconds: int = 20
    checkin_readback_interval_seconds: int = 15
    checkin_readback_max_attempts: int = 8
    checkin_readback_max_interval_seconds: int = 300
    checkin_readback_max_age_minutes: int = 45
    push_enabled: bool = True
    push_subject: str = "mailto:admin@example.com"
    frontend_dist: Path = ROOT_DIR / "frontend" / "dist"
    cors_origins: str = "http://127.0.0.1:5173,http://localhost:5173"

    def model_post_init(self, __context) -> None:  # noqa: D401
        self.data_dir = Path(self.data_dir).expanduser().resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "logs").mkdir(parents=True, exist_ok=True)

        if self.classroom_trace_dir is None:
            self.classroom_trace_dir = self.data_dir / "classroom-trace"
        else:
            self.classroom_trace_dir = Path(self.classroom_trace_dir).expanduser().resolve()

        if not self.database_url:
            self.database_url = f"sqlite:///{self.data_dir / 'app.db'}"
        if not self.secret_key:
            self.secret_key = _read_or_create(self.data_dir / "secret.key", _new_secret)
        if not self.encryption_key:
            self.encryption_key = _read_or_create(
                self.data_dir / "encryption.key", _new_fernet_key
            )

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def frontend_dist_path(self) -> Path:
        return Path(self.frontend_dist).expanduser().resolve()

    @property
    def vapid_private_key_path(self) -> Path:
        return self.data_dir / "vapid_private.pem"


@lru_cache
def get_settings() -> Settings:
    return Settings()
