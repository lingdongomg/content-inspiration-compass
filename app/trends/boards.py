"""自建同赛道榜单（T4-F2）：起飞榜 / 低粉爆款榜 / 高互动榜 / 神评榜。

口径（详见 docs/research/T4-F2.md）：

- 起飞榜 `rising`：`rising_score >= 95` 且 `publish_time` 在近 48 小时内，按 `rising_score DESC, publish_time DESC`；
- 低粉爆款榜 `low_fan_viral`：作者当前粉丝数 `< 50000` 且 `viral_index >= 95`，按 `viral_index DESC, engagement DESC`；
- 高互动榜 `high_interaction`：作者粉丝数 `>= 1000`、互动量 `E >= 1000`、点赞 `>= 100` 且 `interaction_rate` 非空，
  按 `interaction_rate DESC, engagement DESC`（下限用于压制 0–1k 极小账号与小样本造成的 IR 虚高）；
- 神评榜 `top_comments`：主评论（`parent_id IS NULL`）、非作者回复、评论点赞 `>= 50` 且 `>= 作品点赞 × 5%`，
  按评论点赞 DESC（与 PRD「神评率」阈值一致，数据依赖 T6 评论采集）；
- 四个榜单都排除 `role='dropped'` 的账号；均支持 `track`（赛道）与 `group`（分组）筛选；
- 榜单实时查询（不物化），结果 = 排名（按排序后的位置 1..N）+ 作品卡片（或评论 + 所属作品卡片）+ 作者已确认标签。

本模块函数不自行开启事务；只做只读查询。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.jobs.queue import ensure_utc
from app.metrics.thresholds import (
    HIGH_INTERACTION_MIN_DIGG,
    HIGH_INTERACTION_MIN_ENGAGEMENT,
    HIGH_INTERACTION_MIN_FOLLOWERS,
    LOW_FAN_FOLLOWERS,
    LOW_FAN_VIRAL_THRESHOLD,
    RISING_BOARD_WINDOW_HOURS,
    RISING_THRESHOLD,
    TOP_COMMENT_MIN_DIGG,
    TOP_COMMENT_WORK_DIGG_RATIO,
)

BOARD_RISING = "rising"
BOARD_LOW_FAN_VIRAL = "low_fan_viral"
BOARD_HIGH_INTERACTION = "high_interaction"
BOARD_TOP_COMMENTS = "top_comments"
BOARD_TYPES = (BOARD_RISING, BOARD_LOW_FAN_VIRAL, BOARD_HIGH_INTERACTION, BOARD_TOP_COMMENTS)

DEFAULT_LIMIT = 50
MAX_LIMIT = 100

BOARD_META: dict[str, dict[str, str]] = {
    BOARD_RISING: {
        "title": "起飞榜",
        "short": "起飞",
        "description": "近 48 小时内起飞指数 ≥ 95 的作品，按起飞指数降序。",
        "criteria": (
            f"条件：rising_score ≥ {RISING_THRESHOLD:g} 且 publish_time 在近 {RISING_BOARD_WINDOW_HOURS} 小时内（含边界）；"
            "排除已弃用账号；排序：rising_score DESC → publish_time DESC → id。"
        ),
    },
    BOARD_LOW_FAN_VIRAL: {
        "title": "低粉爆款榜",
        "short": "低粉爆款",
        "description": "作者粉丝数 < 5w 且爆款指数 ≥ 95 的作品，按爆款指数降序。",
        "criteria": (
            f"条件：作者当前粉丝数 < {LOW_FAN_FOLLOWERS} 且 viral_index ≥ {LOW_FAN_VIRAL_THRESHOLD:g}；"
            "排除已弃用账号；排序：viral_index DESC → engagement DESC → publish_time DESC。"
        ),
    },
    BOARD_HIGH_INTERACTION: {
        "title": "高互动榜",
        "short": "高互动",
        "description": "按互动率 IR 降序，限定最小互动量门槛，适合发掘小账号的大爆款。",
        "criteria": (
            f"条件：粉丝 ≥ {HIGH_INTERACTION_MIN_FOLLOWERS}、互动量 E ≥ {HIGH_INTERACTION_MIN_ENGAGEMENT}、"
            f"点赞 ≥ {HIGH_INTERACTION_MIN_DIGG}，interaction_rate 非空；排除已弃用账号；"
            "排序：interaction_rate DESC → engagement DESC → publish_time DESC。"
        ),
    },
    BOARD_TOP_COMMENTS: {
        "title": "神评榜",
        "short": "神评",
        "description": "进入评论总点赞前列的主评论及其所属作品。",
        "criteria": (
            f"条件：主评论（非回复）、非作者回复、评论点赞 ≥ {TOP_COMMENT_MIN_DIGG} 且 ≥ 作品点赞 × {TOP_COMMENT_WORK_DIGG_RATIO:.0%}；"
            "排除已弃用账号；排序：评论点赞 DESC → 评论时间 DESC → id。"
        ),
    },
}


class BoardQueryError(ValueError):
    """榜单查询参数非法。"""


class BoardNotFoundError(LookupError):
    """未知的榜单类型。"""


@dataclass(frozen=True)
class BoardParams:
    track: str | None = None
    group: str | None = None
    limit: int = DEFAULT_LIMIT


def _parse_uuid_opt(raw: Any, *, field: str) -> str | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return str(uuid.UUID(text))
    except (ValueError, AttributeError, TypeError):
        raise BoardQueryError(f"{field} 不是合法的 UUID：{raw!r}") from None


def parse_board_params(*, track: Any = None, group: Any = None, limit: Any = DEFAULT_LIMIT) -> BoardParams:
    if limit is None or limit == "":
        resolved_limit = DEFAULT_LIMIT
    else:
        try:
            resolved_limit = int(limit)
        except (TypeError, ValueError):
            raise BoardQueryError("limit 必须是整数") from None
    if not (1 <= resolved_limit <= MAX_LIMIT):
        raise BoardQueryError(f"limit 必须在 1–{MAX_LIMIT} 之间")
    return BoardParams(track=_parse_uuid_opt(track, field="track"), group=_parse_uuid_opt(group, field="group"), limit=resolved_limit)


def _insp_lateral() -> str:
    return """
        LEFT JOIN LATERAL (
            SELECT i.id::text AS inspiration_id
            FROM inspirations i
            WHERE i.source_type = 'work' AND i.source_id = w.id::text
            ORDER BY i.created_at DESC
            LIMIT 1
        ) insp ON TRUE
    """


_WORK_COLUMNS = """
    w.id::text AS id, w.platform, w.platform_work_id, w.work_type, w.title, w.description, w.hashtags,
    w.duration_sec, w.publish_time, w.cover_url, w.share_url,
    w.digg, w.comment_count, w.collect_count, w.share_count, w.play_count,
    w.engagement, w.interaction_rate, w.viral_index, w.rising_score,
    w.is_viral, w.is_rising, w.is_low_fan_viral, w.analysis_status, w.analysis_mark, w.is_favorited,
    w.first_seen_at, w.last_synced_at,
    w.account_id::text AS account_id, a.nickname AS author_nickname, a.avatar_url AS author_avatar_url,
    a.followers AS author_followers, a.role AS author_role, insp.inspiration_id AS inspiration_id
"""

_WORK_FROM = f"""
    FROM works w
    JOIN accounts a ON a.id = w.account_id
    {_insp_lateral()}
"""

_COUNT_FROM = "FROM works w JOIN accounts a ON a.id = w.account_id"

_FLOAT_FIELDS = ("interaction_rate", "viral_index", "rising_score")


def _apply_scope(clauses: list[str], params: list[Any], *, track: str | None, group: str | None) -> None:
    if track:
        clauses.append("a.track_id = %s")
        params.append(track)
    if group:
        clauses.append("EXISTS (SELECT 1 FROM group_members gm WHERE gm.account_id = a.id AND gm.group_id = %s)")
        params.append(group)


def _work_board_clause(board_type: str, params: BoardParams, now: datetime) -> tuple[str, list[Any], str]:
    clauses: list[str] = ["a.role <> 'dropped'"]
    values: list[Any] = []
    if board_type == BOARD_RISING:
        clauses.extend(
            [
                "w.rising_score >= %s",
                "w.publish_time IS NOT NULL",
                "w.publish_time >= %s",
                "w.publish_time <= %s",
            ]
        )
        values.extend([RISING_THRESHOLD, now - timedelta(hours=RISING_BOARD_WINDOW_HOURS), now])
        order = "w.rising_score DESC, w.publish_time DESC, w.id ASC"
    elif board_type == BOARD_LOW_FAN_VIRAL:
        clauses.extend(
            [
                "a.followers IS NOT NULL",
                "a.followers < %s",
                "w.viral_index IS NOT NULL",
                "w.viral_index >= %s",
            ]
        )
        values.extend([LOW_FAN_FOLLOWERS, LOW_FAN_VIRAL_THRESHOLD])
        order = "w.viral_index DESC, w.engagement DESC NULLS LAST, w.publish_time DESC NULLS LAST, w.id ASC"
    elif board_type == BOARD_HIGH_INTERACTION:
        clauses.extend(
            [
                "a.followers IS NOT NULL",
                "a.followers >= %s",
                "w.engagement IS NOT NULL",
                "w.engagement >= %s",
                "w.digg >= %s",
                "w.interaction_rate IS NOT NULL",
            ]
        )
        values.extend([HIGH_INTERACTION_MIN_FOLLOWERS, HIGH_INTERACTION_MIN_ENGAGEMENT, HIGH_INTERACTION_MIN_DIGG])
        order = "w.interaction_rate DESC, w.engagement DESC, w.publish_time DESC NULLS LAST, w.id ASC"
    else:  # pragma: no cover - 调用方已校验
        raise BoardNotFoundError(board_type)
    _apply_scope(clauses, values, track=params.track, group=params.group)
    return " WHERE " + " AND ".join(clauses), values, order


def _top_comments_clause(params: BoardParams) -> tuple[str, list[Any], str]:
    clauses: list[str] = [
        "a.role <> 'dropped'",
        "c.parent_id IS NULL",
        "c.is_author_reply = false",
        "c.digg_count >= %s",
        "c.digg_count >= w.digg * %s",
    ]
    values: list[Any] = [TOP_COMMENT_MIN_DIGG, TOP_COMMENT_WORK_DIGG_RATIO]
    _apply_scope(clauses, values, track=params.track, group=params.group)
    order = "c.digg_count DESC, c.publish_time DESC NULLS LAST, c.id ASC"
    return " WHERE " + " AND ".join(clauses), values, order


def _shape_work(row: dict[str, Any]) -> dict[str, Any]:
    work = dict(row)
    for field in _FLOAT_FIELDS:
        value = work.get(field)
        work[field] = float(value) if value is not None else None
    if work.get("engagement") is not None:
        work["engagement"] = int(work["engagement"])
    inspiration_id = work.pop("inspiration_id", None)
    work["has_inspiration"] = inspiration_id is not None
    work["inspiration_id"] = inspiration_id
    work["author"] = {
        "id": work.pop("account_id", None),
        "nickname": work.pop("author_nickname", None),
        "avatar_url": work.pop("author_avatar_url", None),
        "followers": work.pop("author_followers", None),
        "role": work.pop("author_role", None),
    }
    return work


def _shape_comment(row: dict[str, Any]) -> dict[str, Any]:
    work_digg = row.get("digg")
    comment_digg = int(row.get("comment_digg_count") or 0)
    ratio = round(comment_digg / int(work_digg), 4) if work_digg else None
    return {
        "id": row.get("comment_id"),
        "platform_comment_id": row.get("comment_platform_comment_id"),
        "content": row.get("comment_content"),
        "digg_count": comment_digg,
        "reply_count": int(row.get("comment_reply_count") or 0),
        "author_name": row.get("comment_author_name"),
        "publish_time": row.get("comment_publish_time"),
        "ratio_to_work_digg": ratio,
    }


def _strip_comment_columns(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if not key.startswith("comment_")}


def _attach_tags(conn: Any, works: list[dict[str, Any]]) -> None:
    account_ids = sorted({work["author"]["id"] for work in works if work.get("author", {}).get("id")})
    if not account_ids:
        for work in works:
            work["tags"] = []
        return
    rows = conn.execute(
        """
        SELECT at.account_id::text, tg.id::text, tg.name, tg.kind, tg.category, tg.color
        FROM account_tags at
        JOIN tags tg ON tg.id = at.tag_id
        WHERE at.account_id = ANY(%s::uuid[]) AND at.confirmed
        ORDER BY at.account_id, CASE WHEN tg.kind = 'system' THEN 0 ELSE 1 END, tg.sort ASC, tg.name ASC
        """,
        (account_ids,),
    ).fetchall()
    by_account: dict[str, list[dict[str, Any]]] = {}
    for account_id, tag_id, name, kind, category, color in rows:
        by_account.setdefault(str(account_id), []).append(
            {"id": str(tag_id), "name": name, "kind": kind, "category": category, "color": color}
        )
    for work in works:
        work["tags"] = by_account.get(work["author"]["id"], [])


def get_trend_board(
    conn: Any,
    board_type: str,
    *,
    track: str | None = None,
    group: str | None = None,
    limit: int = DEFAULT_LIMIT,
    now: datetime | None = None,
) -> dict[str, Any]:
    """查询一个自建榜（实时 SQL，不物化）。未知榜单抛 BoardNotFoundError；参数非法抛 BoardQueryError。"""
    if board_type not in BOARD_META:
        raise BoardNotFoundError(board_type)
    params = parse_board_params(track=track, group=group, limit=limit)
    current = ensure_utc(now)
    meta = BOARD_META[board_type]

    items: list[dict[str, Any]] = []
    if board_type == BOARD_TOP_COMMENTS:
        where_sql, values, order_sql = _top_comments_clause(params)
        count_from = "FROM comments c JOIN works w ON w.id = c.work_id JOIN accounts a ON a.id = w.account_id"
        total = int(conn.execute(f"SELECT count(*) {count_from} {where_sql}", values).fetchone()[0])
        cursor = conn.execute(
            f"""
            SELECT c.id::text AS comment_id, c.platform_comment_id AS comment_platform_comment_id,
                   c.content AS comment_content, c.digg_count AS comment_digg_count,
                   c.reply_count AS comment_reply_count, c.author_name AS comment_author_name,
                   c.publish_time AS comment_publish_time,
                   {_WORK_COLUMNS}
            FROM comments c
            JOIN works w ON w.id = c.work_id
            JOIN accounts a ON a.id = w.account_id
            {_insp_lateral()}
            {where_sql}
            ORDER BY {order_sql}
            LIMIT %s
            """,
            [*values, params.limit],
        )
        columns = [desc.name for desc in cursor.description]
        works: list[dict[str, Any]] = []
        for row in cursor.fetchall():
            row_dict = dict(zip(columns, row))
            comment = _shape_comment(row_dict)
            work = _shape_work(_strip_comment_columns(row_dict))
            works.append(work)
            items.append({"kind": "comment", "work": work, "comment": comment})
        _attach_tags(conn, works)
    else:
        where_sql, values, order_sql = _work_board_clause(board_type, params, current)
        total = int(conn.execute(f"SELECT count(*) {_COUNT_FROM} {where_sql}", values).fetchone()[0])
        cursor = conn.execute(
            f"SELECT {_WORK_COLUMNS} {_WORK_FROM} {where_sql} ORDER BY {order_sql} LIMIT %s",
            [*values, params.limit],
        )
        columns = [desc.name for desc in cursor.description]
        works = []
        for row in cursor.fetchall():
            work = _shape_work(dict(zip(columns, row)))
            works.append(work)
            items.append({"kind": "work", "work": work, "comment": None})
        _attach_tags(conn, works)

    for index, item in enumerate(items, start=1):
        item["rank"] = index

    return {
        "board": board_type,
        "title": meta["title"],
        "description": meta["description"],
        "criteria": meta["criteria"],
        "generated_at": current.isoformat(),
        "total": total,
        "limit": params.limit,
        "filters": {"track": params.track, "group": params.group},
        "items": items,
    }


def get_board_options(conn: Any) -> dict[str, Any]:
    """自建榜元信息 + 筛选候选（赛道、分组）。"""
    track_rows = conn.execute("SELECT id::text, name FROM tracks ORDER BY created_at ASC, name ASC").fetchall()
    group_rows = conn.execute(
        "SELECT id::text, name, kind FROM groups ORDER BY kind ASC, name ASC"
    ).fetchall()
    return {
        "boards": [
            {
                "type": board_type,
                "title": BOARD_META[board_type]["title"],
                "short": BOARD_META[board_type]["short"],
                "description": BOARD_META[board_type]["description"],
                "criteria": BOARD_META[board_type]["criteria"],
            }
            for board_type in BOARD_TYPES
        ],
        "tracks": [{"id": row[0], "name": row[1]} for row in track_rows],
        "groups": [{"id": row[0], "name": row[1], "kind": row[2]} for row in group_rows],
    }


__all__ = [
    "BOARD_RISING",
    "BOARD_LOW_FAN_VIRAL",
    "BOARD_HIGH_INTERACTION",
    "BOARD_TOP_COMMENTS",
    "BOARD_TYPES",
    "BOARD_META",
    "BoardParams",
    "BoardQueryError",
    "BoardNotFoundError",
    "parse_board_params",
    "get_trend_board",
    "get_board_options",
]
