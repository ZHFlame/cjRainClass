from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class AdminLogOut(BaseModel):
    id: str
    kind: Literal["audit", "checkin", "answer"]
    action: str
    label: str
    status: str
    user_id: int | None = None
    user_name: str = ""
    student_number: str = ""
    account_id: int | None = None
    account_name: str | None = None
    message: str = ""
    detail: str = ""
    created_at: datetime
