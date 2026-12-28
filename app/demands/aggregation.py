"""跨作品/赛道级评论需求聚合（P1-F3）。

- 实时读取窗口内 `comment_demands`（JOIN comments/works/accounts，可按账号 track_id 过滤）；
- 同一 `demand_type` 内按字符二元组 Jaccard ≥ 0.45 或互为子串簇化；
- 输出需求榜（label / mention_count / work_count / Top5 作品 / Top5 样本评论 / 近 8 周趋势）；
- 周趋势按 ISO 周（Asia/Shanghai 周一）分桶；转灵感复用评论来源 `create_inspiration`。
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.comments.service import DEMAND_TYPE_LABELS
from app.inspirations.service import (
    ALLOWED_INSIGHT_TYPES,
    InspirationSourceNotFound,
    InspirationValidationError,
    create_inspiration,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")
JACCARD_THRESHOLD = 0.45
TREND_WEEKS = 8
MAX_DAYS = 180
MAX_LIMIT = 100
MAX_WEEKS = 26
MIN_WEEKS = 1
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
# 需求句里的常见客气/量词填充词：去掉后再做子串/二元组比较，避免「求一份装修预算表」与「求详细装修预算表」被误判为不同簇
_FILLER_PATTERN = re.compile(r"(求|想要|希望|请问|求问|有没有|能不能|可不可以|麻烦|出一期|出个|一份|一个)")
_SAMPLE_LIMIT = 5
_WORK_LIMIT = 5


class DemandValidationError(ValueError):
    """需求聚合参数不合法（API 层转换为 400）。"""


def normalize_text(text: str) -> str:
    """NFKC 归一 + 小写 + 仅保留字母/数字/汉字（去标点与空白）+ 去常见填充词。"""
    normalized = unicodedata.normalize("NFKC", text or "").lower()
    compact = "".join(ch for ch in normalized if ch.isalnum())
    return _FILLER_PATTERN.sub("", compact)


def bigrams(text: str) -> set[str]:
    if len(text) < 2:
        return {text} if text else set()
    return {text[i : i + 2] for i in range(len(text) - 1)}


def is_similar(left: str, right: str) -> bool:
    """两段归一化文本是否相似：互为子串，或字符二元组 Jaccard ≥ 0.45。"""
    if not left or not right:
        return False
    if left in right or right in left:
        return True
    a, b = bigrams(left), bigrams(right)
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= JACCARD_THRESHOLD


def _ensure_utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _week_start_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _local_date(value: Any, *, fallback: datetime) -> date:
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(SHANGHAI).date()
    if isinstance(value, date):
        return value
    return fallback.astimezone(SHANGHAI).date()


def _normalize_track_id(track_id: Any) -> str | None:
    if track_id is None or track_id == "":
        return None
    raw = str(track_id).strip()
    if not _UUID_RE.match(raw):
        raise DemandValidationError(f"track_id 不是合法 UUID：{track_id!r}")
    return str(uuid.UUID(raw))


def _validate_days(days: int) -> int:
    if not isinstance(days, int) or isinstance(days, bool) or not (1 <= days <= MAX_DAYS):
        raise DemandValidationError(f"days 需在 1–{MAX_DAYS} 之间")
    return days


def _validate_limit(limit: int) -> int:
    if not isinstance(limit, int) or isinstance(limit, bool) or not (1 <= limit <= MAX_LIMIT):
        raise DemandValidationError(f"limit 需在 1–{MAX_LIMIT} 之间")
    return limit


def _fetch_rows(
    conn: Any,
    *,
    track_id: str | None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[dict[str, Any]]:
    conditions: list[str] = []
    params: list[Any] = []
    if track_id:
        conditions.append("a.track_id = %s")
        params.append(track_id)
    if start is not None:
        conditions.append("COALESCE(c.publish_time, d.created_at) >= %s")
        params.append(start)
    if end is not None:
        conditions.append("COALESCE(c.publish_time, d.created_at) <= %s")
        params.append(end)
    where_sql = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    rows = conn.execute(
        f"""
        SELECT d.id::text, d.work_id::text, d.demand_text, d.demand_type, d.mention_count,
               d.representative_comment_id::text, d.comment_ids::text[],
               c.content, c.digg_count, c.publish_time, d.created_at,
               w.title, w.platform_work_id, w.account_id::text
        FROM comment_demands d
        LEFT JOIN comments c ON c.id = d.representative_comment_id
        LEFT JOIN works w ON w.id = d.work_id
        LEFT JOIN accounts a ON a.id = w.account_id
        {where_sql}
        ORDER BY d.demand_type ASC, COALESCE(c.digg_count, 0) DESC, d.mention_count DESC, d.id ASC
        """,
        params,
    ).fetchall()
    keys = (
        "demand_id", "work_id", "demand_text", "demand_type", "mention_count",
        "comment_id", "comment_ids", "content", "digg_count", "publish_time", "created_at",
        "work_title", "platform_work_id", "account_id",
    )
    result: list[dict[str, Any]] = []
    for row in rows:
        item = dict(zip(keys, row))
        item["mention_count"] = int(item["mention_count"] or 1)
        item["digg_count"] = int(item["digg_count"] or 0)
        item["comment_ids"] = [str(cid) for cid in (item["comment_ids"] or [])]
        result.append(item)
    return result


def _build_cluster(rows: list[dict[str, Any]], week_starts: list[date], now: datetime) -> dict[str, Any]:
    demand_type = rows[0]["demand_type"]
    label = rows[0]["demand_text"]
    mention_total = sum(row["mention_count"] for row in rows)

    works_map: dict[str, dict[str, Any]] = {}
    sample_comment_ids: list[str] = []
    sample_comments: list[dict[str, Any]] = []
    week_mentions: dict[date, int] = {week: 0 for week in week_starts}

    for row in rows:
        work_id = row["work_id"]
        if work_id:
            entry = works_map.get(work_id)
            if entry is None:
                entry = {
                    "work_id": work_id,
                    "title": row["work_title"] or row["platform_work_id"] or "未命名作品",
                    "platform_work_id": row["platform_work_id"],
                    "mention_count": 0,
                }
                works_map[work_id] = entry
            entry["mention_count"] += row["mention_count"]

        candidates = []
        if row["comment_id"]:
            candidates.append(row["comment_id"])
        candidates.extend(row["comment_ids"])
        for cid in candidates:
            if cid not in sample_comment_ids:
                sample_comment_ids.append(cid)
        if row["comment_id"] and all(c["comment_id"] != row["comment_id"] for c in sample_comments):
            sample_comments.append({
                "comment_id": row["comment_id"],
                "content": row["content"],
                "digg_count": row["digg_count"],
            })

        event_local = _local_date(row["publish_time"] or row["created_at"], fallback=now)
        bucket = _week_start_of(event_local)
        if bucket in week_mentions:
            week_mentions[bucket] += row["mention_count"]

    works = sorted(works_map.values(), key=lambda item: (-item["mention_count"], item["work_id"]))[:_WORK_LIMIT]
    return {
        "label": label,
        "demand_type": demand_type,
        "demand_type_label": DEMAND_TYPE_LABELS.get(demand_type, demand_type),
        "mention_count": mention_total,
        "work_count": len(works_map),
        "works": works,
        "sample_comment_ids": sample_comment_ids[:_SAMPLE_LIMIT],
        "sample_comments": sample_comments[:_SAMPLE_LIMIT],
        "weekly_trend": [{"week_start": week.isoformat(), "mentions": week_mentions[week]} for week in week_starts],
    }


def aggregate_demands(
    conn: Any,
    *,
    track_id: str | None = None,
    days: int = 30,
    now: datetime | None = None,
    limit: int = 20,
    min_mentions: int = 1,
) -> dict[str, Any]:
    """跨作品需求聚合榜；返回 {clusters, totals, generated_at, filters}。"""
    days = _validate_days(days)
    limit = _validate_limit(limit)
    normalized_track = _normalize_track_id(track_id)
    current = _ensure_utc(now)
    start = current - timedelta(days=days)

    rows = _fetch_rows(conn, track_id=normalized_track, start=start, end=current)

    today_local = current.astimezone(SHANGHAI).date()
    current_week = _week_start_of(today_local)
    week_starts = [current_week - timedelta(weeks=offset) for offset in range(TREND_WEEKS - 1, -1, -1)]

    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(row["demand_type"], []).append(row)

    clusters: list[dict[str, Any]] = []
    for demand_type in sorted(grouped):
        buckets: list[dict[str, Any]] = []
        for row in grouped[demand_type]:
            normalized = normalize_text(row["demand_text"])
            matched = None
            for bucket in buckets:
                if is_similar(normalized, bucket["_norm"]):
                    matched = bucket
                    break
            if matched is None:
                buckets.append({"_norm": normalized, "rows": [row]})
            else:
                matched["rows"].append(row)
        for bucket in buckets:
            cluster = _build_cluster(bucket["rows"], week_starts, current)
            if cluster["mention_count"] >= max(1, int(min_mentions)):
                clusters.append(cluster)

    clusters.sort(key=lambda item: (-item["mention_count"], -item["work_count"], item["label"]))
    work_ids = {row["work_id"] for row in rows if row["work_id"]}
    return {
        "clusters": clusters[:limit],
        "totals": {
            "demands": len(rows),
            "works": len(work_ids),
            "clusters": len(clusters[:limit]),
            "days": days,
        },
        "generated_at": current.isoformat(),
        "filters": {"track_id": normalized_track, "days": days, "limit": limit, "min_mentions": int(min_mentions)},
    }


def demand_trend(
    conn: Any,
    *,
    track_id: str | None = None,
    weeks: int = TREND_WEEKS,
    now: datetime | None = None,
) -> dict[str, Any]:
    """近 N 周需求总量与按需求类型分布（ISO 周，Asia/Shanghai 周一，升序，空周补 0）。"""
    if not isinstance(weeks, int) or isinstance(weeks, bool) or not (MIN_WEEKS <= weeks <= MAX_WEEKS):
        raise DemandValidationError(f"weeks 需在 {MIN_WEEKS}–{MAX_WEEKS} 之间")
    normalized_track = _normalize_track_id(track_id)
    current = _ensure_utc(now)
    today_local = current.astimezone(SHANGHAI).date()
    current_week = _week_start_of(today_local)
    week_starts = [current_week - timedelta(weeks=offset) for offset in range(weeks - 1, -1, -1)]
    window_start_local = datetime.combine(week_starts[0], datetime.min.time(), tzinfo=SHANGHAI)
    window_start = window_start_local.astimezone(timezone.utc)

    rows = _fetch_rows(conn, track_id=normalized_track, start=window_start, end=current)
    buckets: dict[date, dict[str, Any]] = {}
    for week in week_starts:
        buckets[week] = {
            "week_start": week.isoformat(),
            "total": 0,
            "by_type": {key: 0 for key in DEMAND_TYPE_LABELS},
        }
    for row in rows:
        event_local = _local_date(row["publish_time"] or row["created_at"], fallback=current)
        bucket = buckets.get(_week_start_of(event_local))
        if bucket is None:
            continue
        bucket["total"] += row["mention_count"]
        demand_type = row["demand_type"]
        bucket["by_type"][demand_type] = bucket["by_type"].get(demand_type, 0) + row["mention_count"]

    return {
        "weeks": [buckets[week] for week in week_starts],
        "filters": {"track_id": normalized_track, "weeks": weeks},
        "generated_at": current.isoformat(),
    }


def demands_to_inspiration(
    conn: Any,
    *,
    comment_id: str | None = None,
    demand_text: str | None = None,
    track_id: str | None = None,
    insight_type: str | None = None,
) -> dict[str, Any]:
    """把聚合需求簇转为评论来源灵感卡（复用评论来源创建链路，重复提交幂等）。"""
    resolved_insight = insight_type or "demand"
    if resolved_insight not in ALLOWED_INSIGHT_TYPES:
        raise DemandValidationError(f"不支持的 insight_type：{resolved_insight!r}")
    normalized_track = _normalize_track_id(track_id)

    text = (demand_text or "").strip() or None
    if text is not None and len(text) > 2000:
        raise DemandValidationError("demand_text 不能超过 2000 个字符")

    resolved_comment = (comment_id or "").strip() or None
    demand_type: str | None = None
    if resolved_comment is not None:
        if not _UUID_RE.match(resolved_comment):
            raise DemandValidationError(f"comment_id 不是合法 UUID：{comment_id!r}")
        resolved_comment = str(uuid.UUID(resolved_comment))
        row = conn.execute(
            """
            SELECT demand_type FROM comment_demands
            WHERE representative_comment_id = %s OR %s = ANY(comment_ids)
            ORDER BY created_at DESC LIMIT 1
            """,
            (resolved_comment, resolved_comment),
        ).fetchone()
        if row is not None:
            demand_type = row[0]
    elif text is not None:
        row = conn.execute(
            """
            SELECT COALESCE(representative_comment_id, comment_ids[1])::text, demand_type
            FROM comment_demands
            WHERE demand_text = %s AND COALESCE(representative_comment_id, comment_ids[1]) IS NOT NULL
            ORDER BY created_at DESC LIMIT 1
            """,
            (text,),
        ).fetchone()
        if row is None:
            raise DemandValidationError("未找到与该 demand_text 对应的评论，请同时提供 comment_id")
        resolved_comment, demand_type = row[0], row[1]
    else:
        raise DemandValidationError("comment_id 与 demand_text 至少提供一个")

    tags = ["赛道需求"]
    if demand_type:
        tags.append(DEMAND_TYPE_LABELS.get(demand_type, demand_type))
    try:
        card = create_inspiration(
            conn,
            source_type="comment",
            source_id=resolved_comment,
            excerpt=text,
            insight_type=resolved_insight,
            track_id=normalized_track,
            tags=tags,
            dedupe=True,
        )
    except InspirationSourceNotFound as exc:
        raise LookupError(str(exc)) from None
    except InspirationValidationError as exc:
        raise DemandValidationError(str(exc)) from None
    return {"inspiration": card, "created": bool(card.get("created"))}


__all__ = [
    "DemandValidationError",
    "JACCARD_THRESHOLD",
    "aggregate_demands",
    "bigrams",
    "demand_trend",
    "demands_to_inspiration",
    "is_similar",
    "normalize_text",
]