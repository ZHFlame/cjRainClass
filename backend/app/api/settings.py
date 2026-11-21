from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user
from app.config import get_settings
from app.db.models import User

router = APIRouter(tags=["settings"])


@router.get("/api/settings")
def get_app_settings(user: User = Depends(get_current_user)) -> dict:
    settings = get_settings()
    return {
        "checkin_source": settings.checkin_source,
        "dynamic_checkin_source": settings.dynamic_checkin_source,
        "upstream_base_url": settings.upstream_base_url,
        "version": settings.version,
        "qr_ttl_seconds": settings.qr_ttl_seconds,
    }
