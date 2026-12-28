"""关键词与订阅词匹配（T4-F4）。

- 存储：赛道关键词在 `tracks.keywords text[]`；用户订阅词在 `keyword_subscriptions`（见迁移 012）。
- 归一化（用于比较）：NFKC（全角→半角等）→ 英文小写 → 常见繁体字→简体字 → 去 `#` 与全部空白。
- 匹配语义：
  - `match_text`（热榜标题等普通文本）：归一化后的**包含匹配**（子串）；
  - `match_topic`（热词/话题等短词）：先**精确相等**，否则退化为包含匹配；
  - 多命中取值：**订阅词优先于赛道关键词**；同类型取**最长**（更具体）的命中词；仍相同按词表序稳定取值。
- 生效时机：
  - 热榜条目：`run_hot_snapshot` 写入快照时匹配并落 `hot_items.matched_keyword`（改/加订阅词或赛道关键词后，**下一批快照**生效）；
  - 热词周报：`get_hot_words` 查询时按当前赛道的赛道关键词 + 全部订阅词匹配并返回 `matched_keyword`（改后**即时**生效）。
- 发布侧：`get_recent_hits` 返回最近 N 小时热榜命中条目，既供站内提示点使用，也作为 P1 推送（webhook/通知）的统一数据源 hook。
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from psycopg import errors as pg_errors

from app.jobs.queue import ensure_utc

MAX_WORD_LENGTH = 30
MAX_TRACK_KEYWORDS = 50
MAX_SUBSCRIPTIONS = 200
_MATCHABLE_RE = re.compile(r"[0-9a-z\u4e00-\u9fff]")

# 常见繁体字 → 简体字（按字符映射，覆盖家居/生活/内容运营高频字；未收录字按原样比较，可按需扩充）
T2S_MAP: dict[str, str] = {
    "裝": "装", "設": "设", "計": "计", "電": "电", "視": "视", "櫥": "橱", "櫃": "柜", "衛": "卫",
    "陽": "阳", "書": "书", "納": "纳", "舊": "旧", "樓": "楼", "風": "风", "熱": "热", "門": "门",
    "廚": "厨", "廳": "厅", "臥": "卧", "燈": "灯", "牆": "墙", "磚": "砖", "價": "价", "報": "报",
    "預": "预", "錢": "钱", "買": "买", "賣": "卖", "這": "这", "個": "个", "裡": "里", "麼": "么",
    "樣": "样", "開": "开", "關": "关", "與": "与", "為": "为", "讓": "让", "從": "从", "點": "点",
    "選": "选", "擇": "择", "對": "对", "於": "于", "後": "后", "進": "进", "還": "还", "過": "过",
    "說": "说", "話": "话", "談": "谈", "評": "评", "測": "测", "試": "试", "級": "级", "優": "优",
    "質": "质", "實": "实", "現": "现", "發": "发", "學": "学", "會": "会", "習": "习", "譜": "谱",
    "營": "营", "養": "养", "運": "运", "動": "动", "減": "减", "親": "亲", "遊": "游", "樂": "乐",
    "寵": "宠", "貓": "猫", "攝": "摄", "機": "机", "車": "车", "數": "数", "碼": "码", "財": "财",
    "經": "经", "場": "场", "資": "资", "訊": "讯", "聞": "闻", "專": "专", "題": "题", "導": "导",
    "網": "网", "頁": "页", "製": "制", "傢": "家", "俬": "私", "陳": "陈", "備": "备",
    "鐘": "钟", "錶": "表", "鏡": "镜", "髮": "发", "膚": "肤", "護": "护", "妝": "妆", "廣": "广",
    "東": "东", "臺": "台", "灣": "湾", "蘇": "苏", "園": "园", "藝": "艺", "術": "术", "館": "馆",
    "飯": "饭", "麵": "面", "湯": "汤", "雞": "鸡", "魚": "鱼", "蝦": "虾", "豬": "猪", "燒": "烧",
    "醬": "酱", "鹽": "盐", "糖": "糖", "餅": "饼", "飲": "饮", "鮮": "鲜", "鍋": "锅", "爐": "炉",
    "兒": "儿", "媽": "妈", "爺": "爷", "奶": "奶", "寶": "宝", "貝": "贝",
}


class KeywordValidationError(ValueError):
    """关键词/订阅词入参不合法。"""


class KeywordConflictError(ValueError):
    """订阅词已存在（归一化后重复）。"""


class KeywordNotFoundError(LookupError):
    """订阅词不存在。"""


class TrackNotFoundError(LookupError):
    """赛道不存在。"""


def normalize_for_match(raw: Any) -> str:
    """归一化匹配形式：NFKC → 小写 → 繁转简 → 去 # 与所有空白。"""
    text = str(raw or "")
    text = text.replace("＃", "#")  # 个别环境 NFKC 不转换全角井号时的兜底
    text = unicodedata.normalize("NFKC", text).lower()
    text = "".join(T2S_MAP.get(ch, ch) for ch in text)
    text = text.replace("#", "")
    text = re.sub(r"\s+", "", text)
    return text


def normalize_display_word(raw: Any, *, field: str = "word") -> str:
    """校验并返回展示形式（NFKC、去首尾 #、折叠空白；保留原始大小写）。"""
    if not isinstance(raw, str):
        raise KeywordValidationError(f"{field} 必须是字符串")
    text = unicodedata.normalize("NFKC", raw).strip()
    text = text.lstrip("#").strip()
    text = re.sub(r"\s+", " ", text)
    if not text:
        raise KeywordValidationError(f"{field} 不能为空")
    if len(text) > MAX_WORD_LENGTH:
        raise KeywordValidationError(f"{field} 不能超过 {MAX_WORD_LENGTH} 个字符")
    if not _MATCHABLE_RE.search(text.lower()):
        raise KeywordValidationError(f"{field} 至少需要包含一个文字或数字")
    if not normalize_for_match(text):
        raise KeywordValidationError(f"{field} 归一化后为空")
    return text


@dataclass(frozen=True)
class KeywordEntry:
    word: str            # 展示/落库形式
    normalized: str      # 归一化匹配形式
    kind: str            # "subscription" | "track"
    priority: int        # 0 = 订阅词（优先），1 = 赛道关键词
    track_id: str | None = None


class KeywordMatcher:
    """按「订阅词优先、同类型最长优先」的顺序做包含/话题匹配。"""

    def __init__(self, entries: Iterable[KeywordEntry]) -> None:
        dedup: dict[tuple[int, str], KeywordEntry] = {}
        for entry in entries:
            if not entry.normalized:
                continue
            dedup.setdefault((entry.priority, entry.normalized), entry)
        self.entries: tuple[KeywordEntry, ...] = tuple(
            sorted(dedup.values(), key=lambda item: (item.priority, -len(item.normalized), item.normalized, item.word))
        )

    def __bool__(self) -> bool:
        return bool(self.entries)

    def match_text(self, text: Any) -> str | None:
        """普通文本（热榜标题等）：归一化后的包含匹配；返回命中的关键词展示形式。"""
        normalized_text = normalize_for_match(text)
        if not normalized_text or not self.entries:
            return None
        for entry in self.entries:
            if entry.normalized in normalized_text:
                return entry.word
        return None

    def match_topic(self, topic: Any) -> str | None:
        """话题/热词：先精确相等，否则退化为包含匹配。"""
        normalized_topic = normalize_for_match(topic)
        if not normalized_topic or not self.entries:
            return None
        for entry in self.entries:
            if entry.normalized == normalized_topic:
                return entry.word
        for entry in self.entries:
            if entry.normalized in normalized_topic:
                return entry.word
        return None


def load_keyword_entries(
    conn: Any,
    *,
    track_id: str | None = None,
    include_subscriptions: bool = True,
    include_tracks: bool = True,
) -> list[KeywordEntry]:
    """加载匹配词表。

    - 订阅词：全部订阅词；
    - 赛道关键词：`track_id` 提供时只取该赛道，否则取所有 `is_active = true` 的赛道（用于全局热榜）。
    """
    entries: list[KeywordEntry] = []
    if include_subscriptions:
        rows = conn.execute("SELECT word FROM keyword_subscriptions ORDER BY created_at ASC, word ASC").fetchall()
        for (word,) in rows:
            normalized = normalize_for_match(word)
            if normalized:
                entries.append(KeywordEntry(str(word), normalized, "subscription", 0, None))
    if include_tracks:
        if track_id:
            rows = conn.execute("SELECT id::text, keywords FROM tracks WHERE id = %s", (track_id,)).fetchall()
        else:
            rows = conn.execute(
                "SELECT id::text, keywords FROM tracks WHERE is_active = true ORDER BY created_at ASC, id ASC"
            ).fetchall()
        for tid, keywords in rows:
            for word in keywords or []:
                normalized = normalize_for_match(word)
                if normalized:
                    entries.append(KeywordEntry(str(word), normalized, "track", 1, str(tid)))
    return entries


def load_matcher(
    conn: Any,
    *,
    track_id: str | None = None,
    include_subscriptions: bool = True,
    include_tracks: bool = True,
) -> KeywordMatcher:
    return KeywordMatcher(
        load_keyword_entries(
            conn,
            track_id=track_id,
            include_subscriptions=include_subscriptions,
            include_tracks=include_tracks,
        )
    )


# --------------------------------------------------------------------------- 订阅词 CRUD


def _subscription_data(row: tuple[Any, ...]) -> dict[str, Any]:
    return {"id": str(row[0]), "word": row[1], "created_at": row[2]}


def _parse_uuid(raw: Any, *, resource: str) -> str:
    try:
        return str(uuid.UUID(str(raw)))
    except (ValueError, AttributeError, TypeError):
        raise KeywordNotFoundError(f"{resource} not found: {raw}") from None


def list_subscriptions(conn: Any) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id::text, word, created_at FROM keyword_subscriptions ORDER BY created_at ASC, word ASC"
    ).fetchall()
    return [_subscription_data(row) for row in rows]


def create_subscription(conn: Any, word: Any) -> dict[str, Any]:
    display = normalize_display_word(word, field="word")
    normalized = normalize_for_match(display)
    count = int(conn.execute("SELECT count(*) FROM keyword_subscriptions").fetchone()[0])
    if count >= MAX_SUBSCRIPTIONS:
        raise KeywordValidationError(f"订阅词最多 {MAX_SUBSCRIPTIONS} 个")
    try:
        row = conn.execute(
            "INSERT INTO keyword_subscriptions (word, normalized) VALUES (%s, %s) RETURNING id::text, word, created_at",
            (display, normalized),
        ).fetchone()
    except pg_errors.UniqueViolation:
        raise KeywordConflictError(f"订阅词已存在：{display}") from None
    return _subscription_data(row)


def update_subscription(conn: Any, subscription_id: Any, word: Any) -> dict[str, Any]:
    normalized_id = _parse_uuid(subscription_id, resource="subscription")
    display = normalize_display_word(word, field="word")
    normalized = normalize_for_match(display)
    try:
        row = conn.execute(
            """
            UPDATE keyword_subscriptions SET word = %s, normalized = %s
            WHERE id = %s
            RETURNING id::text, word, created_at
            """,
            (display, normalized, normalized_id),
        ).fetchone()
    except pg_errors.UniqueViolation:
        raise KeywordConflictError(f"订阅词已存在：{display}") from None
    if row is None:
        raise KeywordNotFoundError(f"subscription not found: {subscription_id}")
    return _subscription_data(row)


def delete_subscription(conn: Any, subscription_id: Any) -> dict[str, Any]:
    normalized_id = _parse_uuid(subscription_id, resource="subscription")
    row = conn.execute("DELETE FROM keyword_subscriptions WHERE id = %s RETURNING id::text", (normalized_id,)).fetchone()
    if row is None:
        raise KeywordNotFoundError(f"subscription not found: {subscription_id}")
    return {"deleted": True, "id": str(row[0])}


# --------------------------------------------------------------------------- 赛道关键词


def _clean_track_keywords(keywords: Any) -> list[str]:
    if keywords is None or isinstance(keywords, (str, bytes)) or not isinstance(keywords, (list, tuple)):
        raise KeywordValidationError("keywords 必须是字符串数组")
    result: list[str] = []
    seen: set[str] = set()
    for raw in keywords:
        display = normalize_display_word(raw, field="keywords")
        normalized = normalize_for_match(display)
        if normalized in seen:
            continue
        seen.add(normalized)
        result.append(display)
    if len(result) > MAX_TRACK_KEYWORDS:
        raise KeywordValidationError(f"赛道关键词最多 {MAX_TRACK_KEYWORDS} 个")
    return result


def list_tracks_with_keywords(conn: Any) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id::text, name, keywords FROM tracks ORDER BY created_at ASC, id ASC"
    ).fetchall()
    return [{"id": str(row[0]), "name": row[1], "keywords": list(row[2] or [])} for row in rows]


def set_track_keywords(conn: Any, track_id: Any, keywords: Any) -> dict[str, Any]:
    try:
        normalized_id = _parse_uuid(track_id, resource="track")
    except KeywordNotFoundError:
        raise TrackNotFoundError(f"track not found: {track_id}") from None
    cleaned = _clean_track_keywords(keywords)
    row = conn.execute(
        "UPDATE tracks SET keywords = %s::text[] WHERE id = %s RETURNING id::text, name, keywords",
        (cleaned, normalized_id),
    ).fetchone()
    if row is None:
        raise TrackNotFoundError(f"track not found: {track_id}")
    return {"track_id": str(row[0]), "track_name": row[1], "keywords": list(row[2] or [])}


def get_keywords_overview(conn: Any) -> dict[str, Any]:
    return {"subscriptions": list_subscriptions(conn), "tracks": list_tracks_with_keywords(conn)}


# --------------------------------------------------------------------------- 最近命中（站内提示点 / P1 推送 hook）


def get_recent_hits(
    conn: Any,
    *,
    hours: int = 24,
    limit: int = 20,
    now: datetime | None = None,
    board_type: str | None = None,
) -> dict[str, Any]:
    """最近 N 小时内匹配到订阅词/赛道关键词的热榜条目（时间倒序），供站内提示与 P1 推送复用。"""
    current = ensure_utc(now)
    hours = max(1, min(int(hours), 168))
    limit = max(1, min(int(limit), 100))
    since = current - timedelta(hours=hours)
    clauses = ["matched_keyword IS NOT NULL", "snapshot_at >= %s", "snapshot_at <= %s"]
    params: list[Any] = [since, current]
    if board_type:
        clauses.append("board_type = %s")
        params.append(board_type)
    where_sql = " AND ".join(clauses)
    total = int(conn.execute(f"SELECT count(*) FROM hot_items WHERE {where_sql}", params).fetchone()[0])
    rows = conn.execute(
        f"""
        SELECT id, board_type, snapshot_at, rank, title, heat, item_url, matched_keyword
        FROM hot_items WHERE {where_sql}
        ORDER BY snapshot_at DESC, rank ASC, id ASC
        LIMIT %s
        """,
        [*params, limit],
    ).fetchall()
    return {
        "hours": hours,
        "limit": limit,
        "total": total,
        "items": [
            {
                "id": int(row[0]),
                "board_type": row[1],
                "snapshot_at": ensure_utc(row[2]).isoformat(),
                "rank": int(row[3]),
                "title": row[4],
                "heat": row[5],
                "item_url": row[6],
                "matched_keyword": row[7],
            }
            for row in rows
        ],
    }


__all__ = [
    "MAX_WORD_LENGTH",
    "MAX_TRACK_KEYWORDS",
    "MAX_SUBSCRIPTIONS",
    "T2S_MAP",
    "KeywordEntry",
    "KeywordMatcher",
    "KeywordValidationError",
    "KeywordConflictError",
    "KeywordNotFoundError",
    "TrackNotFoundError",
    "normalize_for_match",
    "normalize_display_word",
    "load_keyword_entries",
    "load_matcher",
    "list_subscriptions",
    "create_subscription",
    "update_subscription",
    "delete_subscription",
    "list_tracks_with_keywords",
    "set_track_keywords",
    "get_keywords_overview",
    "get_recent_hits",
]
