from rainclass_auth import RainClassAuth
from lesson import Lesson

def main():
    auth = RainClassAuth()
    lesson = Lesson()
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
                lesson.list_on_lessons()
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
