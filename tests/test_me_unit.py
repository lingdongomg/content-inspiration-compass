"""T8 单元测试：作品链接解析、模板表头、比率/整数解析、归因标签归一化、状态阈值。"""

from __future__ import annotations

import pytest

from app.me import service as me


def test_platform_work_id_extraction():
    assert me.extract_platform_work_id("https://www.douyin.com/video/7430726516528401698") == "7430726516528401698"
    assert me.extract_platform_work_id("https://www.douyin.com/user/x?modal_id=7123456789012345678") == "7123456789012345678"
    assert me.extract_platform_work_id("https://www.iesdouyin.com/share/video/7000000000000000001/?region=CN") == "7000000000000000001"
    assert me.extract_platform_work_id("7430726516528401698") == "7430726516528401698"
    assert me.extract_platform_work_id("https://example.com/no-id") is None
    assert me.extract_platform_work_id(None) is None


def test_template_columns_and_csv():
    text = me.template_csv()
    lines = text.strip().split("\n")
    assert len(lines) == 2
    header = lines[0].split(",")
    for column in ("作品链接", "作品ID", "标题", "发布时间", "时长", "播放量", "点赞", "评论", "收藏", "分享", "涨粉", "完播率", "平均播放时长", "2秒跳出率"):
        assert column in header
    assert "装修预算翻倍的 3 个隐藏增项" in lines[1]


def test_ratio_and_number_parsers():
    assert me._parse_ratio("35%", field="完播率") == 0.35
    assert me._parse_ratio(" 28 ％ ", field="2秒跳出率") == 0.28
    assert me._parse_ratio("0.42", field="完播率") == 0.42
    assert me._parse_ratio(None, field="完播率") is None
    for bad in ("150%", "1.2", "-0.1", "abc", "nan"):
        with pytest.raises(me._RowError):
            me._parse_ratio(bad, field="完播率")
    assert me._parse_non_negative_int("1,200", field="播放量") == 1200
    assert me._parse_non_negative_int(None, field="播放量") is None
    with pytest.raises(me._RowError):
        me._parse_non_negative_int("十万", field="播放量")
    with pytest.raises(me._RowError):
        me._parse_non_negative_int("-5", field="播放量")
    assert me._parse_signed_int("-3", field="涨粉") == -3
    assert me._parse_decimal("18.5", field="平均播放时长") == 18.5
    with pytest.raises(me._RowError):
        me._parse_decimal("abc", field="平均播放时长")


def test_datetime_and_attribution_tags():
    parsed = me._parse_datetime("2026-12-20 19:30", field="发布时间")
    assert parsed is not None and parsed.isoformat() == "2026-12-20T11:30:00+00:00"
    with pytest.raises(me._RowError):
        me._parse_datetime("昨天", field="发布时间")

    assert me._normalize_attribution_tags([" 选题 ", "前3秒", "选题", "", "自定义"]) == ["选题", "前3秒", "自定义"]
    assert me._normalize_attribution_tags(None) == []
    with pytest.raises(me.MeError):
        me._normalize_attribution_tags("不是数组")
    with pytest.raises(me.MeError):
        me._normalize_attribution_tags([f"t{i}" for i in range(21)])
    with pytest.raises(me.MeError):
        me._normalize_attribution_tags(["x" * 21])


def test_baseline_state_thresholds_and_required_sample():
    assert me._state_for_ratio(1.5) == "above"
    assert me._state_for_ratio(1.49) == "on_track"
    assert me._state_for_ratio(0.7) == "on_track"
    assert me._state_for_ratio(0.69) == "below"
    assert me._state_for_ratio(None) == "unknown"
    assert me.BASELINE_SAMPLE_SIZE == 20
    assert me.ATTRIBUTION_PRESETS == ("选题", "标题", "封面", "前3秒", "结构", "时长", "发布时间", "音乐")
    assert me.STAGES == ("2h", "24h", "72h", "7d")
