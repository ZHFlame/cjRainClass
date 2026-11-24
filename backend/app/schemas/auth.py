from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator


class SetupStatus(BaseModel):
    initialized: bool


class SetupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    student_number: str = Field(
        min_length=1,
        max_length=64,
        validation_alias=AliasChoices("student_number", "username"),
    )
    password: str = Field(min_length=8, max_length=128)

    @field_validator("name", "student_number")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("不能为空")
        return value


class LoginRequest(BaseModel):
    student_number: str = Field(
        min_length=1,
        max_length=64,
        validation_alias=AliasChoices("student_number", "username"),
    )
    password: str = Field(min_length=1, max_length=128)


class MeOut(BaseModel):
    id: int
    name: str
    student_number: str
    role: str
    csrf_token: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    student_number: str
    role: str
    is_active: bool
    last_login_at: datetime | None = None
    created_at: datetime


class UserCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    student_number: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("name", "student_number")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("不能为空")
        return value


class UserUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    student_number: str | None = Field(default=None, min_length=1, max_length=64)
    password: str | None = Field(default=None, min_length=8, max_length=128)
    is_active: bool | None = None

    @field_validator("name", "student_number")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("不能为空")
        return value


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
    has_avatar: bool = False
    status: str
    authorized: bool = True
    authorization_message: str = ""
    last_verified_at: datetime | None = None
    last_inspected_at: datetime | None = None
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
    # 21=普通入口，46=动态二维码确认后的入口
    source: Literal[21, 46] = 21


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
    readback_attempts: int = 0
    next_readback_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
