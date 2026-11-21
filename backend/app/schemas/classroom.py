from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ClassroomJoinRequest(BaseModel):
    classroom_id: str = Field(default="", max_length=64)
    course_name: str = Field(default="", max_length=255)
    classroom_name: str = Field(default="", max_length=255)
    source: Literal[21, 46] = 21
    refresh: bool = False
    restart: bool = False


class ClassroomAnswerRequest(BaseModel):
    problem_id: str = Field(min_length=1, max_length=128)
    problem_type: int = Field(ge=1, le=5)
    result: str | list[str]


class ClassroomTraceEvent(BaseModel):
    event: str = Field(min_length=1, max_length=80)
    ts: int | None = None
    data: dict = Field(default_factory=dict)


class ClassroomTraceBatch(BaseModel):
    session_id: str = Field(default="", max_length=80)
    events: list[ClassroomTraceEvent] = Field(default_factory=list, max_length=100)
