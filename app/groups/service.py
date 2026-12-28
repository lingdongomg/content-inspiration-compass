"""分组服务（T2-F4）：静态分组 / 智能分组 CRUD、成员维护、规则求值与重算快照。

- 静态分组：成员由用户手动维护（added_by='manual'）；
- 智能分组：按 rule_json 求值得到匹配账号，重算时把匹配结果写入 group_members（added_by='rule'）作为快照；
  人工加入智能分组的账号（added_by='manual'，即“置顶/固定成员”）在重算时保留，不会被规则移除；
- 删除分组只级联删除 group_members，不删除账号或标签。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb

from app.groups.rules import (
    GroupRuleError,
    compile_predicate,
    validate_rule,
)
from app.jobs.queue import ensure_utc
from app.metrics.thresholds import (
    BURST_MIN_SAMPLE,
    BURST_WINDOW_DAYS,
    WEEKLY_FACTOR,
    WORK_METRICS_COMPUTED_SQL,
    WORK_VIRAL_SQL,
)

GROUP_KINDS = ("static", "smart")
ROLE_ORDER = ("me", "benchmark", "cross", "observe", "dropped")
_UNSET: Any = object()


class GroupNotFoundError(LookupError):
    pass


class GroupAccountNotFoundError(LookupError):
    pass


class GroupValidationError(ValueError):
    pass


class GroupDuplicateNameError(ValueError):
    pass


class GroupStateError(ValueError):
    """分组当前类型/状态不允许该操作（如静态分组触发规则重算）。"""


__all__ = [
    "GROUP_KINDS",
    "GroupRuleError",
    "GroupNotFoundError",
    "GroupAccountNotFoundError",
    "GroupValidationError",
    "GroupDuplicateNameError",
    "GroupStateError",
    "validate_rule",
    "evaluate_rule",
    "create_group",
    "list_groups",
    "get_group",
    "update_group",
    "delete_group",
    "add_group_member",
    "remove_group_member",
    "recompute_group",
    "recompute_all_smart_groups",
]


# --------------------------------------------------------------------------- 校验与行映射


def _validate_name(name: Any) -> str:
    if not isinstance(name, str):
        raise GroupValidationError("分组名称必须是字符串")
    cleaned = name.strip()
    if not cleaned or len(cleaned) > 40:
        raise GroupValidationError("分组名称长度需在 1–40 个字符之间")
    return cleaned


def _validate_optional_text(value: Any, *, field: str, max_len: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise GroupValidationError(f"{field} 必须是字符串")
    cleaned = value.strip()
    if len(cleaned) > max_len:
        raise GroupValidationError(f"{field} 不能超过 {max_len} 个字符")
    return cleaned or None


def _validate_color(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise GroupValidationError("color 必须是形如 #RRGGBB 的字符串")
    cleaned = value.strip()
    if not cleaned:
        return None
    if not (len(cleaned) == 7 and cleaned.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in cleaned[1:])):
        raise GroupValidationError("color 必须是形如 #RRGGBB 的十六进制颜色")
    return cleaned.lower()


def _group_keys() -> tuple[str, ...]:
    return (
        "id",
        "name",
        "description",
        "kind",
        "rule_json",
        "color",
        "sort",
        "last_recomputed_at",
        "created_at",
        "updated_at",
        "member_count",
        "manual_count",
        "rule_count",
    )


def _group_columns() -> str:
    return (
        "g.id::text, g.name, g.description, g.kind, g.rule_json, g.color, g.sort, "
        "g.last_recomputed_at, g.created_at, g.updated_at, "
        "COALESCE((SELECT count(*) FROM group_members gm WHERE gm.group_id = g.id), 0)::int, "
        "COALESCE((SELECT count(*) FROM group_members gm WHERE gm.group_id = g.id AND gm.added_by = 'manual'), 0)::int, "
        "COALESCE((SELECT count(*) FROM group_members gm WHERE gm.group_id = g.id AND gm.added_by = 'rule'), 0)::int"
    )


def _group_data(row: tuple[Any, ...]) -> dict[str, Any]:
    return dict(zip(_group_keys(), row))


def _fetch_group(conn: Any, group_id: str, *, lock: bool = False) -> dict[str, Any]:
    sql = f"SELECT {_group_columns()} FROM groups g WHERE g.id = %s"
    if lock:
        sql += " FOR UPDATE OF g"
    row = conn.execute(sql, (group_id,)).fetchone()
    if row is None:
        raise GroupNotFoundError(f"group not found: {group_id}")
    return _group_data(row)


def _ensure_account(conn: Any, account_id: str) -> None:
    exists = conn.execute("SELECT 1 FROM accounts WHERE id = %s", (account_id,)).fetchone()
    if exists is None:
        raise GroupAccountNotFoundError(account_id)


# --------------------------------------------------------------------------- 规则求值


def evaluate_rule(conn: Any, rule: Any, *, now: datetime | None = None) -> list[str]:
    """按规则求值，返回匹配的账号 id 列表（已排除 role='dropped'）。

    - 近 30 天窗口：[now - 30 天, now]；周均更新 = 作品数 × 7 / 30；
    - 爆款率 = 爆款数 / 已计算指标作品数，样本 < BURST_MIN_SAMPLE（5）时为 NULL（与 T2-F3 标签口径一致）；
    - 爆款判定：works.is_viral（T3-F2 指标引擎按 BI ≥ 90 写入，唯一判据）；
    - tag_id 条件只认 confirmed=true 的账号标签（未确认的 AI 建议不参与分组）。
    """
    current = ensure_utc(now)
    compiled = compile_predicate(rule)  # 非法规则抛 GroupRuleError
    since = current - timedelta(days=BURST_WINDOW_DAYS)
    sql = f"""
        WITH metrics AS (
            SELECT a.id AS account_id,
                   a.followers::float8 AS followers,
                   COALESCE(w.posts_30d, 0)::float8 AS posts_30d,
                   (COALESCE(w.posts_30d, 0) * {WEEKLY_FACTOR!r})::float8 AS weekly_posts_30d,
                   CASE WHEN COALESCE(w.sample_30d, 0) >= %s
                        THEN w.viral_30d::float8 / w.sample_30d
                        ELSE NULL END AS burst_rate_30d,
                   a.role AS role,
                   a.track_id AS track_id
            FROM accounts a
            LEFT JOIN (
                SELECT account_id,
                       count(*) AS posts_30d,
                       count(*) FILTER (WHERE {WORK_METRICS_COMPUTED_SQL}) AS sample_30d,
                       count(*) FILTER (WHERE {WORK_VIRAL_SQL}) AS viral_30d
                FROM works
                WHERE publish_time IS NOT NULL AND publish_time >= %s AND publish_time <= %s
                GROUP BY account_id
            ) w ON w.account_id = a.id
            WHERE a.role <> 'dropped'
        )
        SELECT account_id::text
        FROM metrics
        WHERE {compiled.sql}
        ORDER BY account_id
    """
    params: list[Any] = [BURST_MIN_SAMPLE, since, current, *compiled.params]
    return [row[0] for row in conn.execute(sql, params).fetchall()]


# --------------------------------------------------------------------------- 分组 CRUD


def create_group(
    conn: Any,
    *,
    name: str,
    kind: str = "static",
    description: str | None = None,
    color: str | None = None,
    rule: Any = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    if kind not in GROUP_KINDS:
        raise GroupValidationError("kind 只能是 static 或 smart")
    cleaned_name = _validate_name(name)
    cleaned_desc = _validate_optional_text(description, field="description", max_len=200)
    cleaned_color = _validate_color(color)
    normalized_rule: dict[str, Any] | None = None
    if kind == "smart":
        if rule is None:
            raise GroupRuleError("智能分组必须提供 rule")
        normalized_rule = validate_rule(rule)
    elif rule is not None:
        raise GroupRuleError("静态分组不支持 rule（请使用手动成员）")

    try:
        with conn.transaction():
            row = conn.execute(
                """
                INSERT INTO groups (name, description, kind, rule_json, color, sort)
                VALUES (%s, %s, %s, %s, %s, 500)
                RETURNING id::text
                """,
                (
                    cleaned_name,
                    cleaned_desc,
                    kind,
                    Jsonb(normalized_rule) if normalized_rule is not None else None,
                    cleaned_color,
                ),
            ).fetchone()
            group_id = str(row[0])
            if kind == "smart":
                _recompute_smart_in_tx(conn, group_id, now=now)
            return _fetch_group(conn, group_id)
    except pg_errors.UniqueViolation:
        raise GroupDuplicateNameError(f"分组名称已存在：{cleaned_name}") from None


def list_groups(conn: Any) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"""
        SELECT {_group_columns()}
        FROM groups g
        ORDER BY CASE WHEN g.kind = 'smart' THEN 0 ELSE 1 END, g.sort ASC, g.name ASC
        """
    ).fetchall()
    return [_group_data(row) for row in rows]


def _member_list(conn: Any, group_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT a.id::text, a.platform_uid, a.nickname, a.avatar_url, a.douyin_id, a.followers,
               a.role, a.status, a.build_status, a.note, gm.added_by, gm.created_at
        FROM group_members gm
        JOIN accounts a ON a.id = gm.account_id
        WHERE gm.group_id = %s
        ORDER BY CASE WHEN gm.added_by = 'manual' THEN 0 ELSE 1 END,
                 a.followers DESC NULLS LAST, a.nickname ASC NULLS LAST
        """,
        (group_id,),
    ).fetchall()
    keys = (
        "account_id",
        "sec_uid",
        "nickname",
        "avatar_url",
        "douyin_id",
        "followers",
        "role",
        "status",
        "build_status",
        "note",
        "added_by",
        "created_at",
    )
    return [dict(zip(keys, row)) for row in rows]


def _member_stats(members: list[dict[str, Any]]) -> dict[str, Any]:
    role_counts = {role: 0 for role in ROLE_ORDER}
    followers: list[int] = []
    for member in members:
        role = member["role"]
        if role in role_counts:
            role_counts[role] += 1
        if member["followers"] is not None:
            followers.append(int(member["followers"]))
    total_followers = sum(followers)
    return {
        "member_count": len(members),
        "manual_count": sum(1 for m in members if m["added_by"] == "manual"),
        "rule_count": sum(1 for m in members if m["added_by"] == "rule"),
        "role_counts": role_counts,
        "avg_followers": round(total_followers / len(followers), 1) if followers else None,
        "total_followers": total_followers,
    }


def get_group(conn: Any, group_id: str) -> dict[str, Any]:
    group = _fetch_group(conn, group_id)
    members = _member_list(conn, group_id)
    group["members"] = members
    group["stats"] = _member_stats(members)
    return group


def update_group(
    conn: Any,
    group_id: str,
    *,
    name: Any = _UNSET,
    description: Any = _UNSET,
    color: Any = _UNSET,
    rule: Any = _UNSET,
    now: datetime | None = None,
) -> dict[str, Any]:
    with conn.transaction():
        current = _fetch_group(conn, group_id, lock=True)
        fields: dict[str, Any] = {}
        if name is not _UNSET:
            if name is None:
                raise GroupValidationError("分组名称不能为空")
            fields["name"] = _validate_name(name)
        if description is not _UNSET:
            fields["description"] = _validate_optional_text(description, field="description", max_len=200)
        if color is not _UNSET:
            fields["color"] = _validate_color(color)
        rule_changed = False
        if rule is not _UNSET:
            if current["kind"] != "smart":
                raise GroupStateError("静态分组不支持 rule（请使用手动成员）")
            if rule is None:
                raise GroupRuleError("智能分组必须提供 rule")
            fields["rule_json"] = Jsonb(validate_rule(rule))
            rule_changed = True
        if fields:
            assignments = ", ".join(f"{column} = %s" for column in fields)
            try:
                conn.execute(
                    f"UPDATE groups SET {assignments} WHERE id = %s",
                    (*fields.values(), group_id),
                )
            except pg_errors.UniqueViolation:
                raise GroupDuplicateNameError("分组名称已存在") from None
        recomputed = None
        if rule_changed:
            recomputed = _recompute_smart_in_tx(conn, group_id, now=now)
        detail = get_group(conn, group_id)
        if recomputed is not None:
            detail["recomputed"] = recomputed
        return detail


def delete_group(conn: Any, group_id: str) -> dict[str, Any]:
    """删除分组：group_members 外键级联删除；账号、作品与标签均不受影响。"""
    with conn.transaction():
        _fetch_group(conn, group_id, lock=True)
        count = int(
            conn.execute("SELECT count(*) FROM group_members WHERE group_id = %s", (group_id,)).fetchone()[0]
        )
        conn.execute("DELETE FROM groups WHERE id = %s", (group_id,))
    return {"deleted": True, "removed_members": count}


# --------------------------------------------------------------------------- 成员维护


def add_group_member(conn: Any, group_id: str, account_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    """手动加入分组（或把智能分组中的规则成员固定为 manual）。幂等。"""
    with conn.transaction():
        group = _fetch_group(conn, group_id, lock=True)
        _ensure_account(conn, account_id)
        previous = conn.execute(
            "SELECT added_by FROM group_members WHERE group_id = %s AND account_id = %s",
            (group_id, account_id),
        ).fetchone()
        changed = False
        pinned = False
        if previous is None:
            conn.execute(
                "INSERT INTO group_members (group_id, account_id, added_by) VALUES (%s, %s, 'manual')",
                (group_id, account_id),
            )
            changed = True
        elif previous[0] == "rule":
            conn.execute(
                "UPDATE group_members SET added_by = 'manual' WHERE group_id = %s AND account_id = %s",
                (group_id, account_id),
            )
            changed = True
            pinned = True
    return {
        "group_id": group_id,
        "group_kind": group["kind"],
        "account_id": account_id,
        "added_by": "manual",
        "changed": changed,
        "pinned": pinned,
    }


def remove_group_member(conn: Any, group_id: str, account_id: str) -> dict[str, Any]:
    """移除分组成员。对智能分组：若该账号仍满足规则，下次重算会被重新加入规则快照。"""
    with conn.transaction():
        _fetch_group(conn, group_id, lock=True)
        result = conn.execute(
            "DELETE FROM group_members WHERE group_id = %s AND account_id = %s",
            (group_id, account_id),
        )
    return {"group_id": group_id, "account_id": account_id, "removed": bool(result.rowcount)}


# --------------------------------------------------------------------------- 智能分组重算


def _recompute_smart_in_tx(conn: Any, group_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    current = ensure_utc(now)
    row = conn.execute(
        "SELECT kind, rule_json, last_recomputed_at FROM groups WHERE id = %s FOR UPDATE",
        (group_id,),
    ).fetchone()
    if row is None:
        raise GroupNotFoundError(f"group not found: {group_id}")
    kind, stored_rule = row[0], row[1]
    if kind != "smart":
        raise GroupStateError("仅智能分组支持规则重算")
    if not stored_rule:
        raise GroupRuleError("智能分组缺少 rule")
    matched = evaluate_rule(conn, stored_rule, now=current)
    matched_set = set(matched)

    existing_rows = conn.execute(
        "SELECT account_id::text, added_by FROM group_members WHERE group_id = %s",
        (group_id,),
    ).fetchall()
    existing = {aid: added_by for aid, added_by in existing_rows}
    existing_rule = {aid for aid, by in existing.items() if by == "rule"}
    manual_ids = {aid for aid, by in existing.items() if by == "manual"}

    to_remove = sorted(existing_rule - matched_set)
    to_add = sorted(matched_set - set(existing))
    if to_remove:
        conn.execute(
            "DELETE FROM group_members WHERE group_id = %s AND added_by = 'rule' AND account_id = ANY(%s::uuid[])",
            (group_id, to_remove),
        )
    for account_id in to_add:
        conn.execute(
            """
            INSERT INTO group_members (group_id, account_id, added_by)
            VALUES (%s, %s, 'rule')
            ON CONFLICT (group_id, account_id) DO NOTHING
            """,
            (group_id, account_id),
        )
    conn.execute("UPDATE groups SET last_recomputed_at = %s WHERE id = %s", (current, group_id))
    member_count = int(
        conn.execute("SELECT count(*) FROM group_members WHERE group_id = %s", (group_id,)).fetchone()[0]
    )
    return {
        "group_id": group_id,
        "matched": len(matched),
        "added": len(to_add),
        "removed": len(to_remove),
        "manual_kept": len(manual_ids),
        "member_count": member_count,
        "recomputed_at": current,
    }


def recompute_group(conn: Any, group_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    with conn.transaction():
        return _recompute_smart_in_tx(conn, group_id, now=now)


def recompute_all_smart_groups(conn: Any, *, now: datetime | None = None) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id::text FROM groups WHERE kind = 'smart' ORDER BY created_at ASC, id ASC"
    ).fetchall()
    results: list[dict[str, Any]] = []
    for (group_id,) in rows:
        with conn.transaction():
            results.append(_recompute_smart_in_tx(conn, group_id, now=now))
    return results
