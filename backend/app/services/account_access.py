from __future__ import annotations

from app.db.models import Account, User


def normalize_student_number(value: str | None) -> str:
    return (value or "").strip()


def authorization_error_for_number(
    user: User, school_number: str | None
) -> str:
    """雨课堂账号必须属于当前登录用户，否则不允许使用。"""
    expected = normalize_student_number(user.student_number)
    actual = normalize_student_number(school_number)
    if not expected:
        return "当前登录账号未设置学号，无法校验雨课堂账号"
    if not actual:
        return "未获取到雨课堂账号的学号，请重新扫码或校验会话"
    if actual != expected:
        return "雨课堂账号的学号与当前登录账号不一致，该账号未授权"
    return ""


def account_authorization_error(user: User, account: Account) -> str:
    return authorization_error_for_number(user, account.school_number)
