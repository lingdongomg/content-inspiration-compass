"""账号池列表、批量操作与导出（T2-F6）。

- `list_accounts`：多维筛选（角色/状态/量级/标签/分组/关键词）+ 排序 + 分页；
  列表项附带派生展示字段（量级、近 30 天爆款率/分层、周均更新、已确认标签、所属分组）；
- `export_accounts` / `accounts_to_csv`：与列表共用同一套筛选与排序 SQL，导出全部匹配账号（CSV，UTF-8 BOM）；
- `batch_accounts`：批量打标/移标/入组/退组/改角色/暂停/恢复；整批在单个事务内执行，账号/标签/分组均校验存在性
  （任一不存在则整批拒绝，不产生部分写入）。
"""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.jobs.queue import ensure_utc
from app.metrics.thresholds import (
    BURST_MIN_SAMPLE,
    BURST_WINDOW_DAYS,
    SIZE_DAILY_FOLLOWERS,
    SIZE_GROWTH_FOLLOWERS,
    SIZE_MID_FOLLOWERS,
    WORK_METRICS_COMPUTED_SQL,
    WORK_VIRAL_SQL,
)
from app.tags.service import burst_tag_for, size_tag_for

VALID_ROLES = ("me", "benchmark", "cross", "observe", "dropped")
VALID_STATUSES = ("active", "paused", "login_required", "error")
VALID_SIZES = ("head", "mid", "growth", "new")
SORT_FIELDS = ("created_at", "followers", "last_synced_at", "nickname", "burst_rate_30d")
BATCH_ACTIONS = (
    "add_tags",
    "remove_tags",
    "add_to_groups",
    "remove_from_groups",
    "set_role",
    "pause",
    "resume",
)
MAX_BATCH_ACCOUNTS = 500
EXPORT_LIMIT = 10000
MAX_QUERY_LENGTH = 100


class PoolValidationError(ValueError):
    """筛选参数或批量动作参数非法。"""


class PoolNotFoundError(LookupError):
    """批量操作引用的账号/标签/分组不存在。"""

    def __init__(self, resource: str, ids: list[str]) -> None:
        super().__init__(f"{resource} not found: {', '.join(ids)}")
        self.resource = resource
        self.ids = list(ids)


@dataclass(frozen=True)
class AccountFilters:
    roles: tuple[str, ...] = ()
    statuses: tuple[str, ...] = ()
    sizes: tuple[str, ...] = ()
    tag_ids: tuple[str, ...] = ()
    tag_match: str = "all"
    group_ids: tuple[str, ...] = ()
    group_match: str = "any"
    q: str | None = None


def _split_csv(raw: str | None) -> list[str]:
    if raw is None:
        return []
    seen: list[str] = []
    for part in str(raw).split(","):
        value = part.strip()
        if value and value not in seen:
            seen.append(value)
    return seen


def _parse_uuid_list(raw: str | None, *, field: str) -> tuple[str, ...]:
    values: list[str] = []
    for item in _split_csv(raw):
        try:
            normalized = str(uuid.UUID(item))
        except (ValueError, AttributeError, TypeError):
            raise PoolValidationError(f"{field} 包含非法 UUID：{item!r}") from None
        if normalized not in values:
            values.append(normalized)
    return tuple(values)


def parse_filters(
    *,
    role: str | None = None,
    status: str | None = None,
    size: str | None = None,
    tags: str | None = None,
    tag_match: str = "all",
    groups: str | None = None,
    group_match: str = "any",
    q: str | None = None,
) -> AccountFilters:
    roles = tuple(_split_csv(role))
    statuses = tuple(_split_csv(status))
    sizes = tuple(_split_csv(size))
    for value in roles:
        if value not in VALID_ROLES:
            raise PoolValidationError(f"不支持的角色：{value!r}（允许：{', '.join(VALID_ROLES)}）")
    for value in statuses:
        if value not in VALID_STATUSES:
            raise PoolValidationError(f"不支持的采集状态：{value!r}（允许：{', '.join(VALID_STATUSES)}）")
    for value in sizes:
        if value not in VALID_SIZES:
            raise PoolValidationError(f"不支持的量级：{value!r}（允许：{', '.join(VALID_SIZES)}）")
    if tag_match not in ("all", "any"):
        raise PoolValidationError("tag_match 只能是 all 或 any")
    if group_match not in ("any", "all"):
        raise PoolValidationError("group_match 只能是 any 或 all")
    tag_ids = _parse_uuid_list(tags, field="tags")
    group_ids = _parse_uuid_list(groups, field="groups")
    keyword = (q or "").strip()
    if len(keyword) > MAX_QUERY_LENGTH:
        raise PoolValidationError(f"搜索关键词不能超过 {MAX_QUERY_LENGTH} 个字符")
    return AccountFilters(
        roles=roles,
        statuses=statuses,
        sizes=sizes,
        tag_ids=tag_ids,
        tag_match=tag_match,
        group_ids=group_ids,
        group_match=group_match,
        q=keyword or None,
    )


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


_SIZE_SQL = {
    "head": f"(a.followers >= {SIZE_DAILY_FOLLOWERS})",
    "mid": f"(a.followers >= {SIZE_MID_FOLLOWERS} AND a.followers < {SIZE_DAILY_FOLLOWERS})",
    "growth": f"(a.followers >= {SIZE_GROWTH_FOLLOWERS} AND a.followers < {SIZE_MID_FOLLOWERS})",
    "new": f"(a.followers IS NOT NULL AND a.followers < {SIZE_GROWTH_FOLLOWERS})",
}


def _build_where(filters: AccountFilters) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if filters.roles:
        clauses.append("a.role = ANY(%s)")
        params.append(list(filters.roles))
    if filters.statuses:
        clauses.append("a.status = ANY(%s)")
        params.append(list(filters.statuses))
    if filters.sizes:
        clauses.append("(" + " OR ".join(_SIZE_SQL[size] for size in filters.sizes) + ")")
    if filters.tag_ids:
        if filters.tag_match == "all":
            clauses.append(
                "(SELECT count(DISTINCT at.tag_id) FROM account_tags at "
                "WHERE at.account_id = a.id AND at.confirmed AND at.tag_id = ANY(%s::uuid[])) = %s"
            )
            params.extend([list(filters.tag_ids), len(filters.tag_ids)])
        else:
            clauses.append(
                "EXISTS (SELECT 1 FROM account_tags at WHERE at.account_id = a.id "
                "AND at.confirmed AND at.tag_id = ANY(%s::uuid[]))"
            )
            params.append(list(filters.tag_ids))
    if filters.group_ids:
        if filters.group_match == "all":
            clauses.append(
                "(SELECT count(DISTINCT gm.group_id) FROM group_members gm "
                "WHERE gm.account_id = a.id AND gm.group_id = ANY(%s::uuid[])) = %s"
            )
            params.extend([list(filters.group_ids), len(filters.group_ids)])
        else:
            clauses.append(
                "EXISTS (SELECT 1 FROM group_members gm WHERE gm.account_id = a.id "
                "AND gm.group_id = ANY(%s::uuid[]))"
            )
            params.append(list(filters.group_ids))
    if filters.q:
        pattern = f"%{_escape_like(filters.q)}%"
        clauses.append(
            "(a.nickname ILIKE %s ESCAPE '\\' OR a.douyin_id ILIKE %s ESCAPE '\\' "
            "OR a.platform_uid ILIKE %s ESCAPE '\\')"
        )
        params.extend([pattern, pattern, pattern])
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return where_sql, params


def _normalize_order(sort: str, order: str | None) -> tuple[str, str]:
    if sort not in SORT_FIELDS:
        raise PoolValidationError(f"不支持的排序字段：{sort!r}（允许：{', '.join(SORT_FIELDS)}）")
    if order is None:
        resolved = "asc" if sort == "nickname" else "desc"
    else:
        if order not in ("asc", "desc"):
            raise PoolValidationError("order 只能是 asc 或 desc")
        resolved = order
    direction = "ASC" if resolved == "asc" else "DESC"
    column = {
        "created_at": "a.created_at",
        "followers": "a.followers",
        "last_synced_at": "a.last_synced_at",
        "nickname": "a.nickname",
        "burst_rate_30d": "burst_rate_30d",
    }[sort]
    return f"ORDER BY {column} {direction} NULLS LAST, a.id ASC", resolved


def _query_items(
    conn: Any,
    filters: AccountFilters,
    *,
    sort: str,
    order: str | None,
    limit: int,
    offset: int,
    now: datetime | None,
) -> tuple[list[dict[str, Any]], int]:
    current = ensure_utc(now)
    since = current - timedelta(days=BURST_WINDOW_DAYS)
    where_sql, where_params = _build_where(filters)
    order_sql, _ = _normalize_order(sort, order)

    total = int(
        conn.execute(f"SELECT count(*) FROM accounts a {where_sql}", where_params).fetchone()[0]
    )
    rows = conn.execute(
        f"""
        WITH work_stats AS (
            SELECT account_id,
                   count(*) FILTER (
                       WHERE publish_time IS NOT NULL AND publish_time >= %s AND publish_time <= %s
                   )::int AS posts_30d,
                   count(*) FILTER (
                       WHERE publish_time IS NOT NULL AND publish_time >= %s AND publish_time <= %s
                         AND ({WORK_METRICS_COMPUTED_SQL})
                   )::int AS sample_30d,
                   count(*) FILTER (
                       WHERE publish_time IS NOT NULL AND publish_time >= %s AND publish_time <= %s
                         AND ({WORK_VIRAL_SQL})
                   )::int AS viral_30d
            FROM works
            GROUP BY account_id
        )
        SELECT a.id::text, a.platform, a.platform_uid, a.nickname, a.avatar_url, a.douyin_id, a.bio,
               a.verified, a.followers, a.following_count, a.total_likes, a.works_count, a.role,
               a.status, a.build_status, a.build_error, a.note, a.track_id::text, a.last_synced_at,
               a.created_at,
               COALESCE(ws.posts_30d, 0), COALESCE(ws.sample_30d, 0), COALESCE(ws.viral_30d, 0),
               CASE WHEN COALESCE(ws.sample_30d, 0) >= {BURST_MIN_SAMPLE}
                    THEN ws.viral_30d::float8 / ws.sample_30d
                    ELSE NULL END AS burst_rate_30d,
               a.source
        FROM accounts a
        LEFT JOIN work_stats ws ON ws.account_id = a.id
        {where_sql}
        {order_sql}
        LIMIT %s OFFSET %s
        """,
        [since, current, since, current, since, current, *where_params, limit, offset],
    ).fetchall()
    items = [_row_to_item(row) for row in rows]
    _attach_related(conn, items)
    return items, total


def _base_keys() -> tuple[str, ...]:
    return (
        "id",
        "platform",
        "sec_uid",
        "nickname",
        "avatar_url",
        "douyin_id",
        "bio",
        "verified",
        "followers",
        "following_count",
        "total_likes",
        "works_count",
        "role",
        "status",
        "build_status",
        "build_error",
        "note",
        "track_id",
        "last_synced_at",
        "created_at",
    )


def _row_to_item(row: tuple[Any, ...]) -> dict[str, Any]:
    base = dict(zip(_base_keys(), row[:20]))
    posts_30d = int(row[20] or 0)
    sample_30d = int(row[21] or 0)
    viral_30d = int(row[22] or 0)
    burst_rate = row[23]
    followers = base["followers"]
    size_tag = size_tag_for(int(followers) if followers is not None else None)
    weekly = posts_30d * 7.0 / 30.0
    rate_value = float(burst_rate) if burst_rate is not None else None
    burst_tag = burst_tag_for(rate_value, sample_30d)
    if posts_30d == 0:
        metrics_state = "no_works"
    elif sample_30d == 0:
        metrics_state = "pending"
    elif sample_30d < BURST_MIN_SAMPLE:
        metrics_state = "insufficient"
    else:
        metrics_state = "ready"
    base.update(
        {
            "source": row[24] if len(row) > 24 else "collector",
            "metrics_state": metrics_state,
            "size_tag": size_tag,
            "size_label": size_tag.split("·", 1)[1] if size_tag else None,
            "posts_30d": posts_30d,
            "weekly_posts_30d": round(weekly, 2),
            "burst_sample_30d": sample_30d,
            "burst_viral_30d": viral_30d,
            "burst_rate_30d": round(rate_value, 4) if rate_value is not None else None,
            "burst_label": burst_tag.split("·", 1)[1] if burst_tag else None,
            "tags": [],
            "groups": [],
        }
    )
    return base


def _attach_related(conn: Any, items: list[dict[str, Any]]) -> None:
    if not items:
        return
    ids = [item["id"] for item in items]
    by_id = {item["id"]: item for item in items}
    tag_rows = conn.execute(
        """
        SELECT at.account_id::text, tg.id::text, tg.name, tg.kind, tg.category, tg.color
        FROM account_tags at
        JOIN tags tg ON tg.id = at.tag_id
        WHERE at.account_id = ANY(%s::uuid[]) AND at.confirmed
        ORDER BY CASE WHEN tg.kind = 'system' THEN 0 ELSE 1 END, tg.sort ASC, tg.name ASC
        """,
        (ids,),
    ).fetchall()
    for row in tag_rows:
        by_id[row[0]]["tags"].append(
            {
                "id": row[1],
                "name": row[2],
                "kind": row[3],
                "category": row[4],
                "color": row[5],
            }
        )
    group_rows = conn.execute(
        """
        SELECT gm.account_id::text, g.id::text, g.name, g.kind
        FROM group_members gm
        JOIN groups g ON g.id = gm.group_id
        WHERE gm.account_id = ANY(%s::uuid[])
        ORDER BY g.name ASC
        """,
        (ids,),
    ).fetchall()
    for row in group_rows:
        by_id[row[0]]["groups"].append({"id": row[1], "name": row[2], "kind": row[3]})


def list_accounts(
    conn: Any,
    filters: AccountFilters,
    *,
    sort: str = "created_at",
    order: str | None = None,
    page: int = 1,
    page_size: int = 20,
    now: datetime | None = None,
) -> dict[str, Any]:
    if page < 1:
        raise PoolValidationError("page 必须 ≥ 1")
    if not (1 <= page_size <= 100):
        raise PoolValidationError("page_size 必须在 1–100 之间")
    items, total = _query_items(
        conn,
        filters,
        sort=sort,
        order=order,
        limit=page_size,
        offset=(page - 1) * page_size,
        now=now,
    )
    pages = (total + page_size - 1) // page_size if total else 0
    return {"items": items, "total": total, "page": page, "page_size": page_size, "pages": pages}


EXPORT_HEADERS = [
    "账号ID",
    "sec_uid",
    "昵称",
    "抖音号",
    "简介",
    "认证",
    "角色",
    "采集状态",
    "建档状态",
    "粉丝数",
    "获赞数",
    "关注数",
    "作品数",
    "量级",
    "近30天发布数",
    "周均更新",
    "近30天爆款率(%)",
    "爆款率分层",
    "标签",
    "分组",
    "备注",
    "最近同步时间",
    "创建时间",
]


def _csv_safe(value: Any) -> Any:
    if isinstance(value, str) and value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _iso(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def accounts_to_csv(items: list[dict[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(EXPORT_HEADERS)
    for item in items:
        rate = item["burst_rate_30d"]
        writer.writerow(
            [
                item["id"],
                item["sec_uid"],
                _csv_safe(item["nickname"] or ""),
                _csv_safe(item["douyin_id"] or ""),
                _csv_safe(item["bio"] or ""),
                "是" if item["verified"] else "否",
                item["role"],
                item["status"],
                item["build_status"],
                item["followers"] if item["followers"] is not None else "",
                item["total_likes"] if item["total_likes"] is not None else "",
                item["following_count"] if item["following_count"] is not None else "",
                item["works_count"] if item["works_count"] is not None else "",
                item["size_label"] or "",
                item["posts_30d"],
                item["weekly_posts_30d"],
                round(rate * 100, 1) if rate is not None else "",
                item["burst_label"] or "",
                _csv_safe(";".join(tag["name"] for tag in item["tags"])),
                _csv_safe(";".join(group["name"] for group in item["groups"])),
                _csv_safe(item["note"] or ""),
                _iso(item["last_synced_at"]),
                _iso(item["created_at"]),
            ]
        )
    return "\ufeff" + buffer.getvalue()


def export_accounts(
    conn: Any,
    filters: AccountFilters,
    *,
    sort: str = "created_at",
    order: str | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    items, _ = _query_items(
        conn,
        filters,
        sort=sort,
        order=order,
        limit=EXPORT_LIMIT,
        offset=0,
        now=now,
    )
    return items


# --------------------------------------------------------------------------- 批量操作


def _dedupe_ids(raw: Any, *, field: str, max_count: int) -> list[str]:
    if not isinstance(raw, (list, tuple)):
        raise PoolValidationError(f"{field} 必须是数组")
    result: list[str] = []
    for item in raw:
        try:
            normalized = str(uuid.UUID(str(item)))
        except (ValueError, AttributeError, TypeError):
            raise PoolValidationError(f"{field} 包含非法 UUID：{item!r}") from None
        if normalized not in result:
            result.append(normalized)
    if not result:
        raise PoolValidationError(f"{field} 不能为空")
    if len(result) > max_count:
        raise PoolValidationError(f"{field} 最多 {max_count} 个")
    return result


def _cancel_queued_jobs_batch(
    conn: Any,
    account_ids: list[str],
    *,
    reason: str,
    now: datetime,
) -> int:
    result = conn.execute(
        """
        UPDATE collection_jobs
        SET status = 'failed', finished_at = %s, last_error = %s, scheduled_for = NULL
        WHERE status = 'queued'
          AND (
                (target_type = 'account' AND target_id = ANY(%s::text[]))
             OR (target_type = 'work' AND (
                    payload->>'account_id' = ANY(%s::text[])
                 OR target_id IN (SELECT id::text FROM works WHERE account_id = ANY(%s::uuid[]))
                ))
          )
        """,
        (now, reason[:2000], account_ids, account_ids, account_ids),
    )
    return int(result.rowcount or 0)


def batch_accounts(
    conn: Any,
    *,
    account_ids: Any,
    action: str,
    tag_ids: Any = None,
    group_ids: Any = None,
    role: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    current = ensure_utc(now)
    if action not in BATCH_ACTIONS:
        raise PoolValidationError(f"不支持的批量动作：{action!r}")
    ids = _dedupe_ids(account_ids, field="account_ids", max_count=MAX_BATCH_ACCOUNTS)

    tags = _dedupe_ids(tag_ids, field="tag_ids", max_count=100) if tag_ids is not None else None
    groups = _dedupe_ids(group_ids, field="group_ids", max_count=100) if group_ids is not None else None
    if role is not None and role not in VALID_ROLES:
        raise PoolValidationError(f"不支持的角色：{role!r}")

    needs_tags = action in ("add_tags", "remove_tags")
    needs_groups = action in ("add_to_groups", "remove_from_groups")
    if needs_tags:
        if not tags:
            raise PoolValidationError(f"动作 {action} 需要提供 tag_ids")
        if groups is not None or role is not None:
            raise PoolValidationError(f"动作 {action} 不接受 group_ids / role")
    elif needs_groups:
        if not groups:
            raise PoolValidationError(f"动作 {action} 需要提供 group_ids")
        if tags is not None or role is not None:
            raise PoolValidationError(f"动作 {action} 不接受 tag_ids / role")
    elif action == "set_role":
        if not role:
            raise PoolValidationError("动作 set_role 需要提供 role")
        if tags is not None or groups is not None:
            raise PoolValidationError("动作 set_role 不接受 tag_ids / group_ids")
        if role == "me" and len(ids) > 1:
            raise PoolValidationError("批量设为「我的账号」只能选择 1 个账号（我的账号全局唯一）")
    else:
        if tags is not None or groups is not None or role is not None:
            raise PoolValidationError(f"动作 {action} 不接受 tag_ids / group_ids / role")

    skipped: list[dict[str, str]] = []
    cancelled_jobs = 0
    demoted_me_account_id: str | None = None

    with conn.transaction():
        account_rows = conn.execute(
            "SELECT id::text, role, status FROM accounts WHERE id = ANY(%s::uuid[])",
            (ids,),
        ).fetchall()
        existing_accounts = {row[0]: (row[1], row[2]) for row in account_rows}
        missing_accounts = [account_id for account_id in ids if account_id not in existing_accounts]
        if missing_accounts:
            raise PoolNotFoundError("account", missing_accounts)

        if needs_tags:
            tag_rows = conn.execute(
                "SELECT id::text, kind FROM tags WHERE id = ANY(%s::uuid[])",
                (tags,),
            ).fetchall()
            existing_tags = {row[0]: row[1] for row in tag_rows}
            missing_tags = [tag_id for tag_id in tags if tag_id not in existing_tags]
            if missing_tags:
                raise PoolNotFoundError("tag", missing_tags)
            if action == "add_tags" and any(kind != "custom" for kind in existing_tags.values()):
                raise PoolValidationError("批量添加标签仅支持自定义标签（系统标签由系统自动维护）")
        if needs_groups:
            group_rows = conn.execute(
                "SELECT id::text FROM groups WHERE id = ANY(%s::uuid[])",
                (groups,),
            ).fetchall()
            existing_groups = {row[0] for row in group_rows}
            missing_groups = [group_id for group_id in groups if group_id not in existing_groups]
            if missing_groups:
                raise PoolNotFoundError("group", missing_groups)

        affected_ids: set[str] = set()

        if action == "add_tags":
            rows = conn.execute(
                """
                INSERT INTO account_tags (account_id, tag_id, source, confirmed)
                SELECT a_id, t_id, 'manual', true
                FROM unnest(%s::uuid[]) AS a_id
                CROSS JOIN unnest(%s::uuid[]) AS t_id
                ON CONFLICT (account_id, tag_id) DO UPDATE
                    SET source = 'manual', confirmed = true
                    WHERE account_tags.source <> 'manual' OR account_tags.confirmed IS NOT TRUE
                RETURNING account_id::text
                """,
                (ids, tags),
            ).fetchall()
            affected_ids = {row[0] for row in rows}

        elif action == "remove_tags":
            rows = conn.execute(
                """
                DELETE FROM account_tags
                WHERE account_id = ANY(%s::uuid[]) AND tag_id = ANY(%s::uuid[])
                RETURNING account_id::text
                """,
                (ids, tags),
            ).fetchall()
            affected_ids = {row[0] for row in rows}

        elif action == "add_to_groups":
            rows = conn.execute(
                """
                INSERT INTO group_members (group_id, account_id, added_by)
                SELECT g_id, a_id, 'manual'
                FROM unnest(%s::uuid[]) AS g_id
                CROSS JOIN unnest(%s::uuid[]) AS a_id
                ON CONFLICT (group_id, account_id) DO UPDATE
                    SET added_by = 'manual'
                    WHERE group_members.added_by <> 'manual'
                RETURNING account_id::text
                """,
                (groups, ids),
            ).fetchall()
            affected_ids = {row[0] for row in rows}

        elif action == "remove_from_groups":
            rows = conn.execute(
                """
                DELETE FROM group_members
                WHERE group_id = ANY(%s::uuid[]) AND account_id = ANY(%s::uuid[])
                RETURNING account_id::text
                """,
                (groups, ids),
            ).fetchall()
            affected_ids = {row[0] for row in rows}

        elif action == "set_role":
            assert role is not None
            if role == "me":
                demoted = conn.execute(
                    "UPDATE accounts SET role = 'benchmark' WHERE role = 'me' AND id <> %s RETURNING id::text",
                    (ids[0],),
                ).fetchall()
                if demoted:
                    demoted_me_account_id = str(demoted[0][0])
            rows = conn.execute(
                """
                UPDATE accounts SET role = %s
                WHERE id = ANY(%s::uuid[]) AND role <> %s
                RETURNING id::text
                """,
                (role, ids, role),
            ).fetchall()
            affected_ids = {row[0] for row in rows}
            if role == "dropped":
                cancelled_jobs = _cancel_queued_jobs_batch(
                    conn, ids, reason=f"account_dropped: {current.isoformat()}", now=current
                )

        elif action == "pause":
            pausable: list[str] = []
            for account_id in ids:
                account_role, account_status = existing_accounts[account_id]
                if account_role == "dropped":
                    skipped.append({"account_id": account_id, "reason": "dropped"})
                elif account_status == "paused":
                    continue
                elif account_status == "active":
                    pausable.append(account_id)
                else:
                    skipped.append({"account_id": account_id, "reason": f"status_{account_status}"})
            if pausable:
                conn.execute(
                    "UPDATE accounts SET status = 'paused' WHERE id = ANY(%s::uuid[])",
                    (pausable,),
                )
                affected_ids = set(pausable)
                cancelled_jobs = _cancel_queued_jobs_batch(
                    conn, pausable, reason=f"account_paused: {current.isoformat()}", now=current
                )

        elif action == "resume":
            # 批量「恢复」只处理人工暂停（paused）的账号；login_required / error 必须先经
            # /api/accounts/{id}/resume 由用户确认已重新导入登录态后再恢复，避免绕过契约直接撞风控。
            resumable: list[str] = []
            for account_id in ids:
                account_role, account_status = existing_accounts[account_id]
                if account_role == "dropped":
                    skipped.append({"account_id": account_id, "reason": "dropped"})
                elif account_status == "active":
                    continue
                elif account_status == "paused":
                    resumable.append(account_id)
                else:
                    skipped.append({"account_id": account_id, "reason": f"status_{account_status}"})
            if resumable:
                conn.execute(
                    "UPDATE accounts SET status = 'active' WHERE id = ANY(%s::uuid[])",
                    (resumable,),
                )
                affected_ids = set(resumable)

    return {
        "action": action,
        "requested": len(ids),
        "matched": len(ids),
        "affected": len(affected_ids),
        "skipped": skipped,
        "cancelled_jobs": cancelled_jobs,
        "demoted_me_account_id": demoted_me_account_id,
    }
