from rainclass_auth import RainClassAuth
from lesson import Lesson


def choose_lessons(classrooms):
    """交互选择要签到的课程；回车=全部，q=跳过"""
    try:
        raw = input("请选择要签到的课程编号（空格/逗号分隔，回车=全部，q=跳过）: ").strip()
    except EOFError:
        print("非交互环境，跳过签到")
        return []

    if raw.lower() == "q":
        return []
    if not raw:
        return classrooms

    indexes = set()
    for part in raw.replace(",", " ").split():
        if part.isdigit() and 1 <= int(part) <= len(classrooms):
            indexes.add(int(part))
        else:
            print(f"忽略无效编号: {part}")
    return [classrooms[i - 1] for i in sorted(indexes)]


def main():
    auth = RainClassAuth()
    preview = None
    try:
        for attempt in range(1, 4):
            qr_info = auth.get_qr_info()
            print(f"qrImage: {qr_info['qrImage']}")

            path = auth.download_qr_image(qr_info["qrImage"])
            preview = auth.display_qr_code(path)

            user = auth.poll_login_status(qr_info["token"])
            if user:
                print(f"登录结果: {user}")
                print(f"cookies: {dict(auth.client.cookies)}")
                print(f"用户信息: {auth.get_basic_info()}")
                auth.save_cookies()

                lesson = Lesson(auth)
                classrooms = lesson.list_on_lessons()
                if classrooms:
                    for classroom in choose_lessons(classrooms):
                        try:
                            result = lesson.checkin_lesson(classroom["lessonId"])
                            print(f"签到成功: {classroom.get('courseName')} -> {result}")
                        except Exception as e:
                            print(f"签到失败: {classroom.get('courseName')}: {e}")
                break

            auth.close_qr_window(preview)
            preview = None
            if attempt < 3:
                print(f"二维码已过期，重新获取 ({attempt}/3)")

        else:
            print("多次刷新后仍未扫码，退出")
    except Exception as e:
        print(f"发生错误: {e}")
    finally:
        auth.close_qr_window(preview)
        auth.close()


if __name__ == "__main__":
    main()
