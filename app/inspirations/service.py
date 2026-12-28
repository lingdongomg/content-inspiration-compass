"""灵感卡统一创建服务（T3-F5 起；T7-F2 跨来源统一创建复用此入口）。

- `create_inspiration`：校验来源类型与来源实体存在性 → 生成摘录/来源链接/赛道默认值 → 同
  `(source_type, source_id, insight_type)` 去重（返回已有卡片并标记 duplicate）→ 写 inspirations；
- `create_work_inspiration`：从作品创建灵感卡，并在同一事务内把 `works.analysis_mark` 回填为 `referenced`；
- 来源存在性校验（防止脏引用）：work → works.id；comment → comments.id；hot_item → hot_items.id；
  hot_word → hot_words.word；manual 无需来源。
- 本模块函数不自行开启事务，由调用方（API handler / 任务）控制事务边界。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Iterable
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from app.works.detail import get_work_source

SHANGHAI = ZoneInfo("Asia/Shanghai")

ALLOWED_SOURCE_TYPES = ("work", "comment", "hot_item", "hot_word", "manual")
ALLOWED_INSIGHT_TYPES = ("topic", "hook", "structure", "golden_line", "demand", "counter_example", "other")
MAX_EXCERPT_LEN = 2000
MAX_JUDGMENT_LEN = 1000
MAX_TAGS = 20
MAX_TAG_LEN = 30
DEFAULT_EXCERPT_LEN = 200

_CARD_COLUMNS = (
    "id::text, source_type, source_id, source_url, excerpt, insight_type, my_judgment, "
    "track_id::text, tags, status, created_at, updated_at"
)
_CARD_KEYS = (
    "id", "source_type", "source_id", "source_url", "excerpt", "insight_type",
    "my_judgment", "track_id", "tags", "status", "created_at", "updated_at",
)


class InspirationValidationError(ValueError):
    """灵感卡入参不合法。"""


class InspirationSourceNotFound(LookupError):
    """来源实体不存在（source_id 无效）。"""


def _row_to_card(row: tuple[Any, ...]) -> dict[str, Any]:
    data = dict(zip(_CARD_KEYS, row))
    data["tags"] = list(data.get("tags") or [])
    return data


def _clean_text(value: Any, *, field: str, max_len: int, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise InspirationValidationError(f"{field} 不能为空")
        return None
    if not isinstance(value, str):
        raise InspirationValidationError(f"{field} 必须是字符串")
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise InspirationValidationError(f"{field} 不能为空")
        return None
    if len(cleaned) > max_len:
        raise InspirationValidationError(f"{field} 不能超过 {max_len} 个字符")
    return cleaned


def _clean_tags(tags: Iterable[Any] | None) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        raise InspirationValidationError("tags 必须是字符串数组")
    result: list[str] = []
    for raw in tags:
        if not isinstance(raw, str):
            raise InspirationValidationError("tags 必须是字符串数组")
        item = raw.strip()
        if not item:
            continue
        if len(item) > MAX_TAG_LEN:
            raise InspirationValidationError(f"单个标签不能超过 {MAX_TAG_LEN} 个字符")
        if item not in result:
            result.append(item)
    if len(result) > MAX_TAGS:
        raise InspirationValidationError(f"标签最多 {MAX_TAGS} 个")
    return result


def _clean_track_id(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        raise InspirationValidationError(f"track_id 不是合法的 UUID：{value!r}") from None


def _truncate(text: str | None, limit: int) -> str | None:
    if text is None:
        return None
    cleaned = text.strip()
    if not cleaned:
        return None
    return cleaned[:limit]


def _resolve_work(conn: Any, source_id: str) -> dict[str, Any]:
    try:
        normalized = str(uuid.UUID(source_id))
    except (ValueError, AttributeError, TypeError):
        raise InspirationSourceNotFound(f"work not found: {source_id}") from None
    info = get_work_source(conn, normalized)
    if info is None:
        raise InspirationSourceNotFound(f"work not found: {source_id}")
    excerpt = _truncate(info["description"] or info["title"], DEFAULT_EXCERPT_LEN)
    platform = info["platform"] or "douyin"
    work_id = info["platform_work_id"]
    if platform == "douyin" and work_id:
        default_url = f"https://www.douyin.com/video/{work_id}"
    else:
        default_url = None
    return {
        "source_id": normalized,
        "source_url": info["share_url"] or default_url,
        "excerpt": excerpt,
        "track_id": info["track_id"],
    }


def _resolve_comment(conn: Any, source_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT id::text, content, work_id::text FROM comments WHERE id::text = %s",
        (source_id,),
    ).fetchone()
    if row is None:
        raise InspirationSourceNotFound(f"comment not found: {source_id}")
    return {
        "source_id": row[0],
        "source_url": None,
        "excerpt": _truncate(row[1], DEFAULT_EXCERPT_LEN),
        "track_id": None,
    }


def _hot_item_backlink(snapshot_at: Any, board_type: Any = "trending") -> str | None:
    """热榜条目没有原文链接时的站内回链：按本地日 + 槽位定位到热榜看板的对应批次。"""
    if not isinstance(snapshot_at, datetime):
        return None
    dt = snapshot_at if snapshot_at.tzinfo is not None else snapshot_at.replace(tzinfo=timezone.utc)
    dt_utc = dt.astimezone(timezone.utc)
    local_date = dt_utc.astimezone(SHANGHAI).date().isoformat()
    query = urlencode({"tab": "hot", "date": local_date, "slot": dt_utc.isoformat()})
    return f"/trends?{query}"


def _resolve_hot_item(conn: Any, source_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT id::text, title, item_url, snapshot_at, board_type FROM hot_items WHERE id::text = %s",
        (source_id,),
    ).fetchone()
    if row is None:
        raise InspirationSourceNotFound(f"hot_item not found: {source_id}")
    return {
        "source_id": row[0],
        # 优先原文链接（平台条目 URL）；缺失时回链站内热榜看板对应批次（date + slot）
        "source_url": row[2] or _hot_item_backlink(row[3], row[4]),
        "excerpt": _truncate(row[1], DEFAULT_EXCERPT_LEN),
        "track_id": None,
    }


def _resolve_hot_word(conn: Any, source_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT word, track_id::text FROM hot_words WHERE word = %s ORDER BY stat_week DESC LIMIT 1",
        (source_id,),
    ).fetchone()
    if row is None:
        raise InspirationSourceNotFound(f"hot_word not found: {source_id}")
    return {
        "source_id": row[0],
        # 站内回链：热词页 + 高亮该词（T4-F3 热词页读取 ?word= 做高亮）
        "source_url": f"/trends?tab=words&word={quote(row[0])}",
        "excerpt": _truncate(row[0], DEFAULT_EXCERPT_LEN),
        "track_id": row[1],
    }


_RESOLVERS = {
    "work": _resolve_work,
    "comment": _resolve_comment,
    "hot_item": _resolve_hot_item,
    "hot_word": _resolve_hot_word,
}


def get_inspiration(conn: Any, inspiration_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {_CARD_COLUMNS} FROM inspirations WHERE id = %s",
        (inspiration_id,),
    ).fetchone()
    return _row_to_card(row) if row else None


def create_inspiration(
    conn: Any,
    *,
    source_type: str,
    source_id: Any = None,
    source_url: str | None = None,
    excerpt: str | None = None,
    insight_type: str | None = None,
    my_judgment: str | None = None,
    track_id: Any = None,
    tags: Iterable[Any] | None = None,
    dedupe: bool = True,
) -> dict[str, Any]:
    """创建灵感卡（或命中同来源同类型去重返回已有卡片）。

    返回卡片字段 + `created`（本次是否新建）+ `duplicate`（是否命中已有卡片）。
    """
    if source_type not in ALLOWED_SOURCE_TYPES:
        raise InspirationValidationError(
            f"不支持的来源类型：{source_type!r}（允许：{', '.join(ALLOWED_SOURCE_TYPES)}）"
        )
    resolved_insight = insight_type or "topic"
    if resolved_insight not in ALLOWED_INSIGHT_TYPES:
        raise InspirationValidationError(
            f"不支持的灵感类型：{resolved_insight!r}（允许：{', '.join(ALLOWED_INSIGHT_TYPES)}）"
        )
    cleaned_url = _clean_text(source_url, field="source_url", max_len=2000)
    cleaned_excerpt = _clean_text(excerpt, field="excerpt", max_len=MAX_EXCERPT_LEN)
    cleaned_judgment = _clean_text(my_judgment, field="my_judgment", max_len=MAX_JUDGMENT_LEN)
    cleaned_tags = _clean_tags(tags)
    cleaned_track = _clean_track_id(track_id)
    if cleaned_track is not None:
        track_exists = conn.execute("SELECT 1 FROM tracks WHERE id = %s", (cleaned_track,)).fetchone()
        if track_exists is None:
            raise InspirationValidationError(f"track_id 不存在：{track_id}")

    if source_type == "manual":
        if source_id not in (None, ""):
            raise InspirationValidationError("manual 来源不接受 source_id")
        normalized_source_id: str | None = None
    else:
        if source_id is None or not str(source_id).strip():
            raise InspirationValidationError(f"{source_type} 来源必须提供 source_id")
        raw_source_id = str(source_id).strip()

        # 去重优先：同一来源 + 同一灵感类型已有卡片 → 直接返回（不校验去重后是否还存在；来源可能已被删）
        if dedupe:
            existing = conn.execute(
                f"""
                SELECT {_CARD_COLUMNS} FROM inspirations
                WHERE source_type = %s AND source_id = %s AND insight_type = %s
                ORDER BY created_at ASC
                LIMIT 1
                """,
                (source_type, raw_source_id, resolved_insight),
            ).fetchone()
            if existing is not None:
                card = _row_to_card(existing)
                card.update({"created": False, "duplicate": True})
                return card

        resolved = _RESOLVERS[source_type](conn, raw_source_id)
        normalized_source_id = resolved["source_id"]
        if cleaned_url is None:
            cleaned_url = resolved["source_url"]
        if cleaned_excerpt is None:
            cleaned_excerpt = resolved["excerpt"]
        if cleaned_track is None:
            cleaned_track = resolved["track_id"]

    row = conn.execute(
        f"""
        INSERT INTO inspirations
            (source_type, source_id, source_url, excerpt, insight_type, my_judgment, track_id, tags)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING {_CARD_COLUMNS}
        """,
        (
            source_type,
            normalized_source_id,
            cleaned_url,
            cleaned_excerpt,
            resolved_insight,
            cleaned_judgment,
            cleaned_track,
            cleaned_tags,
        ),
    ).fetchone()
    card = _row_to_card(row)
    card.update({"created": True, "duplicate": False})
    return card


def create_work_inspiration(
    conn: Any,
    work_id: str,
    *,
    insight_type: str | None = None,
    excerpt: str | None = None,
    my_judgment: str | None = None,
    tags: Iterable[Any] | None = None,
) -> dict[str, Any]:
    """从作品创建灵感卡并回填作品拆解标记为 referenced；调用方负责事务。"""
    card = create_inspiration(
        conn,
        source_type="work",
        source_id=work_id,
        excerpt=excerpt,
        insight_type=insight_type,
        my_judgment=my_judgment,
        tags=tags,
    )
    conn.execute("UPDATE works SET analysis_mark = 'referenced' WHERE id = %s", (card["source_id"],))
    marks_row = conn.execute(
        "SELECT is_favorited, analysis_mark FROM works WHERE id = %s", (card["source_id"],)
    ).fetchone()
    card["work_marks"] = {
        "is_favorited": bool(marks_row[0]) if marks_row else False,
        "analysis_mark": marks_row[1] if marks_row else "referenced",
    }
    return card


__all__ = [
    "ALLOWED_SOURCE_TYPES",
    "ALLOWED_INSIGHT_TYPES",
    "InspirationValidationError",
    "InspirationSourceNotFound",
    "get_inspiration",
    "create_inspiration",
    "create_work_inspiration",
]
