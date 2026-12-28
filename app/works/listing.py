"""作品库列表查询（T3-F3）：多维筛选、排序、分页与筛选项联动。

- `parse_filters`：解析/校验查询参数（UUID 列表、数值区间、时间范围、枚举）；非法抛 `WorkQueryError`；
- `list_works`：参数化动态 WHERE + 白名单排序字段 + 稳定次序（w.id）分页；返回 items / total / page / page_size / pages；
- `get_filter_options`：返回与当前标签/分组筛选联动的账号、分组、标签候选（标签→分组→账号→作品 的联动范围）。

时间参数约定：`YYYY-MM-DD` 日期按 Asia/Shanghai 自然日边界解析；不带时区的日期时间按 Asia/Shanghai 解析；带时区按原值。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")

VALID_SORTS = {
    "publish_time": "w.publish_time",
    "first_seen_at": "w.first_seen_at",
    "created_at": "w.created_at",
    "digg": "w.digg",
    "comment_count": "w.comment_count",
    "collect_count": "w.collect_count",
    "share_count": "w.share_count",
    "engagement": "w.engagement",
    "interaction_rate": "w.interaction_rate",
    "viral_index": "w.viral_index",
    "rising_score": "w.rising_score",
    "duration_sec": "w.duration_sec",
    "play_count": "w.play_count",
}
VALID_ANALYSIS_STATUS = ("none", "pending", "running", "done", "failed")
VALID_ANALYSIS_MARKS = ("none", "pending", "done", "referenced")
VALID_WORK_TYPES = ("video", "image", "other")
MAX_PAGE_SIZE = 100
MAX_QUERY_LENGTH = 100
MAX_UUID_FILTER = 100

_ORDER_DEFAULT = {
    "publish_time": "desc",
    "first_seen_at": "desc",
    "created_at": "desc",
    "digg": "desc",
    "comment_count": "desc",
    "collect_count": "desc",
    "share_count": "desc",
    "engagement": "desc",
    "interaction_rate": "desc",
    "viral_index": "desc",
    "rising_score": "desc",
    "duration_sec": "desc",
    "play_count": "desc",
}


class WorkQueryError(ValueError):
    """作品列表筛选/排序/分页参数非法。"""


@dataclass(frozen=True)
class WorkFilters:
    account_ids: tuple[str, ...] = ()
    group_ids: tuple[str, ...] = ()
    group_match: str = "any"
    tag_ids: tuple[str, ...] = ()
    tag_match: str = "any"
    q: str | None = None
    publish_from: datetime | None = None
    publish_to: datetime | None = None
    duration_min: int | None = None
    duration_max: int | None = None
    engagement_min: int | None = None
    engagement_max: int | None = None
    viral_min: float | None = None
    viral_max: float | None = None
    rising_min: float | None = None
    rising_max: float | None = None
    is_viral: bool | None = None
    is_rising: bool | None = None
    is_low_fan_viral: bool | None = None
    analysis_status: tuple[str, ...] = ()
    analysis_mark: tuple[str, ...] = ()
    favorite: bool | None = None
    has_inspiration: bool | None = None
    work_type: tuple[str, ...] = ()


def _split_csv(raw: Any) -> list[str]:
    if raw is None:
        return []
    text = str(raw).strip()
    if not text:
        return []
    result: list[str] = []
    for part in text.split(","):
        value = part.strip()
        if value and value not in result:
            result.append(value)
    return result


def _parse_uuid_list(raw: Any, *, field: str) -> tuple[str, ...]:
    values = _split_csv(raw)
    if len(values) > MAX_UUID_FILTER:
        raise WorkQueryError(f"{field} 最多 {MAX_UUID_FILTER} 个")
    result: list[str] = []
    for item in values:
        try:
            normalized = str(uuid.UUID(item))
        except (ValueError, AttributeError, TypeError):
            raise WorkQueryError(f"{field} 包含非法 UUID：{item!r}") from None
        if normalized not in result:
            result.append(normalized)
    return tuple(result)


def _parse_enum_list(raw: Any, *, field: str, allowed: tuple[str, ...]) -> tuple[str, ...]:
    values = _split_csv(raw)
    for value in values:
        if value not in allowed:
            raise WorkQueryError(f"{field} 不支持：{value!r}（允许：{', '.join(allowed)}）")
    return tuple(values)


def _parse_int(raw: Any, *, field: str, minimum: int = 0) -> int | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise WorkQueryError(f"{field} 必须是整数") from None
    if value < minimum:
        raise WorkQueryError(f"{field} 不能小于 {minimum}")
    return value


def _parse_float(raw: Any, *, field: str, minimum: float = 0.0, maximum: float = 100.0) -> float | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise WorkQueryError(f"{field} 必须是数值") from None
    if value < minimum or value > maximum:
        raise WorkQueryError(f"{field} 必须在 {minimum:g}–{maximum:g} 之间")
    return value


def _parse_time(raw: Any, *, field: str, end_of_day: bool) -> datetime | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        if len(text) == 10:
            day = date.fromisoformat(text)
            clock = time(23, 59, 59, 999999) if end_of_day else time(0, 0)
            return datetime.combine(day, clock, tzinfo=SHANGHAI).astimezone(timezone.utc)
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise WorkQueryError(f"{field} 不是合法的日期/时间（示例：2026-12-27 或 2026-12-27T12:00:00+08:00）") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI)
    return parsed.astimezone(timezone.utc)


def _check_range(low: Any, high: Any, *, field: str) -> None:
    if low is not None and high is not None and low > high:
        raise WorkQueryError(f"{field} 区间非法：下限不能大于上限")


def _parse_bool(raw: Any, *, field: str) -> bool | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in ("true", "1", "yes"):
        return True
    if text in ("false", "0", "no"):
        return False
    raise WorkQueryError(f"{field} 只能是 true 或 false")


def parse_filters(
    *,
    account: Any = None,
    group: Any = None,
    group_match: str = "any",
    tag: Any = None,
    tag_match: str = "any",
    q: Any = None,
    publish_from: Any = None,
    publish_to: Any = None,
    duration_min: Any = None,
    duration_max: Any = None,
    engagement_min: Any = None,
    engagement_max: Any = None,
    viral_min: Any = None,
    viral_max: Any = None,
    rising_min: Any = None,
    rising_max: Any = None,
    is_viral: Any = None,
    is_rising: Any = None,
    is_low_fan_viral: Any = None,
    analysis_status: Any = None,
    analysis_mark: Any = None,
    favorite: Any = None,
    has_inspiration: Any = None,
    work_type: Any = None,
) -> WorkFilters:
    if group_match not in ("any", "all"):
        raise WorkQueryError("group_match 只能是 any 或 all")
    if tag_match not in ("any", "all"):
        raise WorkQueryError("tag_match 只能是 any 或 all")

    keyword = str(q).strip() if q is not None else ""
    if len(keyword) > MAX_QUERY_LENGTH:
        raise WorkQueryError(f"搜索关键词不能超过 {MAX_QUERY_LENGTH} 个字符")

    dur_min = _parse_int(duration_min, field="duration_min")
    dur_max = _parse_int(duration_max, field="duration_max")
    _check_range(dur_min, dur_max, field="duration")
    eng_min = _parse_int(engagement_min, field="engagement_min")
    eng_max = _parse_int(engagement_max, field="engagement_max")
    _check_range(eng_min, eng_max, field="engagement")
    v_min = _parse_float(viral_min, field="viral_min")
    v_max = _parse_float(viral_max, field="viral_max")
    _check_range(v_min, v_max, field="viral")
    r_min = _parse_float(rising_min, field="rising_min")
    r_max = _parse_float(rising_max, field="rising_max")
    _check_range(r_min, r_max, field="rising")
    p_from = _parse_time(publish_from, field="publish_from", end_of_day=False)
    p_to = _parse_time(publish_to, field="publish_to", end_of_day=True)
    if p_from is not None and p_to is not None and p_from > p_to:
        raise WorkQueryError("publish 时间区间非法：publish_from 不能晚于 publish_to")

    return WorkFilters(
        account_ids=_parse_uuid_list(account, field="account"),
        group_ids=_parse_uuid_list(group, field="group"),
        group_match=group_match,
        tag_ids=_parse_uuid_list(tag, field="tag"),
        tag_match=tag_match,
        q=keyword or None,
        publish_from=p_from,
        publish_to=p_to,
        duration_min=dur_min,
        duration_max=dur_max,
        engagement_min=eng_min,
        engagement_max=eng_max,
        viral_min=v_min,
        viral_max=v_max,
        rising_min=r_min,
        rising_max=r_max,
        is_viral=_parse_bool(is_viral, field="is_viral"),
        is_rising=_parse_bool(is_rising, field="is_rising"),
        is_low_fan_viral=_parse_bool(is_low_fan_viral, field="is_low_fan_viral"),
        analysis_status=_parse_enum_list(analysis_status, field="analysis_status", allowed=VALID_ANALYSIS_STATUS),
        analysis_mark=_parse_enum_list(analysis_mark, field="analysis_mark", allowed=VALID_ANALYSIS_MARKS),
        favorite=_parse_bool(favorite, field="favorite"),
        has_inspiration=_parse_bool(has_inspiration, field="has_inspiration"),
        work_type=_parse_enum_list(work_type, field="work_type", allowed=VALID_WORK_TYPES),
    )


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _build_where(filters: WorkFilters) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if filters.account_ids:
        clauses.append("w.account_id = ANY(%s::uuid[])")
        params.append(list(filters.account_ids))
    if filters.group_ids:
        if filters.group_match == "all":
            clauses.append(
                "(SELECT count(DISTINCT gm.group_id) FROM group_members gm "
                "WHERE gm.account_id = w.account_id AND gm.group_id = ANY(%s::uuid[])) = %s"
            )
            params.extend([list(filters.group_ids), len(filters.group_ids)])
        else:
            clauses.append(
                "EXISTS (SELECT 1 FROM group_members gm WHERE gm.account_id = w.account_id "
                "AND gm.group_id = ANY(%s::uuid[]))"
            )
            params.append(list(filters.group_ids))
    if filters.tag_ids:
        if filters.tag_match == "all":
            clauses.append(
                "(SELECT count(DISTINCT at.tag_id) FROM account_tags at "
                "WHERE at.account_id = w.account_id AND at.confirmed AND at.tag_id = ANY(%s::uuid[])) = %s"
            )
            params.extend([list(filters.tag_ids), len(filters.tag_ids)])
        else:
            clauses.append(
                "EXISTS (SELECT 1 FROM account_tags at WHERE at.account_id = w.account_id "
                "AND at.confirmed AND at.tag_id = ANY(%s::uuid[]))"
            )
            params.append(list(filters.tag_ids))
    if filters.q:
        pattern = f"%{_escape_like(filters.q)}%"
        clauses.append("(w.title ILIKE %s ESCAPE '\\' OR w.description ILIKE %s ESCAPE '\\')")
        params.extend([pattern, pattern])
    if filters.publish_from is not None:
        clauses.append("w.publish_time >= %s")
        params.append(filters.publish_from)
    if filters.publish_to is not None:
        clauses.append("w.publish_time <= %s")
        params.append(filters.publish_to)
    if filters.duration_min is not None:
        clauses.append("w.duration_sec >= %s")
        params.append(filters.duration_min)
    if filters.duration_max is not None:
        clauses.append("w.duration_sec <= %s")
        params.append(filters.duration_max)
    if filters.engagement_min is not None:
        clauses.append("w.engagement >= %s")
        params.append(filters.engagement_min)
    if filters.engagement_max is not None:
        clauses.append("w.engagement <= %s")
        params.append(filters.engagement_max)
    if filters.viral_min is not None:
        clauses.append("w.viral_index >= %s")
        params.append(filters.viral_min)
    if filters.viral_max is not None:
        clauses.append("w.viral_index <= %s")
        params.append(filters.viral_max)
    if filters.rising_min is not None:
        clauses.append("w.rising_score >= %s")
        params.append(filters.rising_min)
    if filters.rising_max is not None:
        clauses.append("w.rising_score <= %s")
        params.append(filters.rising_max)
    if filters.is_viral is not None:
        clauses.append("w.is_viral = %s")
        params.append(filters.is_viral)
    if filters.is_rising is not None:
        clauses.append("w.is_rising = %s")
        params.append(filters.is_rising)
    if filters.is_low_fan_viral is not None:
        clauses.append("w.is_low_fan_viral = %s")
        params.append(filters.is_low_fan_viral)
    if filters.analysis_status:
        clauses.append("w.analysis_status = ANY(%s::text[])")
        params.append(list(filters.analysis_status))
    if filters.analysis_mark:
        clauses.append("w.analysis_mark = ANY(%s::text[])")
        params.append(list(filters.analysis_mark))
    if filters.favorite is not None:
        clauses.append("w.is_favorited = %s")
        params.append(filters.favorite)
    if filters.has_inspiration is not None:
        exists_sql = (
            "EXISTS (SELECT 1 FROM inspirations i WHERE i.source_type = 'work' AND i.source_id = w.id::text)"
        )
        clauses.append(exists_sql if filters.has_inspiration else f"NOT {exists_sql}")
    if filters.work_type:
        clauses.append("w.work_type = ANY(%s::text[])")
        params.append(list(filters.work_type))

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return where_sql, params


def _normalize_order(sort: str, order: str | None) -> str:
    if sort not in VALID_SORTS:
        raise WorkQueryError(f"不支持的排序字段：{sort!r}（允许：{', '.join(VALID_SORTS)}）")
    if order is None:
        direction = _ORDER_DEFAULT[sort]
    elif order in ("asc", "desc"):
        direction = order
    else:
        raise WorkQueryError("order 只能是 asc 或 desc")
    sql_dir = "ASC" if direction == "asc" else "DESC"
    return f"ORDER BY {VALID_SORTS[sort]} {sql_dir} NULLS LAST, w.id ASC"


_SELECT_COLUMNS_SQL = """
    w.id::text AS id, w.platform, w.platform_work_id, w.work_type, w.title, w.description,
    w.hashtags, w.duration_sec, w.publish_time, w.cover_url, w.share_url,
    w.music_title, w.music_author,
    w.digg, w.comment_count, w.collect_count, w.share_count, w.play_count,
    w.engagement, w.interaction_rate, w.viral_index, w.rising_score,
    w.is_viral, w.is_rising, w.is_low_fan_viral, w.metric_version, w.metrics_computed_at,
    w.analysis_status, w.transcript_status, w.analysis_mark, w.is_favorited, w.source,
    w.detail_synced_at, w.first_seen_at, w.last_synced_at,
    w.account_id::text AS account_id, a.nickname AS author_nickname, a.avatar_url AS author_avatar_url,
    a.followers AS author_followers, a.role AS author_role,
    insp.inspiration_id
"""

_FROM_SQL = """
    FROM works w
    JOIN accounts a ON a.id = w.account_id
    LEFT JOIN LATERAL (
        SELECT i.id::text AS inspiration_id
        FROM inspirations i
        WHERE i.source_type = 'work' AND i.source_id = w.id::text
        ORDER BY i.created_at DESC
        LIMIT 1
    ) insp ON TRUE
"""

_LIST_SQL_TEMPLATE = f"""
    SELECT {_SELECT_COLUMNS_SQL}
    {_FROM_SQL}
    {{where_sql}}
    {{order_sql}}
    LIMIT %s OFFSET %s
"""

_FLOAT_FIELDS = ("interaction_rate", "viral_index", "rising_score")


def _shape_item(row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    for field in _FLOAT_FIELDS:
        value = item.get(field)
        item[field] = float(value) if value is not None else None
    item["engagement"] = int(item["engagement"]) if item.get("engagement") is not None else None
    inspiration_id = item.pop("inspiration_id", None)
    item["has_inspiration"] = inspiration_id is not None
    item["inspiration_id"] = inspiration_id
    item["author"] = {
        "id": item.pop("account_id", None),
        "nickname": item.pop("author_nickname", None),
        "avatar_url": item.pop("author_avatar_url", None),
        "followers": item.pop("author_followers", None),
        "role": item.pop("author_role", None),
    }
    if item.get("viral_index") is not None:
        item["metrics_state"] = "ready"
    elif item.get("metrics_computed_at") is None:
        item["metrics_state"] = "pending"
    else:
        item["metrics_state"] = "insufficient"
    return item


def list_works(
    conn: Any,
    filters: WorkFilters,
    *,
    sort: str = "publish_time",
    order: str | None = None,
    page: int = 1,
    page_size: int = 24,
) -> dict[str, Any]:
    if page < 1:
        raise WorkQueryError("page 必须 ≥ 1")
    if not (1 <= page_size <= MAX_PAGE_SIZE):
        raise WorkQueryError(f"page_size 必须在 1–{MAX_PAGE_SIZE} 之间")
    order_sql = _normalize_order(sort, order)
    where_sql, where_params = _build_where(filters)

    total = int(conn.execute(f"SELECT count(*) FROM works w {where_sql}", where_params).fetchone()[0])

    cursor = conn.execute(
        _LIST_SQL_TEMPLATE.format(where_sql=where_sql, order_sql=order_sql),
        [*where_params, page_size, (page - 1) * page_size],
    )
    columns = [desc.name for desc in cursor.description]
    items = [_shape_item(dict(zip(columns, row))) for row in cursor.fetchall()]
    pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": pages,
        "sort": sort,
        "order": order or _ORDER_DEFAULT[sort],
    }


def get_filter_options(
    conn: Any,
    *,
    filters: WorkFilters | None = None,
) -> dict[str, Any]:
    """筛选项联动：标签/分组筛选 → 账号范围 → 可选分组与标签。

    - 未带标签/分组筛选：返回全部有作品的账号、全部分组、全部已确认使用过的标签；
    - 带筛选：账号收窄为同时命中的账号；分组收窄为包含这些账号的分组；标签收窄为这些账号的已确认标签。
    """
    current = filters or WorkFilters()
    account_clauses: list[str] = []
    params: list[Any] = []
    if current.tag_ids:
        if current.tag_match == "all":
            account_clauses.append(
                "(SELECT count(DISTINCT at.tag_id) FROM account_tags at WHERE at.account_id = a.id "
                "AND at.confirmed AND at.tag_id = ANY(%s::uuid[])) = %s"
            )
            params.extend([list(current.tag_ids), len(current.tag_ids)])
        else:
            account_clauses.append(
                "EXISTS (SELECT 1 FROM account_tags at WHERE at.account_id = a.id "
                "AND at.confirmed AND at.tag_id = ANY(%s::uuid[]))"
            )
            params.append(list(current.tag_ids))
    if current.group_ids:
        if current.group_match == "all":
            account_clauses.append(
                "(SELECT count(DISTINCT gm.group_id) FROM group_members gm WHERE gm.account_id = a.id "
                "AND gm.group_id = ANY(%s::uuid[])) = %s"
            )
            params.extend([list(current.group_ids), len(current.group_ids)])
        else:
            account_clauses.append(
                "EXISTS (SELECT 1 FROM group_members gm WHERE gm.account_id = a.id "
                "AND gm.group_id = ANY(%s::uuid[]))"
            )
            params.append(list(current.group_ids))
    account_where = ("WHERE " + " AND ".join(account_clauses)) if account_clauses else ""

    account_rows = conn.execute(
        f"""
        WITH scope AS (
            SELECT a.id, a.nickname, a.avatar_url, a.followers
            FROM accounts a
            {account_where}
        )
        SELECT s.id::text, s.nickname, s.avatar_url, s.followers,
               (SELECT count(*) FROM works w WHERE w.account_id = s.id)::int AS work_count
        FROM scope s
        WHERE EXISTS (SELECT 1 FROM works w WHERE w.account_id = s.id)
        ORDER BY s.followers DESC NULLS LAST, s.nickname ASC
        """,
        params,
    ).fetchall()
    accounts = [
        {
            "id": str(row[0]),
            "nickname": row[1],
            "avatar_url": row[2],
            "followers": row[3],
            "work_count": int(row[4] or 0),
        }
        for row in account_rows
    ]

    if current.tag_ids or current.group_ids:
        group_rows = conn.execute(
            f"""
            WITH scope AS (SELECT a.id FROM accounts a {account_where})
            SELECT g.id::text, g.name, g.kind,
                   (SELECT count(*) FROM group_members gm WHERE gm.group_id = g.id
                      AND gm.account_id IN (SELECT id FROM scope))::int AS match_count
            FROM groups g
            WHERE EXISTS (SELECT 1 FROM group_members gm WHERE gm.group_id = g.id
                            AND gm.account_id IN (SELECT id FROM scope))
            ORDER BY g.kind ASC, g.name ASC
            """,
            params,
        ).fetchall()
        tag_rows = conn.execute(
            f"""
            WITH scope AS (SELECT a.id FROM accounts a {account_where})
            SELECT tg.id::text, tg.name, tg.kind, tg.category, tg.color,
                   count(DISTINCT at.account_id)::int AS account_count
            FROM tags tg
            JOIN account_tags at ON at.tag_id = tg.id AND at.confirmed
            WHERE at.account_id IN (SELECT id FROM scope)
            GROUP BY tg.id, tg.name, tg.kind, tg.category, tg.color, tg.sort
            ORDER BY CASE WHEN tg.kind = 'system' THEN 0 ELSE 1 END, tg.sort ASC, tg.name ASC
            """,
            params,
        ).fetchall()
    else:
        group_rows = conn.execute(
            """
            SELECT g.id::text, g.name, g.kind,
                   (SELECT count(*) FROM group_members gm WHERE gm.group_id = g.id)::int AS match_count
            FROM groups g ORDER BY g.kind ASC, g.name ASC
            """
        ).fetchall()
        tag_rows = conn.execute(
            """
            SELECT tg.id::text, tg.name, tg.kind, tg.category, tg.color,
                   (SELECT count(*) FROM account_tags at WHERE at.tag_id = tg.id AND at.confirmed)::int AS account_count
            FROM tags tg ORDER BY CASE WHEN tg.kind = 'system' THEN 0 ELSE 1 END, tg.sort ASC, tg.name ASC
            """
        ).fetchall()

    return {
        "accounts": accounts,
        "groups": [
            {"id": str(row[0]), "name": row[1], "kind": row[2], "account_count": int(row[3] or 0)}
            for row in group_rows
        ],
        "tags": [
            {
                "id": str(row[0]),
                "name": row[1],
                "kind": row[2],
                "category": row[3],
                "color": row[4],
                "account_count": int(row[5] or 0),
            }
            for row in tag_rows
        ],
    }
