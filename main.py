import random
import time
from datetime import datetime
from typing import Any, Dict, List

import account_store
from errors import CheckinError, is_session_expired
from lesson import Lesson
from logger import log
from rainclass_auth import RainClassAuth

MENU = """
========== 雨课堂签到 ==========
1. 添加账号（扫码登录）
2. 使用已保存账号签到
0. 退出
"""

# 节流：账号之间、账号内各步骤之间都加随机间隔，避免固定频率打上游
ACCOUNT_GAP = (2.0, 5.0)
STEP_GAP = (0.8, 2.0)


def account_label(account: Dict[str, Any]) -> str:
    info = account.get("user_info") or {}
    name = info.get("name") or info.get("nickname") or "未知用户"
    number = info.get("schoolNumber")
    return f"{name}（{number}）" if number else name


def jitter(gap: tuple, reason: str) -> None:
    """在 [min, max] 秒之间随机等待，降低固定节奏带来的风控特征。"""
    seconds = random.uniform(*gap)
    log.info("等待 %.1fs（%s）", seconds, reason)
    time.sleep(seconds)


def parse_indexes(raw: str, total: int) -> List[int]:
    """把 "1 3,5" 解析为合法编号列表（1 起始），去重排序"""
    indexes = set()
    for part in raw.replace(",", " ").split():
        if part.isdigit() and 1 <= int(part) <= total:
            indexes.add(int(part))
        else:
            print(f"忽略无效编号: {part}")
            log.warning("忽略无效编号: %s (输入=%r)", part, raw)
    return sorted(indexes)


def choose_accounts(accounts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """选择要使用的账号；回车=全部，q=返回"""
    for index, account in enumerate(accounts, 1):
        saved_at = account.get("saved_at")
        when = (datetime.fromtimestamp(saved_at).strftime("%Y-%m-%d %H:%M")
                if saved_at else "未知")
        print(f"{index}. {account_label(account)} | 保存于 {when}")

    try:
        raw = input("请选择账号编号（空格/逗号分隔，回车=全部，q=返回）: ").strip()
    except EOFError:
        print("非交互环境，取消")
        return []

    if raw.lower() == "q":
        return []
    if not raw:
        log.info("用户选择全部账号")
        return accounts

    selected = [accounts[i - 1] for i in parse_indexes(raw, len(accounts))]
    log.info("用户选择账号: %s", [account_label(a) for a in selected])
    return selected


def choose_lessons(classrooms: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """交互选择要签到的课程；回车=全部，q=跳过"""
    try:
        raw = input("请选择要签到的课程编号（空格/逗号分隔，回车=全部，q=跳过）: ").strip()
    except EOFError:
        print("非交互环境，跳过签到")
        return []

    if raw.lower() == "q":
        log.info("用户选择跳过签到")
        return []
    if not raw:
        log.info("用户选择全部课程签到")
        return classrooms

    selected = [classrooms[i - 1] for i in parse_indexes(raw, len(classrooms))]
    log.info("用户选择签到: %s", [c.get("courseName") for c in selected])
    return selected


def persist_cookies(auth: RainClassAuth, account: Dict[str, Any]) -> None:
    """把服务端轮换后的 cookie 写回账号文件。"""
    current = auth.export_cookies()
    if not current:
        return
    try:
        account_store.update_cookies(account, current)
    except OSError as e:
        print(f"cookie 落盘失败: {e}")
        log.warning("cookie 落盘失败: %s", e)


def report_unconfirmed_attend(attend: Dict[str, Any]) -> None:
    """考勤回读未确认时，如实说明卡在哪一步。"""
    if not attend:
        print("  考勤回读: 未获得结果，请到雨课堂核对")
    elif not attend.get("classroomId"):
        print("  考勤回读: 缺少 classroomId，无法确认，请到雨课堂核对")
    elif attend.get("found") is False:
        print("  考勤回读: 学习记录里没有这节课，请到雨课堂核对")
    elif attend.get("attend") is None:
        print("  考勤回读: 记录里没有 attend_status 字段，无法确认，请到雨课堂核对")
    else:
        print("  考勤回读: attend_status=false，可能老师尚未发起或计入有延迟，请稍后核对")


def add_account() -> None:
    """扫码登录并保存账号，完成后返回主菜单"""
    auth = RainClassAuth()
    try:
        print("\n开始扫码登录...")
        user = auth.login_by_qr()
        if not user:
            print("未完成扫码登录，返回主菜单")
            return

        info = auth.get_basic_info()
        path = account_store.save_account(info, auth.export_cookies())
        print(f"登录成功: {account_label({'user_info': info})}")
        print(f"账号已保存: {path}")
    except Exception as e:
        print(f"添加账号失败: {e}")
        log.exception("添加账号失败")
    finally:
        auth.close()


def use_accounts() -> None:
    """选择已保存账号，校验 cookies 后执行课程查询与签到"""
    accounts = account_store.list_accounts()
    if not accounts:
        print("暂无已保存的账号，请先从主菜单添加")
        return

    for position, account in enumerate(choose_accounts(accounts)):
        if position > 0:
            jitter(ACCOUNT_GAP, "账号间节流")
        label = account_label(account)
        auth = RainClassAuth()
        session_valid = False
        try:
            auth.apply_cookies(account_store.load_account(account))
            # 已有账号的 user_info 里带 id，先设置好，App 端点才能带 x-uid
            auth.set_uid((account.get("user_info") or {}).get("id"))
            jitter(STEP_GAP, "校验会话前")
            user = auth.validate_session()
            if not user:
                print(f"账号 {label} 的 cookies 已失效，请重新添加")
                log.warning("账号 %s 的 cookies 已失效", label)
                continue

            session_valid = True
            # 校验过程中 sessionid 可能已被服务端轮换，先落盘再继续
            persist_cookies(auth, account)
            print(f"cookies 有效: {user.get('name') or label}")

            lesson = Lesson(auth)
            jitter(STEP_GAP, "查询进行中课堂前")
            for classroom in choose_lessons(lesson.list_on_lessons()):
                name = classroom.get("courseName")
                try:
                    jitter(STEP_GAP, "提交签到前")
                    result = lesson.checkin_lesson(classroom["lessonId"])

                    try:
                        attend = lesson.wait_attend_state(
                            classroom.get("classroomId"), classroom["lessonId"])
                    except CheckinError as e:
                        print(f"签到请求已提交，但考勤回读失败: {name}: {e}")
                        log.warning("考勤回读失败: %s: %s", name, e)
                        if is_session_expired(e.code, e.status):
                            session_valid = False
                            print("会话已失效，停止该账号后续签到，请重新扫码添加")
                            break
                        attend = {}

                    if attend.get("attend") is True:
                        print(f"签到成功（考勤已计入）: {name}")
                        log.info("签到成功且考勤已计入: %s lessonId=%s role=%s",
                                 name, classroom.get("lessonId"), result.get("role"))
                    else:
                        print(f"签到请求已被接受，但未确认计入考勤: {name}")
                        report_unconfirmed_attend(attend)
                        log.warning("签到请求已接受但考勤未确认: %s lessonId=%s attend=%s",
                                    name, classroom.get("lessonId"), attend)

                    # 每次请求后都可能轮换 cookie，逐次回写
                    persist_cookies(auth, account)
                except CheckinError as e:
                    print(f"签到失败: {name}: {e}")
                    log.warning("签到失败: %s: %s", name, e)
                    if is_session_expired(e.code, e.status):
                        session_valid = False
                        print("会话已失效，停止该账号后续签到，请重新扫码添加")
                        break
                except Exception as e:
                    print(f"签到失败: {name}: {e}")
                    log.warning("签到失败: %s: %s", name, e)
        except CheckinError as e:
            if is_session_expired(e.code, e.status):
                session_valid = False
                print(f"账号 {label} 会话已失效，请重新扫码添加")
            else:
                print(f"账号 {label} 查询失败: {e}")
            log.warning("账号 %s 处理失败: %s", label, e)
        except Exception as e:
            print(f"账号 {label} 处理失败: {e}")
            log.exception("账号 %s 处理失败", label)
        finally:
            if session_valid:
                persist_cookies(auth, account)
            auth.close()


def main() -> None:
    log.info("程序启动")
    while True:
        print(MENU)
        try:
            choice = input("请选择: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if choice == "1":
            add_account()
        elif choice == "2":
            use_accounts()
        elif choice == "0":
            break
        else:
            print("无效选项，请重新选择")

    print("已退出")
    log.info("程序退出")


if __name__ == "__main__":
    main()
