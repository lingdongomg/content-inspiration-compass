"""P1-F4 周报与推送服务。

- 周口径：Asia/Shanghai 周一 00:00 至下周一 00:00；
- 周报持久化到 weekly_reports（week_start 唯一），重复生成幂等更新 payload/summary；
- payload 五段：hot_words / rising_works / demands / topics / keyword_hits；
- 推送：飞书（text）/ 企业微信（markdown）Webhook；未配置 skipped、失败 failed 且不影响其他渠道。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Callable, Mapping
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from app.demands.aggregation import aggregate_demands
from app.trends.boards import get_trend_board

TZ = ZoneInfo("Asia/Shanghai")
REPORT_CHANNELS = ("feishu", "wecom")
ENV_KEYS = {"feishu": "REPORT_FEISHU_WEBHOOK", "wecom": "REPORT_WECOM_WEBHOOK"}
SUMMARY_MAX_CHARS = 1500
DETAIL_MAX_CHARS = 200

#: opener(url, payload, timeout) -> (status_code, body_text)
Opener = Callable[[str, dict[str, Any], float], tuple[int, str]]


class ReportValidationError(ValueError):
    """请求参数非法（日期格式/渠道名）。"""


class ReportNotFound(LookupError):
    """指定周周报不存在。"""


def ensure_utc(value: datetime | None = None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def local_today(now: datetime | None = None) -> date:
    return ensure_utc(now).astimezone(TZ).date()


def week_bounds(day: date) -> tuple[date, date]:
    """返回 day 所在周的 (周一, 周日)。"""
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


def parse_week_start(value: Any, *, now: datetime | None = None) -> date:
    """把任意日期归一化到所在周周一；None/空串表示上一自然周。"""
    if value is None or value == "":
        today = local_today(now)
        this_monday = today - timedelta(days=today.weekday())
        return this_monday - timedelta(days=7)
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return week_bounds(value)[0]
    if isinstance(value, str):
        raw = value.strip()
        try:
            parsed = date.fromisoformat(raw)
        except ValueError:
            raise ReportValidationError(f"week_start 需为 YYYY-MM-DD 日期：{value!r}") from None
        return week_bounds(parsed)[0]
    raise ReportValidationError("week_start 需为 YYYY-MM-DD 日期")


def _local_window_utc(week_start: date) -> tuple[datetime, datetime]:
    start_local = datetime.combine(week_start, dtime(0, 0), tzinfo=TZ)
    end_local = datetime.combine(week_start + timedelta(days=7), dtime(0, 0), tzinfo=TZ)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _fetch_hot_words(conn: Any, week_start: date, limit: int = 10) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT word, mentions, growth, is_new, track_id::text
        FROM hot_words
        WHERE stat_week = %s
        ORDER BY mentions DESC, growth DESC NULLS LAST, word ASC
        """,
        (week_start,),
    ).fetchall()
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for word, mentions, growth, is_new, track_id in rows:
        if word in seen:
            continue
        seen.add(word)
        result.append(
            {
                "word": word,
                "mentions": int(mentions or 0),
                "growth": float(growth) if growth is not None else None,
                "is_new": bool(is_new),
                "track_id": track_id,
            }
        )
        if len(result) >= limit:
            break
    return result


def _fetch_rising_works(conn: Any, week_end_exclusive_utc: datetime, limit: int = 10) -> list[dict[str, Any]]:
    board = get_trend_board(conn, "rising", limit=limit, now=week_end_exclusive_utc)
    works: list[dict[str, Any]] = []
    for item in board.get("items", []):
        work = item.get("work") or {}
        author = work.get("author") or {}
        works.append(
            {
                "work_id": work.get("id"),
                "rank": item.get("rank"),
                "title": work.get("title"),
                "platform": work.get("platform"),
                "platform_work_id": work.get("platform_work_id"),
                "account_nickname": author.get("nickname"),
                "digg": work.get("digg"),
                "engagement": work.get("engagement"),
                "rising_score": work.get("rising_score"),
                "viral_index": work.get("viral_index"),
            }
        )
    return works


def _fetch_demands(conn: Any, week_end_exclusive_utc: datetime, limit: int = 10) -> list[dict[str, Any]]:
    result = aggregate_demands(conn, track_id=None, days=7, now=week_end_exclusive_utc, limit=limit)
    clusters: list[dict[str, Any]] = []
    for cluster in result.get("clusters", [])[:limit]:
        clusters.append(
            {
                "label": cluster.get("label"),
                "demand_type": cluster.get("demand_type"),
                "demand_type_label": cluster.get("demand_type_label"),
                "mention_count": cluster.get("mention_count"),
                "work_count": cluster.get("work_count"),
            }
        )
    return clusters


def _fetch_topics(conn: Any, start_utc: datetime, end_utc: datetime) -> dict[str, Any]:
    created_rows = conn.execute(
        """
        SELECT status, count(*) FROM topics
        WHERE created_at >= %s AND created_at < %s
        GROUP BY status
        """,
        (start_utc, end_utc),
    ).fetchall()
    status_counts = {str(status): int(count) for status, count in created_rows}
    created_count = sum(status_counts.values())

    published_rows = conn.execute(
        """
        SELECT t.id::text, t.title_candidates, t.published_at, m.title
        FROM topics t
        LEFT JOIN my_works m ON m.id = COALESCE(
            t.my_work_id,
            (SELECT tm.my_work_id FROM topic_my_works tm WHERE tm.topic_id = t.id ORDER BY tm.created_at ASC LIMIT 1)
        )
        WHERE t.published_at >= %s AND t.published_at < %s
        ORDER BY t.published_at ASC, t.id ASC
        """,
        (start_utc, end_utc),
    ).fetchall()
    published: list[dict[str, Any]] = []
    for topic_id, title_candidates, published_at, my_work_title in published_rows:
        titles = list(title_candidates or [])
        published.append(
            {
                "id": topic_id,
                "title": titles[0] if titles else "未命名选题",
                "published_at": _iso(published_at),
                "my_work_title": my_work_title,
            }
        )
    return {
        "created_count": created_count,
        "published_count": len(published),
        "status_counts": status_counts,
        "published": published,
    }


def _fetch_keyword_hits(conn: Any, start_utc: datetime, end_utc: datetime, limit: int = 10) -> list[dict[str, Any]]:
    """本周热榜条目命中的赛道关键词计数 Top N；无数据/结构不匹配时优雅返回空。"""
    try:
        rows = conn.execute(
            """
            SELECT matched_keyword, count(*) AS hits
            FROM hot_items
            WHERE matched_keyword IS NOT NULL AND matched_keyword <> ''
              AND snapshot_at >= %s AND snapshot_at < %s
            GROUP BY matched_keyword
            ORDER BY hits DESC, matched_keyword ASC
            LIMIT %s
            """,
            (start_utc, end_utc, limit),
        ).fetchall()
    except Exception:  # noqa: BLE001 - 兼容缺表/字段差异
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        return []
    return [{"keyword": keyword, "hits": int(hits)} for keyword, hits in rows]


def build_summary(
    week_start: date,
    week_end: date,
    payload: dict[str, Any],
    *,
    max_chars: int = SUMMARY_MAX_CHARS,
) -> str:
    lines = [f"灵感罗盘周报 {week_start.isoformat()} ~ {week_end.isoformat()}"]

    hot_words = payload.get("hot_words") or []
    if hot_words:
        parts = []
        for item in hot_words[:5]:
            suffix = "（新）" if item.get("is_new") else ""
            parts.append(f"{item.get('word')}×{item.get('mentions')}{suffix}")
        lines.append("【热词】" + "、".join(parts))
    else:
        lines.append("【热词】本周暂无热词数据")

    rising = payload.get("rising_works") or []
    if rising:
        parts = [f"{item.get('title') or '未命名作品'}（起飞指数 {item.get('rising_score')}）" for item in rising[:5]]
        lines.append("【起飞榜】" + "；".join(parts))
    else:
        lines.append("【起飞榜】本周暂无起飞作品")

    demands = payload.get("demands") or []
    if demands:
        parts = [
            f"{item.get('label')}（{item.get('demand_type_label') or item.get('demand_type')}，提及 {item.get('mention_count')} 次 / {item.get('work_count')} 个作品）"
            for item in demands[:5]
        ]
        lines.append("【评论需求】" + "；".join(parts))
    else:
        lines.append("【评论需求】本周暂无聚合需求")

    topics = payload.get("topics") or {}
    lines.append(
        f"【选题进展】新增 {topics.get('created_count', 0)} 篇，发布 {topics.get('published_count', 0)} 篇"
    )

    hits = payload.get("keyword_hits") or []
    if hits:
        lines.append("【关键词命中】" + "、".join(f"{item.get('keyword')}×{item.get('hits')}" for item in hits[:5]))
    else:
        lines.append("【关键词命中】本周暂无热榜关键词命中")

    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max_chars - 1] + "…"
    return text


def _row_to_report(row: tuple[Any, ...]) -> dict[str, Any]:
    (
        report_id,
        week_start,
        week_end,
        status,
        payload,
        summary,
        deliveries,
        created_at,
        updated_at,
    ) = row
    return {
        "id": str(report_id),
        "week_start": _iso(week_start),
        "week_end": _iso(week_end),
        "status": status,
        "payload": payload or {},
        "summary": summary or "",
        "deliveries": deliveries or [],
        "created_at": _iso(created_at),
        "updated_at": _iso(updated_at),
    }


_REPORT_COLUMNS = (
    "id, week_start, week_end, status, payload, summary, deliveries, created_at, updated_at"
)


def get_weekly_report(conn: Any, week_start: Any) -> dict[str, Any] | None:
    monday = parse_week_start(week_start)
    row = conn.execute(
        f"SELECT {_REPORT_COLUMNS} FROM weekly_reports WHERE week_start = %s",
        (monday,),
    ).fetchone()
    return _row_to_report(row) if row else None


def list_weekly_reports(conn: Any, *, limit: int = 52) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"SELECT {_REPORT_COLUMNS} FROM weekly_reports ORDER BY week_start DESC LIMIT %s",
        (max(1, min(int(limit), 200)),),
    ).fetchall()
    items: list[dict[str, Any]] = []
    for row in rows:
        report = _row_to_report(row)
        deliveries = report["deliveries"]
        report["last_delivery"] = deliveries[-1] if deliveries else None
        items.append(report)
    return items


def generate_weekly_report(
    conn: Any,
    *,
    week_start: Any = None,
    now: datetime | None = None,
) -> tuple[dict[str, Any], bool]:
    """生成（或幂等更新）指定周周报；返回 (report, created)。"""
    monday = parse_week_start(week_start, now=now)
    _, sunday = week_bounds(monday)
    start_utc, end_utc = _local_window_utc(monday)

    payload = {
        "hot_words": _fetch_hot_words(conn, monday, limit=10),
        "rising_works": _fetch_rising_works(conn, end_utc, limit=10),
        "demands": _fetch_demands(conn, end_utc, limit=10),
        "topics": _fetch_topics(conn, start_utc, end_utc),
        "keyword_hits": _fetch_keyword_hits(conn, start_utc, end_utc, limit=10),
    }
    summary = build_summary(monday, sunday, payload)
    current = ensure_utc(now)

    existing = conn.execute("SELECT 1 FROM weekly_reports WHERE week_start = %s", (monday,)).fetchone()
    row = conn.execute(
        f"""
        INSERT INTO weekly_reports (week_start, week_end, status, payload, summary, deliveries, created_at, updated_at)
        VALUES (%s, %s, 'generated', %s, %s, '[]'::jsonb, %s, %s)
        ON CONFLICT (week_start) DO UPDATE
           SET week_end = EXCLUDED.week_end,
               payload = EXCLUDED.payload,
               summary = EXCLUDED.summary,
               updated_at = EXCLUDED.updated_at
        RETURNING {_REPORT_COLUMNS}
        """,
        (monday, sunday, Jsonb(payload), summary, current, current),
    ).fetchone()
    return _row_to_report(row), existing is None


def _default_opener(url: str, payload: dict[str, Any], timeout: float) -> tuple[int, str]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - URL 来自环境变量配置
            status = int(getattr(response, "status", None) or response.getcode() or 0)
            body = response.read().decode("utf-8", errors="replace")
            return status, body
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
        return int(exc.code), body


def _channel_payload(channel: str, summary: str) -> dict[str, Any]:
    if channel == "feishu":
        return {"msg_type": "text", "content": {"text": summary}}
    return {"msgtype": "markdown", "markdown": {"content": summary}}


def _sanitize_detail(text: str, url: str | None = None) -> str:
    if url:
        text = text.replace(url, "***")
    return text[:DETAIL_MAX_CHARS]


def resolve_webhook(channel: str, settings: Mapping[str, Any] | None) -> str:
    key = ENV_KEYS[channel]
    raw: Any = None
    if settings is not None:
        raw = settings.get(key) if hasattr(settings, "get") else getattr(settings, key, None)
        if raw is None and hasattr(settings, "get"):
            raw = settings.get(channel)
    if raw is None or raw == "":
        raw = os.environ.get(key, "")
    return str(raw or "").strip()


def push_weekly_report(
    conn: Any,
    week_start: Any,
    *,
    channels: list[str] | None = None,
    opener: Opener | None = None,
    settings: Mapping[str, Any] | None = None,
    now: datetime | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """把指定周周报推送到飞书/企业微信 Webhook；未配置 skipped、失败 failed。"""
    selected = list(REPORT_CHANNELS) if channels is None else list(channels)
    if not selected:
        raise ReportValidationError("channels 不能为空")
    for channel in selected:
        if channel not in REPORT_CHANNELS:
            raise ReportValidationError(f"不支持的推送渠道：{channel!r}（可选 feishu / wecom）")

    monday = parse_week_start(week_start, now=now)
    report = get_weekly_report(conn, monday)
    if report is None:
        raise ReportNotFound(f"周报不存在：{monday.isoformat()}")

    send = opener or _default_opener
    current = ensure_utc(now)
    results: list[dict[str, Any]] = []
    new_deliveries: list[dict[str, Any]] = []

    for channel in selected:
        url = resolve_webhook(channel, settings)
        if not url:
            result = {"channel": channel, "status": "skipped", "detail": "webhook not configured"}
        else:
            payload = _channel_payload(channel, report["summary"])
            try:
                status_code, body = send(url, payload, timeout)
                ok = 200 <= int(status_code) < 300
                detail = f"HTTP {status_code}"
                if ok:
                    try:
                        data = json.loads(body) if body else {}
                    except (ValueError, TypeError):
                        data = {}
                    if isinstance(data, dict):
                        for key in ("code", "errcode", "StatusCode"):
                            if key in data and data[key] not in (0, None):
                                ok = False
                                detail = f"HTTP {status_code}: {data.get('msg') or data.get('errmsg') or f'{key}={data[key]}'}"
                                break
                else:
                    detail = f"HTTP {status_code}: {body}" if body else f"HTTP {status_code}"
                result = {
                    "channel": channel,
                    "status": "sent" if ok else "failed",
                    "detail": _sanitize_detail(detail, url),
                }
            except Exception as exc:  # noqa: BLE001 - 单渠道失败不影响其他渠道
                result = {
                    "channel": channel,
                    "status": "failed",
                    "detail": _sanitize_detail(f"{type(exc).__name__}: {exc}", url),
                }
        results.append(result)
        entry = {"at": current.isoformat(), **result}
        new_deliveries.append(entry)

    all_deliveries = list(report["deliveries"]) + new_deliveries
    any_sent = any(item["status"] == "sent" for item in results)
    status = "pushed" if (any_sent or report["status"] == "pushed") else report["status"]
    conn.execute(
        "UPDATE weekly_reports SET deliveries = %s::jsonb, status = %s, updated_at = %s WHERE week_start = %s",
        (Jsonb(all_deliveries), status, current, monday),
    )
    return {
        "week_start": report["week_start"],
        "week_end": report["week_end"],
        "results": results,
        "deliveries": all_deliveries,
    }