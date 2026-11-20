"""雨课堂错误码映射：把接口返回的 code 变成可读含义与处置建议。

错误码来源：yuketang-auto-checkin 的 docs/06、docs/12、docs/www.yuketang.cn.md
以及本项目 logs/rainclass.log 的实测记录。不同部署/版本的语义可能不同，
因此这里只做「展示与分流」，不据此自动伪造凭据或自动重试写请求。
"""
from typing import Dict, Optional, Tuple


# code -> (名称, 含义, 建议动作)
ERROR_CODES: Dict[int, Tuple[str, str, str]] = {
    # 本地/传输类
    -1: ("BAD_RESPONSE", "响应不是有效 JSON（可能被代理或校园网网关拦截）",
         "检查网络/代理，稍后重试"),
    # 会话类
    401: ("HTTP_UNAUTHORIZED", "未登录或登录态已失效", "重新扫码添加账号"),
    401000: ("SESSION_NOT_EXISTS", "会话不存在或已失效", "重新扫码添加账号"),
    50000: ("UNAUTHENTICATED", "会话已失效", "重新扫码添加账号"),
    # 课节/参数类
    50001: ("API_CHANGED", "雨课堂接口可能已变更", "升级程序并核对接口字段"),
    50002: ("LESSON_UNAUTHORIZED", "课节参数不合法或无权访问", "确认 lessonId 为 courseware_id 字符串"),
    50004: ("LESSON_END", "该课节已结束", "无需再签到"),
    50016: ("CLASSROOM_NOT_FOUND", "找不到对应课堂", "确认 lessonId 是 courseware_id 而非活动 id"),
    50027: ("NOT_IN_CLASSROOM", "账号不在这门课的班级里", "确认账号与班级，不要强行提交"),
    50400: ("BAD_REQUEST", "请求格式错误", "检查请求体类型与请求头"),
    # 动态二维码类
    50033: ("QR_CODE_NOT_FOUND", "二维码无法识别", "重新获取老师屏幕上的最新动态码"),
    50070: ("DYNAMIC_QR_CHECK_IN_REFUSED", "该节为动态二维码签到，普通签到被拒",
            "需要 app/scan 兑换真码后以 source=21 提交；本程序不伪造动态码"),
    51201: ("QR_CODE_MALFORMED", "动态二维码不合规范（缺少 c/t/s）", "粘贴完整的二维码 URL"),
    51202: ("QR_CODE_SIGNATURE_INVALID", "动态二维码签名验证失败（伪造或已过期）",
            "重新获取当前有效的二维码"),
    # 位置签到类
    51210: ("LOCATION_REQUIRED", "该课要求位置签到", "本程序未实现位置签到链路"),
}

SESSION_ERROR_CODES = frozenset({401, 401000, 50000})


def lookup(code: Optional[int], status: Optional[int] = None) -> Tuple[str, str, str]:
    """返回 (名称, 含义, 建议动作)；未知码给出可排查的兜底描述。"""
    if isinstance(code, str) and code.isdigit():
        code = int(code)
    if code in ERROR_CODES:
        return ERROR_CODES[code]  # type: ignore[index]
    if status and int(status) in ERROR_CODES:
        return ERROR_CODES[int(status)]
    shown = code if code is not None else status
    return ("UNKNOWN", f"未收录的错误码 {shown}", "查看日志中的完整响应，确认接口是否变更")


def is_session_expired(code: Optional[int], status: Optional[int] = None) -> bool:
    """会话失效判定：业务码 50000/401000 或 HTTP 401 都按登录失效处理。"""
    if isinstance(code, str) and code.isdigit():
        code = int(code)
    return code in SESSION_ERROR_CODES or status == 401


def describe(code: Optional[int], msg: str = "", status: Optional[int] = None) -> str:
    name, meaning, hint = lookup(code, status)
    text = f"[{code} {name}] {meaning}"
    if msg and msg.upper() not in (name.upper(), meaning.upper()):
        text += f"：{msg}"
    if hint:
        text += f"（建议：{hint}）"
    return text


class CheckinError(RuntimeError):
    """带错误码分类的签到/课时查询异常，便于上层按 code 分流。"""

    def __init__(self, code: Optional[int], msg: str = "",
                 status: Optional[int] = None, hint: str = ""):
        self.code = code
        self.server_msg = str(msg or "")
        self.status = status
        name, meaning, default_hint = lookup(code, status)
        self.name = name
        self.meaning = meaning
        self.hint = hint or default_hint
        text = f"[{code} {name}] {meaning}"
        if self.server_msg and self.server_msg.upper() not in (name.upper(), meaning.upper()):
            text += f"：{self.server_msg}"
        if self.hint:
            text += f"（建议：{self.hint}）"
        super().__init__(text)
