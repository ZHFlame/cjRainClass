from __future__ import annotations

from fastapi import HTTPException

from app.services.yuketang.errors import CheckinError, is_session_expired


def ykt_http_error(error: CheckinError) -> HTTPException:
    expired = is_session_expired(error.code, error.status)
    detail = {
        "code": "YKT_SESSION_EXPIRED" if expired else "YKT_ERROR",
        "message": str(error),
        "ykt_code": error.code,
        "name": error.name,
        "hint": error.hint,
    }
    status_code = 409 if expired else 502
    return HTTPException(status_code=status_code, detail=detail)
