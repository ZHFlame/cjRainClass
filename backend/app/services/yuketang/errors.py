"""带错误码分类的雨课堂异常。"""

from __future__ import annotations

import logging

log = logging.getLogger("rainclass.yuketang")

# code -> (名称, 含义, 建议动作)
ERROR_CODES: dict[int, tuple[str, str, str]] = {
    -1: (
        "BAD_RESPONSE",
        "响应不是有效 JSON（可能被代理或校园网网关拦截）",
        "检查网络/代理，稍后重试",
    ),
    401: ("HTTP_UNAUTHORIZED", "未登录或登录态已失效", "重新扫码添加账号"),
    401000: ("SESSION_NOT_EXISTS", "会话不存在或已失效", "重新扫码添加账号"),
    50000: ("UNAUTHENTICATED", "会话已失效", "重新扫码添加账号"),
    50001: ("API_CHANGED", "雨课堂接口可能已变更", "升级程序并核对接口字段"),
    50002: (
        "LESSON_UNAUTHORIZED",
        "课节参数不合法或无权访问",
        "确认 lessonId 为 courseware_id 字符串",
    ),
    50004: ("LESSON_END", "该课节已结束", "无需再签到"),
    50016: (
        "CLASSROOM_NOT_FOUND",
        "找不到对应课堂",
        "确认 lessonId 是 courseware_id 而非活动 id",
    ),
    50027: ("NOT_IN_CLASSROOM", "账号不在这门课的班级里", "确认账号与班级"),
    50400: ("BAD_REQUEST", "请求格式错误", "检查请求体类型与请求头"),
    50033: ("QR_CODE_NOT_FOUND", "二维码无法识别", "重新获取最新二维码"),
    50070: (
        "DYNAMIC_QR_CHECK_IN_REFUSED",
        "该课堂可能要求动态二维码签到",
        "先使用 source=21；如果被拒，确认后可改用 source=46 重试",
    ),
    51201: ("QR_CODE_MALFORMED", "动态二维码不合规范", "获取完整二维码"),
    51202: (
        "QR_CODE_SIGNATURE_INVALID",
        "动态二维码签名验证失败（伪造或已过期）",
        "重新获取当前有效的二维码",
    ),
    51210: ("LOCATION_REQUIRED", "该课要求位置签到", "本程序未实现位置签到链路"),
}

SESSION_ERROR_CODES = frozenset({401, 401000, 50000})


def lookup(
    code: int | None, status: int | None = None
) -> tuple[str, str, str]:
    if isinstance(code, str) and code.isdigit():
        code = int(code)
    if code in ERROR_CODES:
        return ERROR_CODES[code]  # type: ignore[index]
    if status and int(status) in ERROR_CODES:
        return ERROR_CODES[int(status)]
    shown = code if code is not None else status
    return (
        "UNKNOWN",
        f"未收录的错误码 {shown}",
        "查看日志中的完整响应，确认接口是否变更",
    )


def is_session_expired(code: int | None, status: int | None = None) -> bool:
    if isinstance(code, str) and code.isdigit():
        code = int(code)
    return code in SESSION_ERROR_CODES or status == 401


class CheckinError(RuntimeError):
    """带错误码分类的签到/课时查询异常，便于上层按 code 分流。"""

    def __init__(
        self,
        code: int | None,
        msg: str = "",
        status: int | None = None,
        hint: str = "",
    ):
        self.code = code
        self.server_msg = str(msg or "")
        self.status = status
        name, meaning, default_hint = lookup(code, status)
        self.name = name
        self.meaning = meaning
        self.hint = hint or default_hint
        text = f"[{code} {name}] {meaning}"
        if self.server_msg and self.server_msg.upper() not in (
            name.upper(),
            meaning.upper(),
        ):
            text += f"：{self.server_msg}"
        if self.hint:
            text += f"（建议：{self.hint}）"
        super().__init__(text)


# 触发“动态二维码确认”的错误：50070 是普通入口被拒，51201/51202 与动态码
# 本身有关；再兼容上游 message 里直接带 DYNAMIC_QR / 动态二维码 的情况。
DYNAMIC_QR_ERROR_CODES = frozenset({50070, 51201, 51202})


def is_dynamic_qr_error(code: int | None, msg: str = "") -> bool:
    if isinstance(code, str) and code.isdigit():
        code = int(code)
    if code in DYNAMIC_QR_ERROR_CODES:
        return True
    text = str(msg or "")
    upper = text.upper()
    return "DYNAMIC_QR" in upper or "动态二维码" in text
