"""T2-F1 账号输入解析单元测试（不依赖数据库）。"""

from __future__ import annotations

import pytest

from app.accounts.parsing import AccountInputError, SEC_UID_PATTERN, parse_account_input

SEC = "MS4wLjABAAAA" + "a" * 40


def test_sec_uid_direct():
    parsed = parse_account_input(SEC)
    assert parsed.sec_uid == SEC and parsed.source_kind == "sec_uid"
    assert SEC_UID_PATTERN.fullmatch(SEC)


def test_profile_url_with_query():
    parsed = parse_account_input(f"https://www.douyin.com/user/{SEC}?from_tab_name=main&showTab=post")
    assert parsed.sec_uid == SEC and parsed.source_kind == "user_url"
    assert parsed.raw_url is None


def test_share_text_containing_profile_url_and_chinese():
    raw = f"7.43 复制打开抖音，看看【测试账号的作品】 https://www.douyin.com/user/{SEC} 02/07 MwR:/"
    parsed = parse_account_input(raw)
    assert parsed.sec_uid == SEC and parsed.source_kind == "user_url"


def test_schemeless_profile_url_and_iesdouyin_share_url():
    parsed = parse_account_input(f"www.douyin.com/user/{SEC}")
    assert parsed.sec_uid == SEC and parsed.source_kind == "user_url"

    parsed_share = parse_account_input(f"https://www.iesdouyin.com/share/user/{SEC}?u_code=abc")
    assert parsed_share.sec_uid == SEC and parsed_share.source_kind == "user_url"


def test_loose_sec_uid_inside_text():
    parsed = parse_account_input(f"账号：{SEC} 请添加")
    assert parsed.sec_uid == SEC and parsed.source_kind == "sec_uid"


def test_short_link_returns_resolve_url():
    parsed = parse_account_input("https://v.douyin.com/iRNBho6/")
    assert parsed.sec_uid is None
    assert parsed.source_kind == "resolve_url"
    assert parsed.raw_url == "https://v.douyin.com/iRNBho6/"


def test_short_link_inside_share_text_strips_trailing_punctuation():
    parsed = parse_account_input("长按复制此条消息，打开抖音搜索 https://v.douyin.com/abc123/，查看TA的更多作品。")
    assert parsed.sec_uid is None and parsed.source_kind == "resolve_url"
    assert parsed.raw_url == "https://v.douyin.com/abc123/"

    parsed2 = parse_account_input("看看这个 v.douyin.com/xyz789/。")
    assert parsed2.source_kind == "resolve_url"
    assert parsed2.raw_url is not None and parsed2.raw_url.startswith("https://v.douyin.com/xyz789")


def test_video_link_returns_resolve_url():
    parsed = parse_account_input("https://www.douyin.com/video/7345492945006595379")
    assert parsed.sec_uid is None and parsed.source_kind == "resolve_url"
    assert parsed.raw_url == "https://www.douyin.com/video/7345492945006595379"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "你好，帮我看看这个账号",
        "MS4wLjABAAAA_too_short",
        "https://example.com/user/MS4wLjABAAAAaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    ],
)
def test_invalid_inputs_raise_account_input_error(raw):
    with pytest.raises(AccountInputError):
        parse_account_input(raw)


def test_douyin_link_without_user_path_returns_resolve_url():
    parsed = parse_account_input("https://www.douyin.com/")
    assert parsed.sec_uid is None and parsed.source_kind == "resolve_url"
    assert parsed.raw_url == "https://www.douyin.com/"
