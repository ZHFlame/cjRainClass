from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pywebpush import WebPushException, webpush

from app.config import get_settings

log = logging.getLogger("rainclass.push")


@dataclass(frozen=True)
class VapidKeys:
    private_key_path: Path
    public_key: str
    subject: str


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def ensure_vapid_keys(path: Path, subject: str) -> VapidKeys:
    path = Path(path)
    if path.exists():
        private_key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    else:
        private_key = ec.generate_private_key(ec.SECP256R1())
        pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(pem)
        path.chmod(0o600)
        log.info("已生成 VAPID 密钥: %s", path)

    public_bytes = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    return VapidKeys(
        private_key_path=path,
        public_key=_b64url(public_bytes),
        subject=subject,
    )


@lru_cache
def get_vapid_keys() -> VapidKeys:
    settings = get_settings()
    return ensure_vapid_keys(settings.vapid_private_key_path, settings.push_subject)


def send_web_push(subscription: dict, payload: dict) -> None:
    keys = get_vapid_keys()
    webpush(
        subscription_info=subscription,
        data=json.dumps(payload, ensure_ascii=False),
        vapid_private_key=str(keys.private_key_path),
        vapid_claims={"sub": keys.subject},
        timeout=10,
        ttl=86400,
        headers={"Urgency": "high"},
    )


def push_error_status(exc: WebPushException) -> int | None:
    response = getattr(exc, "response", None)
    return getattr(response, "status_code", None)
