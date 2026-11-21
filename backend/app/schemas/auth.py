from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SetupStatus(BaseModel):
    initialized: bool


class SetupRequest(BaseModel):
    username: str = Field(default="admin", min_length=1, max_length=64)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("username")
    @classmethod
    def _strip_username(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("用户名不能为空")
        return value


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class MeOut(BaseModel):
    id: int
    username: str
    csrf_token: str


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ykt_uid: str
    name: str
    school_number: str | None = None
    school: str | None = None
    status: str
    last_verified_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class QrSessionOut(BaseModel):
    login_id: str
    image_url: str
    expires_at: datetime


class QrStatusOut(BaseModel):
    status: str
    account_id: int | None = None
    error: str | None = None
    expires_at: datetime


class ClassroomOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    classroomId: str | int | None = None
    classroomName: str | None = None
    courseId: str | int | None = None
    courseName: str | None = None
    lessonId: str | int | None = None
    role: int | None = None
    openTeacher: bool | None = None
    teacherAvatar: str | None = None
    clone: bool | None = None


class OnLessonsOut(BaseModel):
    account_id: int
    classrooms: list[dict]


class CheckinRequest(BaseModel):
    account_id: int
    classroom_id: str = Field(min_length=1, max_length=64)
    lesson_id: str = Field(min_length=1, max_length=128)
    course_name: str = Field(default="", max_length=255)
    classroom_name: str = Field(default="", max_length=255)


class CheckinOut(BaseModel):
    id: int
    account_id: int
    classroom_id: str
    lesson_id: str
    course_name: str
    classroom_name: str
    request_ok: bool
    attend_status: bool | None = None
    error_code: int | None = None
    error_message: str = ""
    message: str = ""
    already: bool = False
    created_at: datetime
    updated_at: datetime
