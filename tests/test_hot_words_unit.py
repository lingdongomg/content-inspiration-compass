"""T4-F3 热词抽取与周粒度工具单元测试。"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from app.jobs import queue
from app.trends import hot_words
from app.trends.hot_words import (
    DEFAULT_STOPWORDS,
    DEFAULT_WHITELIST,
    HotWordQueryError,
    current_week_start,
    extract_candidates,
    load_stopwords,
    load_whitelist,
    monday_of,
    parse_week,
    week_bounds,
)


def test_week_math_and_shanghai_boundaries():
    assert monday_of(date(2026, 12, 28)) == date(2026, 12, 28)  # 周一
    assert monday_of(date(2026, 12, 31)) == date(2026, 12, 28)  # 周四
    assert monday_of(date(2027, 1, 3)) == date(2026, 12, 28)    # 周日
    # UTC 仍是周日晚，上海已是周一凌晨 → 属于新的一周（2026-12-28 周）
    assert current_week_start(datetime(2026, 12, 27, 16, 30, tzinfo=timezone.utc)) == date(2026, 12, 28)
    # UTC 周日下午、上海周日深夜 → 仍在 2026-12-21 周
    assert current_week_start(datetime(2026, 12, 27, 15, 30, tzinfo=timezone.utc)) == date(2026, 12, 21)
    start, end = week_bounds(date(2026, 12, 28))
    assert start == datetime(2026, 12, 27, 16, 0, tzinfo=timezone.utc)
    assert end == datetime(2027, 1, 3, 16, 0, tzinfo=timezone.utc)
    # 任意日期归一化到所在周周一
    assert parse_week("2027-01-01") == date(2026, 12, 28)
    assert parse_week("2026-12-28") == date(2026, 12, 28)
    assert parse_week(None) is None and parse_week("") is None
    with pytest.raises(HotWordQueryError):
        parse_week("2026-13-40")
    with pytest.raises(HotWordQueryError):
        parse_week("2026-12-28T00:00:00")


def test_stopwords_and_whitelist_config_loading(tmp_path):
    # 默认集合包含平台互动词，白名单包含赛道领域词
    assert "分享" in DEFAULT_STOPWORDS and "点赞" in DEFAULT_STOPWORDS and "朋友" in load_stopwords()
    assert "老破小" in DEFAULT_WHITELIST and "装修" in load_whitelist()
    # 自定义文件替换/追加后生效
    sw_file = tmp_path / "sw.txt"
    sw_file.write_text("# 注释\n阳台书房\n\n自定义词\n", encoding="utf-8")
    loaded = load_stopwords(path=sw_file)
    assert "阳台书房" in loaded and "自定义词" in loaded and "分享" in loaded
    wl_file = tmp_path / "wl.txt"
    wl_file.write_text("专属白名单\n", encoding="utf-8")
    assert "专属白名单" in load_whitelist(path=wl_file)
    # 调用方额外追加（extra）优先级最高
    assert "临时停用词" in load_stopwords(extra=["临时停用词"])
    assert "临时白名单" in load_whitelist(extra=["临时白名单"])


def test_extract_candidates_jieba_ngrams_hashtags_and_filters():
    stopwords = load_stopwords()
    whitelist = load_whitelist()

    cand = extract_candidates(
        "小户型改造日记 第1期",
        "小户型改造前后对比，记得分享给朋友 https://example.com @某人 #阳台书房",
        ["小户型改造", "2026装修"],
        stopwords=stopwords,
        whitelist=whitelist,
    )
    # 完整话题标签直接成为候选（来源 hashtag）；含数字的话题被过滤
    assert cand["小户型改造"] == {"hashtag", "title", "desc"}
    assert "2026装修" not in cand
    # jieba 词 + 2 元词组：标题「小户型改造日记」→ 小户型改造 / 改造日记 等
    assert {"小户型", "改造", "小户型改造", "改造日记"}.issubset(cand)
    assert "hashtag" not in cand["改造日记"]
    # 文案中 #阳台书房 被识别为话题；URL 与 @用户被清洗
    assert "阳台书房" in cand and "hashtag" in cand["阳台书房"]
    assert all("http" not in w and "@" not in w and "example" not in w for w in cand)
    # 数字、停用词、CTA 词不入候选
    assert all(not any(ch.isdigit() for ch in w) for w in cand)
    assert "分享" not in cand and "朋友" not in cand and "记得" not in cand and "第" not in cand
    # 长度在 2–20 之间
    assert all(2 <= len(w) <= 20 for w in cand)


def test_extract_candidates_whitelist_overrides_stopwords():
    # 「阳台书房」是纯标题/文案 n-gram，来源只有 title/desc（非话题）
    base = extract_candidates("阳台书房改造灵感", "把阳台书房利用起来", [], stopwords=load_stopwords(), whitelist=load_whitelist())
    assert base["阳台书房"] == {"title", "desc"}
    # 加入停用词后不再出现
    stopped = extract_candidates(
        "阳台书房改造灵感", "把阳台书房利用起来", [],
        stopwords=load_stopwords(extra=["阳台书房"]), whitelist=load_whitelist(),
    )
    assert "阳台书房" not in stopped
    # 白名单可覆盖停用词与边界字过滤
    overridden = extract_candidates(
        "阳台书房改造灵感", "", [],
        stopwords=load_stopwords(extra=["阳台书房"]), whitelist=load_whitelist(extra=["阳台书房"]),
    )
    assert "阳台书房" in overridden
    # 白名单词加入 jieba 词典：老破小不被切成「老破 / 小」
    tricky = extract_candidates("老破小改造前后对比", "", [], stopwords=load_stopwords(), whitelist=load_whitelist())
    assert "老破小" in tricky and "老破" not in tricky


def test_job_catalog_includes_hot_words():
    assert queue.JOB_TARGET_TYPES[queue.JOB_HOT_WORDS] == "all"
    assert set(queue.JOB_PRIORITIES) == set(queue.JOB_TARGET_TYPES)
    assert queue.JOB_PRIORITIES[queue.JOB_HOT_WORDS] == 8
    queue.validate_enqueue_args(
        job_type=queue.JOB_HOT_WORDS, target_type="all", target_id="*", priority=8, max_attempts=3
    )
    assert hot_words.HOT_WORD_MIN_MENTIONS == 2 and hot_words.HOT_WORD_SAMPLE_LIMIT == 10
