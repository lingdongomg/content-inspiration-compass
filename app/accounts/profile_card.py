"""账号画像卡聚合（T2-F5）：基础信息 + 粉丝走势 + 更新频率 + 近 30 天爆款率 + 内容形式分布
+ 发布时段分布 + 高频热词 + 最近 20 条作品。

口径约定（与 T2-F3 标签 / T2-F4 智能分组保持一致，避免同名指标出现分歧）：
- 近 30 天窗口：[now - 30 天, now]；
- 周均更新 = 近 30 天作品数 × 7 / 30，分层沿用 `frequency_tag_for`；
- 爆款率 = 爆款作品数 / 有指标作品数，样本 < BURST_MIN_SAMPLE（5）时为 NULL（不足不下结论）；
- 爆款判定：is_viral OR viral_index >= 90；
- 发布时段：按 Asia/Shanghai 时区统计小时（0–23）与「周一..周日 × 小时」矩阵；
- 高频热词：话题标签（#话题）在至少 1 条作品中出现即计入且权重 ×3；标题/文案中文 2–4 字 n-gram
  与英文数字词需在至少 2 条作品中重复出现才计入（过滤停用词与纯数字）。
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from app.accounts import service as accounts_service
from app.accounts.snapshots import SHANGHAI_TZ, TREND_DAYS, get_follower_trend
from app.jobs.queue import ensure_utc
from app.metrics.thresholds import (
    BURST_MIN_SAMPLE,
    BURST_WINDOW_DAYS,
    WORK_METRICS_COMPUTED_SQL,
    WORK_VIRAL_SQL,
)
from app.tags.service import burst_tag_for, frequency_tag_for

WORK_TYPE_LABELS = {"video": "视频", "image": "图文", "other": "其他"}
TOP_WORDS_LIMIT = 15
_HASHTAG_RE = re.compile(r"#[^\s#]+")
_HAN_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_ASCII_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9]{1,}")
_TOPIC_STRIP = " \t\r\n#，。！？、,.!?:：;；\"'“”‘’（）()【】[]"

_STOPWORDS = {
    "我们", "你们", "他们", "她们", "它们", "自己", "这个", "那个", "这些", "那些", "什么", "怎么",
    "为什么", "可以", "不是", "没有", "还是", "然后", "但是", "因为", "所以", "如果", "已经", "现在",
    "今天", "大家", "一个", "一些", "各种", "以及", "或者", "不过", "其实", "真的", "非常", "特别",
    "比较", "时候", "这样", "那样", "这样", "如何", "多少", "哪里", "哪个", "起来", "出来", "一下",
    "一起", "知道", "觉得", "喜欢", "分享", "视频", "作品", "关注", "点赞", "评论", "收藏", "抖音",
    "我们", "的是", "了的", "是一", "这是", "就是", "还有", "只有", "所有", "很多", "更多", "很多",
}
_STOP_EDGE_CHARS = set("的了是在我你他她它这那有和与就都也很吗呢啊吧呀着过把被让给对从到而但却还又再最更哪谁个么")


def _strip_form_prefix(name: str) -> str:
    return name.split("·", 1)[1] if "·" in name else name


def _empty_frequency(posts_30d: int, weekly_posts: float, last_publish: Any) -> dict[str, Any]:
    tag = frequency_tag_for(weekly_posts)
    return {
        "window_days": 30,
        "posts_30d": posts_30d,
        "weekly_posts": round(weekly_posts, 2),
        "tag": tag,
        "label": _strip_form_prefix(tag),
        "last_publish_at": last_publish,
    }


def _empty_burst(sample: int, viral: int, rate: float | None) -> dict[str, Any]:
    tag = burst_tag_for(rate, sample)
    return {
        "window_days": 30,
        "sample": sample,
        "viral": viral,
        "rate": round(rate, 4) if rate is not None else None,
        "rate_percent": round(rate * 100, 1) if rate is not None else None,
        "tag": tag,
        "label": _strip_form_prefix(tag) if tag else None,
        "insufficient_sample": sample < BURST_MIN_SAMPLE,
    }


def _metrics_30d(conn: Any, account_id: str, current: datetime) -> tuple[int, int, int, Any]:
    since = current - timedelta(days=BURST_WINDOW_DAYS)
    row = conn.execute(
        f"""
        SELECT
            count(*) FILTER (
                WHERE publish_time IS NOT NULL AND publish_time >= %s AND publish_time <= %s
            ) AS posts_30d,
            count(*) FILTER (
                WHERE publish_time IS NOT NULL AND publish_time >= %s AND publish_time <= %s
                  AND ({WORK_METRICS_COMPUTED_SQL})
            ) AS sample_30d,
            count(*) FILTER (
                WHERE publish_time IS NOT NULL AND publish_time >= %s AND publish_time <= %s
                  AND ({WORK_VIRAL_SQL})
            ) AS viral_30d,
            max(publish_time) AS last_publish_at
        FROM works
        WHERE account_id = %s
        """,
        (since, current, since, current, since, current, account_id),
    ).fetchone()
    return int(row[0] or 0), int(row[1] or 0), int(row[2] or 0), row[3]


def _content_forms(conn: Any, account_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT tg.name, at.source, at.confirmed, at.confidence
        FROM account_tags at
        JOIN tags tg ON tg.id = at.tag_id
        WHERE at.account_id = %s AND tg.category = '内容形式'
        ORDER BY at.confirmed DESC, tg.sort ASC, tg.name ASC
        """,
        (account_id,),
    ).fetchall()
    confirmed_count = sum(1 for row in rows if row[2])
    items: list[dict[str, Any]] = []
    for name, source, confirmed, confidence in rows:
        items.append(
            {
                "form": _strip_form_prefix(str(name)),
                "confirmed": bool(confirmed),
                "source": str(source),
                "confidence": float(confidence) if confidence is not None else None,
                "ratio": round(1.0 / confirmed_count, 4) if confirmed and confirmed_count else 0.0,
            }
        )
    return items


def _work_types(conn: Any, account_id: str) -> tuple[list[dict[str, Any]], int]:
    rows = conn.execute(
        """
        SELECT work_type, count(*)::int
        FROM works
        WHERE account_id = %s
        GROUP BY work_type
        ORDER BY count(*) DESC, work_type ASC
        """,
        (account_id,),
    ).fetchall()
    total = sum(int(row[1]) for row in rows)
    items = [
        {
            "work_type": str(work_type),
            "label": WORK_TYPE_LABELS.get(str(work_type), str(work_type)),
            "count": int(count),
            "ratio": round(int(count) / total, 4) if total else 0.0,
        }
        for work_type, count in rows
    ]
    return items, total


def _publish_hours(conn: Any, account_id: str) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT publish_time FROM works WHERE account_id = %s AND publish_time IS NOT NULL",
        (account_id,),
    ).fetchall()
    hours = [0] * 24
    matrix = [[0] * 24 for _ in range(7)]  # 周一..周日 × 小时
    basis = 0
    for (publish_time,) in rows:
        local = publish_time.astimezone(SHANGHAI_TZ)
        hour = local.hour
        weekday = local.isoweekday() - 1
        hours[hour] += 1
        matrix[weekday][hour] += 1
        basis += 1
    peak_hour: int | None = None
    peak_count = 0
    if basis:
        peak_hour = max(range(24), key=lambda h: (hours[h], -h))
        peak_count = hours[peak_hour]
    return {
        "basis_works": basis,
        "hours": hours,
        "by_weekday_hour": matrix,
        "weekday_labels": ["周一", "周二", "周三", "周四", "周五", "周六", "周日"],
        "peak_hour": peak_hour,
        "peak_count": peak_count,
    }


def _clean_topic(raw: str) -> str:
    return raw.strip(_TOPIC_STRIP).strip().lower()


def _extract_words(title: str | None, description: str | None, hashtags: list[str] | None) -> tuple[set[str], set[str]]:
    """从一条作品抽取（话题标签集合, 正文/标题词集合）。"""
    topics: set[str] = set()
    for tag in hashtags or []:
        cleaned = _clean_topic(str(tag))
        if 1 < len(cleaned) <= 30:
            topics.add(cleaned)
    text_parts = [title or "", description or ""]
    for part in text_parts:
        for match in _HASHTAG_RE.findall(part):
            cleaned = _clean_topic(match)
            if 1 < len(cleaned) <= 30:
                topics.add(cleaned)
    text = _HASHTAG_RE.sub(" ", " ".join(text_parts))
    words: set[str] = set()
    for run in _HAN_RUN_RE.findall(text):
        length = len(run)
        for size in (2, 3, 4):
            for start in range(0, length - size + 1):
                gram = run[start : start + size]
                if gram in _STOPWORDS:
                    continue
                if len(set(gram)) == 1:
                    continue
                if gram[0] in _STOP_EDGE_CHARS or gram[-1] in _STOP_EDGE_CHARS:
                    continue
                words.add(gram)
    for token in _ASCII_WORD_RE.findall(text):
        lowered = token.lower()
        if lowered not in _STOPWORDS:
            words.add(lowered)
    return topics, words


def _top_words(conn: Any, account_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT title, description, hashtags FROM works WHERE account_id = %s",
        (account_id,),
    ).fetchall()
    hashtag_df: Counter[str] = Counter()
    text_df: Counter[str] = Counter()
    combined_df: Counter[str] = Counter()
    works_count = 0
    for title, description, hashtags in rows:
        works_count += 1
        topics, words = _extract_words(title, description, list(hashtags or []))
        for word in topics:
            hashtag_df[word] += 1
        for word in words:
            text_df[word] += 1
        for word in topics | words:
            combined_df[word] += 1
    items: list[dict[str, Any]] = []
    for word, count in combined_df.items():
        hashtag_count = hashtag_df.get(word, 0)
        # 正文词需要至少 2 条作品重复出现；话题标签出现 1 次即保留
        if hashtag_count == 0 and count < 2:
            continue
        score = hashtag_count * 3 + text_df.get(word, 0)
        items.append(
            {
                "word": word,
                "count": count,
                "score": score,
                "kind": "hashtag" if hashtag_count > 0 else "keyword",
            }
        )
    items.sort(key=lambda item: (-item["score"], -item["count"], item["word"]))
    return items[:TOP_WORDS_LIMIT]


def _recent_works(conn: Any, account_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT platform_work_id, title, cover_url, share_url, publish_time, work_type, duration_sec,
               digg, comment_count, collect_count, share_count, hashtags
        FROM works
        WHERE account_id = %s
        ORDER BY publish_time DESC NULLS LAST, first_seen_at DESC, platform_work_id DESC
        LIMIT 20
        """,
        (account_id,),
    ).fetchall()
    return [
        {
            "work_id": row[0],
            "title": row[1],
            "cover_url": row[2],
            "web_url": row[3],
            "publish_time": row[4],
            "work_type": row[5],
            "duration_sec": row[6],
            "hashtags": list(row[11] or []),
            "stats": {
                "digg": int(row[7] or 0),
                "comment": int(row[8] or 0),
                "collect": int(row[9] or 0),
                "share": int(row[10] or 0),
            },
        }
        for row in rows
    ]


def get_profile_card(
    conn: Any,
    account_id: str,
    *,
    days: int = 30,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """聚合账号画像卡数据；账号不存在返回 None。days 仅支持 7/30/90。"""
    if days not in TREND_DAYS:
        raise ValueError(f"days must be one of {TREND_DAYS}")
    account = accounts_service.get_account_summary(conn, account_id)
    if account is None:
        return None
    current = ensure_utc(now)
    posts_30d, sample_30d, viral_30d, last_publish = _metrics_30d(conn, account_id, current)
    weekly_posts = posts_30d * 7.0 / 30.0
    rate = (viral_30d / sample_30d) if sample_30d >= BURST_MIN_SAMPLE else None
    work_types, _ = _work_types(conn, account_id)
    return {
        "account": account,
        "generated_at": current,
        "trend": get_follower_trend(conn, account_id, days=days, now=current),
        "update_frequency": _empty_frequency(posts_30d, weekly_posts, last_publish),
        "burst": _empty_burst(sample_30d, viral_30d, rate),
        "content_forms": _content_forms(conn, account_id),
        "work_types": work_types,
        "publish_hours": _publish_hours(conn, account_id),
        "top_words": _top_words(conn, account_id),
        "recent_works": _recent_works(conn, account_id),
    }
