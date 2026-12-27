"""T2-F3 标签规则与内容形式解析单元测试（不依赖数据库）。"""

from __future__ import annotations

import pytest

from app.tags.form_classifier import (
    FORM_TAGS,
    FormClassificationError,
    FormSuggestion,
    build_form_messages,
    load_form_prompt,
    parse_form_response,
)
from app.tags.service import burst_tag_for, frequency_tag_for, size_tag_for


@pytest.mark.parametrize(
    ("followers", "expected"),
    [
        (None, None),
        (0, "量级·新锐"),
        (9_999, "量级·新锐"),
        (10_000, "量级·成长"),
        (99_999, "量级·成长"),
        (100_000, "量级·腰部"),
        (999_999, "量级·腰部"),
        (1_000_000, "量级·头部"),
        (6_000_000, "量级·头部"),
    ],
)
def test_size_tag_tiers(followers, expected):
    assert size_tag_for(followers) == expected


@pytest.mark.parametrize(
    ("weekly", "expected"),
    [
        (0.0, "更新频率·断更"),
        (0.99, "更新频率·断更"),
        (1.0, "更新频率·周更1-2"),
        (2.99, "更新频率·周更1-2"),
        (3.0, "更新频率·周更3+"),
        (5.99, "更新频率·周更3+"),
        (6.0, "更新频率·日更"),
        (7.0, "更新频率·日更"),
    ],
)
def test_frequency_tag_tiers(weekly, expected):
    assert frequency_tag_for(weekly) == expected


@pytest.mark.parametrize(
    ("rate", "sample", "expected"),
    [
        (0.9, 4, None),          # 样本不足 5 条
        (None, 5, None),
        (0.30, 5, "爆款率·高"),
        (0.2999, 5, "爆款率·中"),
        (0.10, 5, "爆款率·中"),
        (0.0999, 5, "爆款率·低"),
        (0.0, 5, "爆款率·低"),
    ],
)
def test_burst_tag_tiers(rate, sample, expected):
    assert burst_tag_for(rate, sample) == expected


def test_parse_form_response_accepts_plain_and_fenced_json():
    plain = parse_form_response('{"form": "口播", "confidence": 0.86, "reason": "简介为讲解型"}')
    assert plain == FormSuggestion(form="口播", confidence=0.86, reason="简介为讲解型")
    assert plain.low_confidence is False

    fenced = parse_form_response('```json\n{"form": "教程", "confidence": 0.6, "reason": "步骤教学"}\n```')
    assert fenced.form == "教程" and fenced.low_confidence is False

    wrapped = parse_form_response('结果如下：{"form": "vlog", "confidence": 0.59, "reason": "日常记录"} 以上')
    assert wrapped.form == "vlog" and wrapped.low_confidence is True
    assert len(FORM_TAGS) == 8


@pytest.mark.parametrize(
    "text",
    [
        "",
        "我觉得是口播",
        "{not-json}",
        '{"form": "直播", "confidence": 0.9, "reason": "x"}',
        '{"form": "口播", "confidence": 1.2, "reason": "x"}',
        '{"form": "口播", "confidence": "high", "reason": "x"}',
        '{"form": "口播", "reason": "缺少 confidence"}',
        '["口播"]',
    ],
)
def test_parse_form_response_rejects_invalid_output(text):
    with pytest.raises(FormClassificationError):
        parse_form_response(text)


def test_build_form_messages_contains_profile_and_works():
    profile = {"nickname": "测试账号", "douyin_id": "dy_1", "followers": 68000, "bio": "分享小户型改造"}
    works = [
        {"title": "10 平米卧室改造", "description": "", "hashtags": ["家装", "小户型"], "work_type": "video"},
        {"title": "", "description": "收纳清单", "hashtags": [], "work_type": "image"},
    ]
    messages = build_form_messages(profile, works)
    assert messages[0]["role"] == "system" and messages[0]["content"] == load_form_prompt()
    assert "口播" in messages[0]["content"] and "vlog" in messages[0]["content"]
    user = messages[1]["content"]
    assert "测试账号" in user and "分享小户型改造" in user
    assert "1. [video] 10 平米卧室改造 #家装 小户型" in user
    assert "2. [image] 收纳清单" in user

    empty = build_form_messages(profile, [])
    assert "（暂无作品数据）" in empty[1]["content"]
