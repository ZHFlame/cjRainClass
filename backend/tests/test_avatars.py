from app.services.avatars import normalize_avatar_url


def test_normalize_avatar_url_upgrades_http_cdn_url() -> None:
    assert normalize_avatar_url(
        "http://qn-sx.yuketang.cn/tougao_pic_test.png"
    ) == "https://qn-sx.yuketang.cn/tougao_pic_test.png"


def test_normalize_avatar_url_rejects_untrusted_hosts() -> None:
    assert normalize_avatar_url("https://example.com/avatar.png") is None
    assert normalize_avatar_url("http://127.0.0.1/avatar.png") is None
    assert normalize_avatar_url("") is None
