"""T5 单元测试：拆解报告校验/解析、要点映射、Prompt 构造、媒体指纹/下载与预算辅助函数。"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

import pytest

from app.analysis import breakdown, budget, transcription
from app.config import Settings


def _valid_report() -> dict:
    return {
        "topic_type": "家装避坑",
        "audience": "预算敏感的年轻业主",
        "hook": "装修多花 5 万的 3 个坑，第 2 个几乎人人都踩",
        "structure": [
            {"part": "开头钩子", "content": "先报损失金额，制造继续看的动机"},
            {"part": "方案展示", "content": "逐条展示避坑做法与对比画面"},
            {"part": "行动号召", "content": "引导评论区领取清单"},
        ],
        "emotion": "焦虑 → 共鸣 → 信任 → 行动",
        "golden_lines": ["预算不是省出来的，是规划出来的", "别等装完才后悔"],
        "playbook": ["先抛损失再给方案，让用户愿意看完", "用对比画面强化可信度"],
        "risks": ["避免绝对化承诺", "报价因城市差异需注明"],
    }


# --------------------------------------------------------------------------- 报告校验与解析


def test_validate_report_normalizes_and_strips():
    data = _valid_report()
    data["hook"] = "  首尾带空格  "
    data["golden_lines"] = ["  金句一  "]
    out = breakdown.validate_report(data)
    assert out["hook"] == "首尾带空格"
    assert out["golden_lines"] == ["金句一"]
    assert out["structure"][1] == {"part": "方案展示", "content": "逐条展示避坑做法与对比画面"}
    # 可选字段 risks 缺省时归一化为空列表
    data.pop("risks")
    assert breakdown.validate_report(data)["risks"] == []


@pytest.mark.parametrize(
    "mutate,keyword",
    [
        (lambda d: d.pop("hook"), "hook"),
        (lambda d: d.__setitem__("topic_type", ""), "topic_type"),
        (lambda d: d.__setitem__("hook", "x" * 201), "hook"),
        (lambda d: d.__setitem__("audience", 123), "audience"),
        (lambda d: d.__setitem__("structure", [{"part": "只有一段", "content": "x"}]), "structure"),
        (lambda d: d.__setitem__("structure", [{"part": "a", "content": "b"}] * 9), "structure"),
        (lambda d: d.__setitem__("structure", [{"part": "", "content": "b"}, {"part": "c", "content": "d"}]), "structure"),
        (lambda d: d.__setitem__("golden_lines", []), "golden_lines"),
        (lambda d: d.__setitem__("golden_lines", ["x" * 81]), "golden_lines"),
        (lambda d: d.__setitem__("playbook", "不是数组"), "playbook"),
        (lambda d: d.__setitem__("risks", [f"r{i}" for i in range(6)]), "risks"),
    ],
)
def test_validate_report_rejects_invalid_fields(mutate, keyword):
    data = _valid_report()
    mutate(data)
    with pytest.raises(breakdown.BreakdownValidationError) as excinfo:
        breakdown.validate_report(data)
    assert excinfo.value.errors
    assert any(keyword in message for message in excinfo.value.errors)


def test_validate_report_requires_object():
    with pytest.raises(breakdown.BreakdownValidationError):
        breakdown.validate_report(["not", "an", "object"])
    with pytest.raises(breakdown.BreakdownValidationError):
        breakdown.validate_report(None)


def test_parse_breakdown_response_accepts_json_fences_and_surrounding_text():
    payload = json.dumps(_valid_report(), ensure_ascii=False)
    fenced = breakdown.parse_breakdown_response(f"```json\n{payload}\n```")
    assert fenced["topic_type"] == "家装避坑" and len(fenced["structure"]) == 3

    wrapped = breakdown.parse_breakdown_response(f"这是分析结果：{payload} 以上。")
    assert wrapped["hook"].startswith("装修多花")

    plain_fence = breakdown.parse_breakdown_response(f"```\n{payload}\n```")
    assert plain_fence["golden_lines"][0] == "预算不是省出来的，是规划出来的"


def test_parse_breakdown_response_rejects_empty_or_invalid_json():
    with pytest.raises(breakdown.BreakdownValidationError) as empty:
        breakdown.parse_breakdown_response("   ")
    assert "为空" in str(empty.value)

    with pytest.raises(breakdown.BreakdownValidationError) as bad:
        breakdown.parse_breakdown_response("{not valid json")
    assert "JSON" in str(bad.value)

    # 合法 JSON 但缺少必填字段 → 校验错误
    with pytest.raises(breakdown.BreakdownValidationError) as missing:
        breakdown.parse_breakdown_response(json.dumps({"topic_type": "只有选题"}))
    assert any("hook" in message for message in missing.value.errors)


# --------------------------------------------------------------------------- 要点 → 灵感映射


def test_resolve_point_excerpt_maps_four_point_types():
    report = breakdown.validate_report(_valid_report())
    assert breakdown.resolve_point_excerpt(report, "hook") == (
        "hook",
        "装修多花 5 万的 3 个坑，第 2 个几乎人人都踩",
    )
    assert breakdown.resolve_point_excerpt(report, "structure", 1) == (
        "structure",
        "方案展示：逐条展示避坑做法与对比画面",
    )
    assert breakdown.resolve_point_excerpt(report, "golden_line", 0) == (
        "golden_line",
        "预算不是省出来的，是规划出来的",
    )
    assert breakdown.resolve_point_excerpt(report, "risk", 1) == ("counter_example", "报价因城市差异需注明")
    # index 缺省取第 0 项
    assert breakdown.resolve_point_excerpt(report, "golden_line")[1] == "预算不是省出来的，是规划出来的"


def test_resolve_point_excerpt_rejects_bounds_and_unknown_type():
    report = breakdown.validate_report(_valid_report())
    with pytest.raises(breakdown.BreakdownValidationError):
        breakdown.resolve_point_excerpt(report, "structure", 3)
    with pytest.raises(breakdown.BreakdownValidationError):
        breakdown.resolve_point_excerpt(report, "golden_line", 2)
    with pytest.raises(breakdown.BreakdownValidationError):
        breakdown.resolve_point_excerpt(report, "risk", -1)
    with pytest.raises(breakdown.BreakdownValidationError):
        breakdown.resolve_point_excerpt(report, "unknown", 0)
    empty = dict(report)
    empty["risks"] = []
    with pytest.raises(breakdown.BreakdownValidationError):
        breakdown.resolve_point_excerpt(empty, "risk", 0)


# --------------------------------------------------------------------------- Prompt 构造


def test_build_breakdown_messages_includes_context_and_transcript():
    work = {
        "title": "装修避坑指南",
        "description": "三个常见增项",
        "hashtags": ["家装", "装修避坑"],
        "work_type": "video",
        "duration_sec": 45,
        "publish_time": "2026-12-20",
        "digg": 1200,
        "comment_count": 80,
        "collect_count": 300,
        "share_count": 40,
        "play_count": None,
        "viral_index": 95.5,
        "rising_score": 98.0,
        "author_nickname": "老王家装",
        "author_followers": 30000,
        "transcript": "今天聊聊装修最容易多花钱的三个地方。第一是水电改造……",
    }
    messages = breakdown.build_breakdown_messages(work, work["transcript"])
    assert [item["role"] for item in messages] == ["system", "user"]
    assert "breakdown_v1" in messages[0]["content"]
    user = messages[1]["content"]
    assert "标题：装修避坑指南" in user
    assert "#家装 #装修避坑" in user
    assert "播放 未知（对标作品通常不可得）" in user
    assert "爆款指数：95.5 · 起飞指数：98.0" in user
    assert "【口播转写】\n今天聊聊装修最容易多花钱的三个地方" in user

    # 超长转写截断到 6000 字符；无转写时给出明确占位，不编造画面
    long_text = "字" * (breakdown.TRANSCRIPT_MAX_CHARS + 500)
    truncated_messages = breakdown.build_breakdown_messages(work, long_text)
    transcript_block = truncated_messages[1]["content"].split("【口播转写】\n", 1)[1]
    assert transcript_block.startswith("字" * 100)
    assert len(transcript_block.split("\n\n请严格按系统要求", 1)[0]) == breakdown.TRANSCRIPT_MAX_CHARS

    no_transcript = breakdown.build_breakdown_messages(dict(work, transcript=None), None)
    assert "（无转写；请主要依据标题、文案与话题标签分析" in no_transcript[1]["content"]
    # 缺失指标不伪装成数值
    missing = dict(work)
    for key in ("viral_index", "rising_score", "author_followers"):
        missing[key] = None
    missing_user = breakdown.build_breakdown_messages(missing, None)[1]["content"]
    assert "爆款指数：未知（样本不足或未计算） · 起飞指数：未知" in missing_user
    assert "粉丝 未知" in missing_user


# --------------------------------------------------------------------------- 媒体指纹与下载


def test_media_fingerprint_is_stable_and_url_sensitive():
    first = transcription.media_fingerprint("https://example.com/a.mp4")
    assert first == transcription.media_fingerprint("https://example.com/a.mp4")
    assert first != transcription.media_fingerprint("https://example.com/b.mp4")
    assert len(first) == 32 and all(ch in "0123456789abcdef" for ch in first)


class _FakeResponse:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)

    def read(self, _size: int = -1) -> bytes:
        return self._chunks.pop(0) if self._chunks else b""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_download_media_streams_and_enforces_size_limit(tmp_path):
    seen_requests: list = []

    def opener(request, timeout=0):
        seen_requests.append((request.full_url, timeout))
        return _FakeResponse([b"abc", b"defg"])

    dest = transcription.download_media("https://example.com/v.mp4", tmp_path / "sub" / "v.media", opener=opener, timeout=5)
    assert dest.read_bytes() == b"abcdefg"
    assert seen_requests == [("https://example.com/v.mp4", 5)]

    too_big = tmp_path / "big.media"
    with pytest.raises(transcription.TranscriptionError) as excinfo:
        transcription.download_media(
            "https://example.com/big.mp4", too_big, opener=lambda req, timeout=0: _FakeResponse([b"12345", b"67890"]), max_bytes=8
        )
    assert "超过大小上限" in str(excinfo.value)
    assert not too_big.exists()

    empty = tmp_path / "empty.media"
    with pytest.raises(transcription.TranscriptionError):
        transcription.download_media("https://example.com/empty.mp4", empty, opener=lambda req, timeout=0: _FakeResponse([]))
    assert not empty.exists()


def test_faster_whisper_transcriber_reports_missing_dependency(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "faster_whisper":
            raise ImportError("no module named faster_whisper")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    transcriber = transcription.FasterWhisperTranscriber("small", "cpu", "int8")
    with pytest.raises(transcription.TranscriptionUnavailableError) as excinfo:
        transcriber.transcribe("ignored.media")
    assert "faster-whisper" in str(excinfo.value)


# --------------------------------------------------------------------------- 预算辅助


def test_budget_helpers_shanghai_day_and_provider():
    # UTC 17:00 = 上海次日 01:00
    assert budget.today_shanghai(datetime(2026, 12, 27, 17, 0, tzinfo=timezone.utc)) == date(2026, 12, 28)
    assert budget.today_shanghai(datetime(2026, 12, 27, 15, 59, tzinfo=timezone.utc)) == date(2026, 12, 27)
    assert budget.today_shanghai(datetime(2026, 12, 27, 16, 0)) == date(2026, 12, 28)  # naive 视为 UTC

    assert budget.provider_from_settings(Settings(llm_api_base="https://api.deepseek.com")) == "deepseek"
    assert budget.provider_from_settings(Settings(llm_api_base="https://api.openai.com/v1")) == "openai_compatible"


def test_budget_error_message_and_attributes():
    error = budget.BudgetExceededError(used=120, limit=100, day="2026-12-28")
    assert error.used == 120 and error.limit == 100 and error.day == "2026-12-28"
    assert "2026-12-28" in str(error) and "120" in str(error) and "100" in str(error)


def test_breakdown_prompt_file_exists_and_documents_schema():
    content = breakdown.PROMPT_PATH.read_text(encoding="utf-8")
    for field in ("topic_type", "audience", "hook", "structure", "emotion", "golden_lines", "playbook", "risks"):
        assert field in content
    assert "严格 JSON" in content
