from rainclass_auth import RainClassAuth


def main():
    auth = RainClassAuth()
    preview = None
    try:
        qr_info = auth.get_qr_info()
        print(f"qrContent: {qr_info['qrContent']}")
        print(f"token: {qr_info['token']}")

        path = auth.generate_qr_code(qr_info["qrContent"])
        preview = auth.display_qr_code(path)

        user = auth.poll_login_status(qr_info["token"])
        print(f"登录结果: {user}")
        if user:
            print(f"cookies: {dict(auth.client.cookies)}")
    except Exception as e:
        print(f"发生错误: {e}")
    finally:
        auth.close_qr_window(preview)
        auth.close()


if __name__ == "__main__":
    main()
