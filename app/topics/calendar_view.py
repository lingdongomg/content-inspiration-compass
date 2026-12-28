"""内容日历聚合视图（P1-F6）。

按 Asia/Shanghai 时区把选题卡分桶到日期：
- `scheduled`：`topics.planned_date` 落在区间内的选题；
- `published`：`topics.published_at` 的本地日期落在区间内的选题（带出关联我的作品标题）。
区间内每天补齐（含空天），区间上限 62 天。
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.topics.service import STATUS_LABELS

SHANGHAI = ZoneInfo("Asia/Shanghai")
MAX_RANGE_DAYS = 62
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
WEEKDAY_LABELS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


class CalendarValidationError(ValueError):
    """日历查询区间或日期格式不合法（API 层转换为 400）。"""


def _parse_day(value: Any, *, field: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        raise CalendarValidationError(f"{field} 必须是 YYYY-MM-DD 日期")
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not _DATE_RE.match(value.strip()):
        raise CalendarValidationError(f"{field} 必须是 YYYY-MM-DD 日期")
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise CalendarValidationError(f"{field} 必须是 YYYY-MM-DD 日期") from None


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    return str(value)


def _topic_item(row: tuple[Any, ...]) -> dict[str, Any]:
    status = row[2]
    return {
        "id": row[0],
        "title": row[1] or "未命名选题",
        "status": status,
        "status_label": STATUS_LABELS.get(status, status),
        "angle": row[3],
        "planned_date": row[4].isoformat() if isinstance(row[4], date) else row[4],
        "published_at": _iso(row[5]),
        "my_work_id": row[6],
        "my_work_title": row[7],
    }


def get_calendar(
    conn: Any,
    start: Any = None,
    end: Any = None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """返回区间内每天的排期/发布选题与汇总；缺省为当前自然月（Asia/Shanghai）。"""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    today = current.astimezone(SHANGHAI).date()

    start_day = _parse_day(start, field="start")
    end_day = _parse_day(end, field="end")
    if start_day is None:
        start_day = today.replace(day=1)
    if end_day is None:
        last = calendar.monthrange(today.year, today.month)[1]
        end_day = today.replace(day=last)
    if end_day < start_day:
        raise CalendarValidationError("end 不能早于 start")
    total_days = (end_day - start_day).days + 1
    if total_days > MAX_RANGE_DAYS:
        raise CalendarValidationError(f"日历查询区间不能超过 {MAX_RANGE_DAYS} 天（当前 {total_days} 天）")

    scheduled_rows = conn.execute(
        """
        SELECT t.id::text, t.title_candidates[1], t.status, t.angle, t.planned_date, t.published_at,
               t.my_work_id::text, mw.title
        FROM topics t
        LEFT JOIN my_works mw ON mw.id = t.my_work_id
        WHERE t.planned_date BETWEEN %s AND %s
        ORDER BY t.planned_date ASC, t.created_at ASC, t.id ASC
        """,
        (start_day, end_day),
    ).fetchall()
    published_rows = conn.execute(
        """
        SELECT t.id::text, t.title_candidates[1], t.status, t.angle, t.planned_date, t.published_at,
               t.my_work_id::text, mw.title,
               ((t.published_at AT TIME ZONE 'Asia/Shanghai')::date)::text
        FROM topics t
        LEFT JOIN my_works mw ON mw.id = t.my_work_id
        WHERE t.published_at IS NOT NULL
          AND (t.published_at AT TIME ZONE 'Asia/Shanghai')::date BETWEEN %s AND %s
        ORDER BY t.published_at ASC, t.id ASC
        """,
        (start_day, end_day),
    ).fetchall()

    days: list[dict[str, Any]] = []
    by_date: dict[str, dict[str, Any]] = {}
    cursor = start_day
    while cursor <= end_day:
        key = cursor.isoformat()
        entry = {
            "date": key,
            "weekday": cursor.isoweekday(),
            "weekday_label": WEEKDAY_LABELS[cursor.isoweekday() - 1],
            "scheduled": [],
            "published": [],
        }
        by_date[key] = entry
        days.append(entry)
        cursor += timedelta(days=1)

    by_status: dict[str, int] = {}
    scheduled_total = 0
    for row in scheduled_rows:
        item = _topic_item(row[:8])
        target = by_date.get(item["planned_date"])
        if target is not None:
            target["scheduled"].append(item)
            scheduled_total += 1
            by_status[item["status"]] = by_status.get(item["status"], 0) + 1

    published_total = 0
    for row in published_rows:
        item = _topic_item(row[:8])
        local_day = row[8]
        target = by_date.get(local_day)
        if target is not None:
            item["published_date"] = local_day
            target["published"].append(item)
            published_total += 1

    return {
        "range": {"start": start_day.isoformat(), "end": end_day.isoformat()},
        "days": days,
        "totals": {
            "days": len(days),
            "scheduled": scheduled_total,
            "published": published_total,
            "by_status": by_status,
        },
    }


__all__ = ["CalendarValidationError", "MAX_RANGE_DAYS", "get_calendar"]