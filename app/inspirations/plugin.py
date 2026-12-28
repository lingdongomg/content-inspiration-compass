"""浏览器插件一键入库服务（P1-F2）。

- 规范化 URL（去 fragment、去尾斜杠、scheme/host 小写）；
- 同一规范化 `source_url + page_type` 幂等去重：命中返回已有卡片（created=False）；
- 新卡片复用 `create_inspiration(source_type='manual')`，标签固定带「插件采集」与页面类型标签，
  页面上下文（page_type/title/author/stats/extension_version/ingested_at）写入 `inspirations.plugin_meta`。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Iterable
from urllib.parse import urlsplit, urlunsplit

from app.inspirations.service import (
    ALLOWED_INSIGHT_TYPES,
    MAX_EXCERPT_LEN,
    InspirationValidationError,
    create_inspiration,
)

ALLOWED_PAGE_TYPES = ("work", "comment", "hot_item", "hot_word", "profile", "other")
PAGE_TYPE_TAGS = {
    "work": "作品页",
    "comment": "评论页",
    "hot_item": "热榜条目",
    "hot_word": "热词",
    "profile": "账号主页",
    "other": "其他网页",
}
PLUGIN_SOURCE_TAG = "插件采集"
MAX_URL_LEN = 2048
MAX_TITLE_LEN = 2000
MAX_AUTHOR_LEN = 200
MAX_TAGS = 10
MAX_TAG_LEN = 30
ALLOWED_STAT_KEYS = ("digg", "comment", "collect", "share", "play")

_CARD_COLUMNS = (
    "id::text, source_type, source_id, source_url, excerpt, insight_type, my_judgment, "
    "track_id::text, tags, status, created_at, updated_at, plugin_meta"
)
_CARD_KEYS = (
    "id", "source_type", "source_id", "source_url", "excerpt", "insight_type",
    "my_judgment", "track_id", "tags", "status", "created_at", "updated_at", "plugin_meta",
)


class PluginValidationError(ValueError):
    """插件入库参数不合法（API 层转换为 422）。"""


def _row_to_card(row: tuple[Any, ...]) -> dict[str, Any]:
    data = dict(zip(_CARD_KEYS, row))
    data["tags"] = list(data.get("tags") or [])
    return data


def normalize_url(raw: Any) -> str:
    """校验并规范化插件提交的页面 URL（仅 http/https，≤2048）。"""
    if not isinstance(raw, str) or not raw.strip():
        raise PluginValidationError("url 不能为空")
    text = raw.strip()
    if len(text) > MAX_URL_LEN:
        raise PluginValidationError(f"url 不能超过 {MAX_URL_LEN} 个字符")
    parts = urlsplit(text)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.netloc:
        raise PluginValidationError("url 仅支持 http/https 绝对地址")
    path = parts.path or ""
    if path.endswith("/") and len(path) > 1:
        path = path.rstrip("/")
    normalized = urlunsplit((scheme, parts.netloc.lower(), path, parts.query, ""))
    if len(normalized) > MAX_URL_LEN:
        raise PluginValidationError(f"url 不能超过 {MAX_URL_LEN} 个字符")
    return normalized


def _clean_optional_text(value: Any, *, field: str, max_len: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise PluginValidationError(f"{field} 必须是字符串")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise PluginValidationError(f"{field} 不能超过 {max_len} 个字符")
    return cleaned


def _clean_tags(tags: Iterable[Any] | None) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, (str, bytes)):
        raise PluginValidationError("tags 必须是字符串数组")
    result: list[str] = []
    for raw in tags:
        if not isinstance(raw, str):
            raise PluginValidationError("tags 必须是字符串数组")
        item = raw.strip()
        if not item:
            continue
        if len(item) > MAX_TAG_LEN:
            raise PluginValidationError(f"单个标签不能超过 {MAX_TAG_LEN} 个字符")
        if item not in result:
            result.append(item)
    if len(result) > MAX_TAGS:
        raise PluginValidationError(f"tags 最多 {MAX_TAGS} 个")
    return result


def _clean_stats(stats: Any) -> dict[str, int]:
    if stats is None:
        return {}
    if not isinstance(stats, dict):
        raise PluginValidationError("stats 必须是对象")
    cleaned: dict[str, int] = {}
    for key in ALLOWED_STAT_KEYS:
        if key not in stats or stats[key] is None:
            continue
        value = stats[key]
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            number = int(value)
        elif isinstance(value, str) and value.strip().isdigit():
            number = int(value.strip())
        else:
            continue
        if number >= 0:
            cleaned[key] = number
    return cleaned


def _find_duplicate(conn: Any, url: str, page_type: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"""
        SELECT {_CARD_COLUMNS} FROM inspirations
        WHERE source_type = 'manual' AND source_url = %s AND plugin_meta->>'page_type' = %s
        ORDER BY created_at ASC
        LIMIT 1
        """,
        (url, page_type),
    ).fetchone()
    return _row_to_card(row) if row else None


def ingest_page_context(
    conn: Any,
    payload: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """把插件提交的页面上下文转为灵感卡；返回 {inspiration, created, duplicate_of}。"""
    current = now or datetime.now(timezone.utc)
    if not isinstance(payload, dict):
        raise PluginValidationError("请求体必须是对象")

    page_type = payload.get("page_type") or "other"
    if page_type not in ALLOWED_PAGE_TYPES:
        raise PluginValidationError(f"不支持的 page_type：{page_type!r}（允许：{', '.join(ALLOWED_PAGE_TYPES)}）")
    url = normalize_url(payload.get("url"))
    title = _clean_optional_text(payload.get("title"), field="title", max_len=MAX_TITLE_LEN)
    excerpt = _clean_optional_text(payload.get("excerpt"), field="excerpt", max_len=MAX_EXCERPT_LEN)
    if excerpt is None and title is None:
        raise PluginValidationError("title 与 excerpt 不能同时为空")
    insight_type = payload.get("insight_type") or "topic"
    if insight_type not in ALLOWED_INSIGHT_TYPES:
        raise PluginValidationError(f"不支持的 insight_type：{insight_type!r}")
    author = _clean_optional_text(payload.get("author"), field="author", max_len=MAX_AUTHOR_LEN)
    stats = _clean_stats(payload.get("stats"))
    user_tags = _clean_tags(payload.get("tags"))
    extension_version = None
    if payload.get("extension_version") is not None:
        extension_version = str(payload.get("extension_version"))[:40]

    existing = _find_duplicate(conn, url, page_type)
    if existing is not None:
        return {"inspiration": existing, "created": False, "duplicate_of": existing["id"]}

    tags: list[str] = [PLUGIN_SOURCE_TAG, PAGE_TYPE_TAGS[page_type]]
    for tag in user_tags:
        if tag not in tags:
            tags.append(tag)

    meta = {
        "page_type": page_type,
        "title": title,
        "author": author,
        "stats": stats,
        "extension_version": extension_version,
        "ingested_at": current.isoformat(),
    }
    with conn.transaction():
        try:
            card = create_inspiration(
                conn,
                source_type="manual",
                source_url=url,
                excerpt=excerpt or title,
                insight_type=insight_type,
                tags=tags[:20],
                dedupe=False,
            )
        except InspirationValidationError as exc:
            raise PluginValidationError(str(exc)) from None
        row = conn.execute(
            f"UPDATE inspirations SET plugin_meta = %s::jsonb WHERE id = %s RETURNING {_CARD_COLUMNS}",
            (json.dumps(meta, ensure_ascii=False), card["id"]),
        ).fetchone()
    return {"inspiration": _row_to_card(row), "created": True, "duplicate_of": None}


__all__ = [
    "ALLOWED_PAGE_TYPES",
    "PAGE_TYPE_TAGS",
    "PLUGIN_SOURCE_TAG",
    "PluginValidationError",
    "normalize_url",
    "ingest_page_context",
]