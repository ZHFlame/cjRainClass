from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

PlanKey = Literal["morning", "afternoon"]


class PlanRunOut(BaseModel):
    id: int
    plan: str
    run_date: date
    status: str
    checked: int
    skipped: int
    failed: int
    message: str
    started_at: datetime
    finished_at: datetime | None = None


class PlanOut(BaseModel):
    key: PlanKey
    label: str
    time: str
    description: str
    enabled: bool
    joined_at: datetime | None = None
    last_run: PlanRunOut | None = None


class PlansOut(BaseModel):
    timezone: str
    plans: list[PlanOut]


class PlanUpdateRequest(BaseModel):
    enabled: bool
