"""T4-F4 关键词归一化与匹配优先级单元测试。"""

from __future__ import annotations

import pytest

from app.trends.keywords import (
    KeywordEntry,
    KeywordMatcher,
    KeywordValidationError,
    T2S_MAP,
    normalize_display_word,
    normalize_for_match,
)


def test_normalization_case_width_traditional_and_whitespace():
    assert normalize_for_match("  ＡＢＣ OOTD  ") == "abcootd"
    assert normalize_for_match("OOTD穿搭") == "ootd穿搭"
    assert normalize_for_match("#家装# 改造") == "家装改造"
    # 全角字母 / 数字
    assert normalize_for_match("ｏｏｔｄ１２３") == "ootd123"
    # 繁转简（按字符映射）
    assert normalize_for_match("裝修避坑") == "装修避坑"
    assert normalize_for_match("陽台書房") == "阳台书房"
    assert normalize_for_match("全屋定製") == "全屋定制"
    assert normalize_for_match("家居收納") == "家居收纳"
    assert normalize_for_match("") == "" and normalize_for_match(None) == ""
    # 映射表均为单字符到单字符（保证长度与位置语义稳定）
    assert all(len(k) == 1 and len(v) == 1 for k, v in T2S_MAP.items())
    assert T2S_MAP["裝"] == "装" and T2S_MAP["製"] == "制"


def test_display_word_validation():
    assert normalize_display_word("  #家装   改造 ") == "家装 改造"
    assert normalize_display_word("OOTD") == "OOTD"  # 展示保留原大小写
    assert normalize_display_word("ＡＢＣ") == "ABC"  # NFKC 展示
    for bad in ("", "   ", "#", "!!!", "📌📌", "a" * 31, "词" * 31, None, 123):
        with pytest.raises(KeywordValidationError):
            normalize_display_word(bad)


def test_matcher_subscription_priority_and_longest_within_same_kind():
    entries = [
        KeywordEntry("家装改造", "家装改造", "track", 1, "t1"),
        KeywordEntry("家装", "家装", "track", 1, "t1"),
        KeywordEntry("家装", "家装", "subscription", 0, None),
        KeywordEntry("装修", "装修", "track", 1, "t1"),
        KeywordEntry("OOTD", "ootd", "subscription", 0, None),
    ]
    matcher = KeywordMatcher(entries)
    # 订阅词优先：即便赛道关键词更长，也返回订阅词
    assert matcher.match_text("家装改造避坑指南") == "家装"
    # 同为赛道关键词：更长（更具体）优先
    assert matcher.match_text("装修避坑") == "装修"
    # 全半角 / 大小写：关键词 OOTD 命中全角小写 ｏｏｔｄ，返回展示形式 OOTD
    assert matcher.match_text("今天的ｏｏｔｄ分享") == "OOTD"
    # 无命中不误报
    assert matcher.match_text("今天天气不错") is None
    assert matcher.match_text("") is None
    assert not KeywordMatcher([]) and KeywordMatcher([]).match_text("家装") is None

    # 同类型最长优先
    only_track = KeywordMatcher(
        [
            KeywordEntry("家装", "家装", "track", 1, "t1"),
            KeywordEntry("家装改造", "家装改造", "track", 1, "t1"),
        ]
    )
    assert only_track.match_text("家装改造避坑") == "家装改造"
    only_sub = KeywordMatcher(
        [
            KeywordEntry("装饰", "装饰", "subscription", 0, None),
            KeywordEntry("装饰设计", "装饰设计", "subscription", 0, None),
        ]
    )
    assert only_sub.match_text("装饰设计灵感") == "装饰设计"


def test_matcher_topic_exact_preferred_then_contains():
    entries = [
        KeywordEntry("改造", "改造", "subscription", 0, None),
        KeywordEntry("家装改造", "家装改造", "track", 1, "t1"),
        KeywordEntry("阳台", "阳台", "subscription", 0, None),
    ]
    matcher = KeywordMatcher(entries)
    # 话题精确相等优先于包含（即使包含命中的是更优先的订阅词）
    assert matcher.match_topic("家装改造") == "家装改造"
    # 无精确命中时退化为包含，并按订阅词优先
    assert matcher.match_topic("家装改造灵感") == "改造"
    # 简繁/全角在话题匹配同样生效
    assert matcher.match_topic("陽台書房") == "阳台"
    assert matcher.match_topic("完全无关") is None
    assert matcher.match_topic("") is None
