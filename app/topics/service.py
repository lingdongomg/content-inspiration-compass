"""选题卡服务（T7-F3/F4/F5）：合并创建与来源链、看板、受校验状态迁移、我的作品关联与审计。"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any, Iterable

from app.inspirations import service as inspiration_service

PENDING = "backlog"
PLANNED = "planned"
SCRIPTING = "scripting"
PUBLISHED = "published"
REVIEWED = "reviewed"
DROPPED = "dropped"

STATUS_ORDER = (PENDING, PLANNED, SCRIPTING, PUBLISHED, REVIEWED, DROPPED)
STATUS_LABELS = {
    PENDING: "待评估",
    PLANNED: "已排期",
    SCRIPTING: "脚本中",
    PUBLISHED: "已发布",
    REVIEWED: "已复盘",
    DROPPED: "已放弃",
}
#: 合法状态迁移（已复盘 / 已放弃为终态）
TRANSITIONS: dict[str, tuple[str, ...]] = {
    PENDING: (PLANNED, DROPPED),
    PLANNED: (SCRIPTING, DROPPED),
    SCRIPTING: (PUBLISHED, DROPPED),
    PUBLISHED: (REVIEWED,),
    REVIEWED: (),
    DROPPED: (),
}
UNLINKED_WARNING = "尚未关联我的作品，发布后将无法自动对比数据"

MAX_TITLE_CANDIDATES = 5
MAX_TITLE_LEN = 100
MAX_ANGLE_LEN = 500
MAX_AUDIENCE_LEN = 300
MAX_HIGHLIGHT_LEN = 300
MAX_REFERENCE_WORKS = 20

_TOPIC_COLUMNS = (
    "id::text, title_candidates, angle, audience, expected_highlight, reference_work_ids, status, "
    "planned_date, published_at, my_work_id::text, track_id::text, created_at, updated_at"
)
_TOPIC_KEYS = (
    "id", "title_candidates", "angle", "audience", "expected_highlight", "reference_work_ids", "status",
    "planned_date", "published_at", "my_work_id", "track_id", "created_at", "updated_at",
)


class TopicValidationError(ValueError):
    """选题卡入参不合法。"""


class TopicNotFound(LookupError):
    """选题卡不存在。"""


class TopicTransitionError(ValueError):
    """非法状态迁移。"""

    def __init__(self, from_status: str, to_status: str, allowed: tuple[str, ...]) -> None:
        self.from_status = from_status
        self.to_status = to_status
        self.allowed = list(allowed)
        super().__init__(
            f"不能从「{STATUS_LABELS.get(from_status, from_status)}」直接变为「{STATUS_LABELS.get(to_status, to_status)}」；"
            f"允许的下一状态：{('、'.join(STATUS_LABELS[s] for s in allowed)) or '无（终态）'}"
        )


def _clean_text(value: Any, *, field: str, max_len: int, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise TopicValidationError(f"{field} 不能为空")
        return None
    if not isinstance(value, str):
        raise TopicValidationError(f"{field} 必须是字符串")
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise TopicValidationError(f"{field} 不能为空")
        return None
    if len(cleaned) > max_len:
        raise TopicValidationError(f"{field} 不能超过 {max_len} 个字符")
    return cleaned


def _clean_titles(values: Any) -> list[str]:
    if not isinstance(values, (list, tuple)):
        raise TopicValidationError("title_candidates 必须是字符串数组")
    result: list[str] = []
    for raw in values:
        if not isinstance(raw, str):
            raise TopicValidationError("title_candidates 必须是字符串数组")
        item = raw.strip()
        if not item:
            continue
        if len(item) > MAX_TITLE_LEN:
            raise TopicValidationError(f"单个标题候选不能超过 {MAX_TITLE_LEN} 个字符")
        if item not in result:
            result.append(item)
    if not result:
        raise TopicValidationError("至少填写 1 个标题候选")
    if len(result) > MAX_TITLE_CANDIDATES:
        raise TopicValidationError(f"标题候选最多 {MAX_TITLE_CANDIDATES} 个")
    return result


def _clean_uuid_list(values: Any, *, field: str, max_items: int) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        raise TopicValidationError(f"{field} 必须是 UUID 数组")
    result: list[str] = []
    for raw in values:
        try:
            normalized = str(uuid.UUID(str(raw)))
        except (ValueError, AttributeError, TypeError):
            raise TopicValidationError(f"{field} 包含非法 UUID：{raw!r}") from None
        if normalized not in result:
            result.append(normalized)
    if len(result) > max_items:
        raise TopicValidationError(f"{field} 最多 {max_items} 个")
    return result


def _parse_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise TopicValidationError("planned_date 必须是 YYYY-MM-DD 日期")
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise TopicValidationError("planned_date 必须是 YYYY-MM-DD 日期") from None


def _parse_datetime(value: Any, *, field: str) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str):
        raise TopicValidationError(f"{field} 必须是 ISO8601 时间")
    text = value.strip().replace("/", "-")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise TopicValidationError(f"{field} 必须是 ISO8601 时间") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _row_to_topic(row: tuple[Any, ...]) -> dict[str, Any]:
    data = dict(zip(_TOPIC_KEYS, row))
    data["title_candidates"] = list(data.get("title_candidates") or [])
    data["reference_work_ids"] = [str(item) for item in (data.get("reference_work_ids") or [])]
    data["status_label"] = STATUS_LABELS.get(data["status"], data["status"])
    data["allowed_transitions"] = list(TRANSITIONS.get(data["status"], ()))
    data["allowed_transitions_labels"] = [STATUS_LABELS[s] for s in data["allowed_transitions"]]
    for key in ("published_at", "created_at", "updated_at"):
        value = data.get(key)
        if isinstance(value, datetime):
            data[key] = (value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()
    planned = data.get("planned_date")
    if isinstance(planned, date) and not isinstance(planned, datetime):
        data["planned_date"] = planned.isoformat()
    return data


def _log_activity(conn: Any, entity_type: str, entity_id: str, action: str, detail: dict[str, Any], now: datetime) -> None:
    import json

    conn.execute(
        "INSERT INTO activity_logs (entity_type, entity_id, action, detail, created_at) VALUES (%s, %s, %s, %s::jsonb, %s)",
        (entity_type, entity_id, action, json.dumps(detail, ensure_ascii=False), now),
    )


def _validate_reference_works(conn: Any, ids: list[str]) -> None:
    if not ids:
        return
    rows = conn.execute("SELECT id::text FROM works WHERE id::text = ANY(%s)", (ids,)).fetchall()
    found = {row[0] for row in rows}
    missing = [item for item in ids if item not in found]
    if missing:
        raise TopicValidationError(f"reference_work_ids 包含不存在的作品：{', '.join(missing[:3])}")


def _validate_inspirations(conn: Any, ids: list[str]) -> None:
    if not ids:
        return
    rows = conn.execute("SELECT id::text FROM inspirations WHERE id::text = ANY(%s)", (ids,)).fetchall()
    found = {row[0] for row in rows}
    missing = [item for item in ids if item not in found]
    if missing:
        raise TopicValidationError(f"inspiration_ids 包含不存在的灵感卡：{', '.join(missing[:3])}")


def _validate_my_works(conn: Any, ids: list[str]) -> None:
    if not ids:
        return
    rows = conn.execute("SELECT id::text FROM my_works WHERE id::text = ANY(%s)", (ids,)).fetchall()
    found = {row[0] for row in rows}
    missing = [item for item in ids if item not in found]
    if missing:
        raise TopicValidationError(f"my_work_ids 包含不存在的我的作品：{', '.join(missing[:3])}")


def _linked_my_works(conn: Any, topic_id: str, primary_id: str | None = None) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT m.id::text, m.title, m.platform_work_id, m.publish_time, m.play_count, m.digg_count
        FROM topic_my_works tm JOIN my_works m ON m.id = tm.my_work_id
        WHERE tm.topic_id = %s
        ORDER BY (m.id::text = %s) DESC, tm.created_at ASC, m.id ASC
        """,
        (topic_id, primary_id or ""),
    ).fetchall()
    items = [
        {
            "id": row[0],
            "title": row[1],
            "platform_work_id": row[2],
            "publish_time": row[3],
            "play_count": int(row[4]) if row[4] is not None else None,
            "digg_count": int(row[5]) if row[5] is not None else None,
        }
        for row in rows
    ]
    if not items and primary_id:
        row = conn.execute(
            "SELECT id::text, title, platform_work_id, publish_time, play_count, digg_count FROM my_works WHERE id = %s",
            (primary_id,),
        ).fetchone()
        if row is not None:
            items.append(
                {
                    "id": row[0],
                    "title": row[1],
                    "platform_work_id": row[2],
                    "publish_time": row[3],
                    "play_count": int(row[4]) if row[4] is not None else None,
                    "digg_count": int(row[5]) if row[5] is not None else None,
                }
            )
    return items


# --------------------------------------------------------------------------- 来源链


def _resolve_source(conn: Any, source_type: str, source_id: str | None) -> dict[str, Any] | None:
    if not source_id:
        return None
    if source_type == "work":
        row = conn.execute(
            "SELECT id::text, title, description, platform_work_id FROM works WHERE id::text = %s", (source_id,)
        ).fetchone()
        if row is None:
            return None
        return {
            "type": "work",
            "label": "作品",
            "title": row[1] or row[2] or row[3],
            "href": f"/works/{row[0]}",
            "external": False,
        }
    if source_type == "comment":
        row = conn.execute(
            "SELECT c.id::text, c.content, c.work_id::text FROM comments c WHERE c.id::text = %s", (source_id,)
        ).fetchone()
        if row is None:
            return None
        return {
            "type": "comment",
            "label": "评论",
            "title": (row[1] or "")[:120],
            "href": f"/works/{row[2]}",
            "external": False,
        }
    if source_type == "hot_item":
        row = conn.execute("SELECT id::text, title, item_url FROM hot_items WHERE id::text = %s", (source_id,)).fetchone()
        if row is None:
            return None
        return {
            "type": "hot_item",
            "label": "热榜",
            "title": row[1],
            "href": row[2] or "/trends?tab=hot",
            "external": bool(row[2]),
        }
    if source_type == "hot_word":
        row = conn.execute("SELECT word FROM hot_words WHERE word = %s ORDER BY stat_week DESC LIMIT 1", (source_id,)).fetchone()
        if row is None:
            return None
        from urllib.parse import quote

        return {
            "type": "hot_word",
            "label": "热词",
            "title": row[0],
            "href": f"/trends?tab=words&word={quote(row[0])}",
            "external": False,
        }
    return None


def _enrich_inspiration(conn: Any, card: dict[str, Any]) -> dict[str, Any]:
    enriched = dict(card)
    enriched["source_resolved"] = _resolve_source(conn, card.get("source_type"), card.get("source_id"))
    return enriched


def get_topic(conn: Any, topic_id: str) -> dict[str, Any] | None:
    row = conn.execute(f"SELECT {_TOPIC_COLUMNS} FROM topics WHERE id = %s", (topic_id,)).fetchone()
    if row is None:
        return None
    topic = _row_to_topic(row)
    insp_rows = conn.execute(
        """
        SELECT i.id::text, i.source_type, i.source_id, i.source_url, i.excerpt, i.insight_type,
               i.my_judgment, i.track_id::text, i.tags, i.status, i.created_at, i.updated_at
        FROM topic_sources ts JOIN inspirations i ON i.id = ts.inspiration_id
        WHERE ts.topic_id = %s
        ORDER BY ts.created_at ASC, i.created_at ASC
        """,
        (topic_id,),
    ).fetchall()
    inspirations = [
        _enrich_inspiration(
            conn,
            {
                "id": r[0],
                "source_type": r[1],
                "source_id": r[2],
                "source_url": r[3],
                "excerpt": r[4],
                "insight_type": r[5],
                "my_judgment": r[6],
                "track_id": r[7],
                "tags": list(r[8] or []),
                "status": r[9],
                "created_at": r[10],
                "updated_at": r[11],
            },
        )
        for r in insp_rows
    ]
    topic["inspirations"] = inspirations
    reference_works: list[dict[str, Any]] = []
    if topic["reference_work_ids"]:
        work_rows = conn.execute(
            "SELECT id::text, title, description, platform_work_id FROM works WHERE id::text = ANY(%s)",
            (topic["reference_work_ids"],),
        ).fetchall()
        work_map = {r[0]: r for r in work_rows}
        for wid in topic["reference_work_ids"]:
            if wid in work_map:
                r = work_map[wid]
                reference_works.append(
                    {"id": wid, "title": r[1] or r[2] or r[3], "platform_work_id": r[3], "href": f"/works/{wid}"}
                )
    topic["reference_works"] = reference_works
    topic["my_works"] = _linked_my_works(conn, topic_id, topic.get("my_work_id"))
    activity_rows = conn.execute(
        "SELECT id, action, detail, created_at FROM activity_logs WHERE entity_type = 'topic' AND entity_id = %s "
        "ORDER BY created_at DESC, id DESC LIMIT 30",
        (topic_id,),
    ).fetchall()
    topic["activities"] = [
        {"id": r[0], "action": r[1], "detail": dict(r[2] or {}), "created_at": r[3]} for r in activity_rows
    ]
    topic["my_works_warning"] = None if topic["my_works"] else (UNLINKED_WARNING if topic["status"] in (PUBLISHED, REVIEWED) else None)
    return topic


def create_topic(
    conn: Any,
    *,
    title_candidates: Any,
    angle: Any = None,
    audience: Any = None,
    expected_highlight: Any = None,
    reference_work_ids: Any = None,
    inspiration_ids: Any = None,
    track_id: Any = None,
    planned_date: Any = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """创建选题卡（至少 1 个标题候选），可挂多张灵感卡并自动汇总参考作品；返回详情。"""
    current = now or datetime.now(timezone.utc)
    titles = _clean_titles(title_candidates)
    cleaned_angle = _clean_text(angle, field="angle", max_len=MAX_ANGLE_LEN)
    cleaned_audience = _clean_text(audience, field="audience", max_len=MAX_AUDIENCE_LEN)
    cleaned_highlight = _clean_text(expected_highlight, field="expected_highlight", max_len=MAX_HIGHLIGHT_LEN)
    cleaned_planned = _parse_date(planned_date)
    insp_ids = _clean_uuid_list(inspiration_ids, field="inspiration_ids", max_items=100)
    reference_ids = _clean_uuid_list(reference_work_ids, field="reference_work_ids", max_items=MAX_REFERENCE_WORKS)
    cleaned_track = None
    if track_id:
        try:
            cleaned_track = str(uuid.UUID(str(track_id)))
        except (ValueError, AttributeError, TypeError):
            raise TopicValidationError(f"track_id 不是合法 UUID：{track_id!r}") from None

    _validate_inspirations(conn, insp_ids)
    if cleaned_track:
        if conn.execute("SELECT 1 FROM tracks WHERE id = %s", (cleaned_track,)).fetchone() is None:
            raise TopicValidationError(f"track_id 不存在：{track_id}")

    # 从关联灵感卡自动补全参考作品（来源为 work 的灵感卡）
    with conn.transaction():
        if insp_ids:
            derived = conn.execute(
                "SELECT DISTINCT source_id FROM inspirations WHERE id::text = ANY(%s) AND source_type = 'work'",
                (insp_ids,),
            ).fetchall()
            for (source_id,) in derived:
                try:
                    wid = str(uuid.UUID(str(source_id)))
                except (ValueError, AttributeError, TypeError):
                    continue
                if wid not in reference_ids and len(reference_ids) < MAX_REFERENCE_WORKS:
                    reference_ids.append(wid)
        _validate_reference_works(conn, reference_ids)
        row = conn.execute(
            f"""
            INSERT INTO topics (title_candidates, angle, audience, expected_highlight, reference_work_ids,
                                status, planned_date, track_id, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s::uuid[], 'backlog', %s, %s, %s, %s)
            RETURNING {_TOPIC_COLUMNS}
            """,
            (titles, cleaned_angle, cleaned_audience, cleaned_highlight, reference_ids, cleaned_planned, cleaned_track, current, current),
        ).fetchone()
        topic_id = str(row[0])
        for insp_id in insp_ids:
            conn.execute(
                "INSERT INTO topic_sources (topic_id, inspiration_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (topic_id, insp_id),
            )
        _log_activity(
            conn,
            "topic",
            topic_id,
            "created",
            {"title_candidate": titles[0], "inspiration_count": len(insp_ids), "reference_work_count": len(reference_ids)},
            current,
        )
    return get_topic(conn, topic_id)  # type: ignore[return-value]


def update_topic(
    conn: Any,
    topic_id: str,
    patch: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """编辑选题卡字段（标题候选/角度/人群/预期亮点/参考作品/计划日期/赛道/关联我的作品）。"""
    current = now or datetime.now(timezone.utc)
    row = conn.execute("SELECT id::text, status FROM topics WHERE id = %s", (topic_id,)).fetchone()
    if row is None:
        raise TopicNotFound(topic_id)
    fields: dict[str, Any] = {}
    if "title_candidates" in patch:
        fields["title_candidates"] = _clean_titles(patch["title_candidates"])
    if "angle" in patch:
        fields["angle"] = _clean_text(patch["angle"], field="angle", max_len=MAX_ANGLE_LEN)
    if "audience" in patch:
        fields["audience"] = _clean_text(patch["audience"], field="audience", max_len=MAX_AUDIENCE_LEN)
    if "expected_highlight" in patch:
        fields["expected_highlight"] = _clean_text(patch["expected_highlight"], field="expected_highlight", max_len=MAX_HIGHLIGHT_LEN)
    if "planned_date" in patch:
        fields["planned_date"] = _parse_date(patch["planned_date"])
    if "reference_work_ids" in patch:
        reference_ids = _clean_uuid_list(patch["reference_work_ids"], field="reference_work_ids", max_items=MAX_REFERENCE_WORKS)
        _validate_reference_works(conn, reference_ids)
        fields["reference_work_ids"] = reference_ids
    if "track_id" in patch:
        if patch["track_id"] in (None, ""):
            fields["track_id"] = None
        else:
            try:
                cleaned_track = str(uuid.UUID(str(patch["track_id"])))
            except (ValueError, AttributeError, TypeError):
                raise TopicValidationError(f"track_id 不是合法 UUID：{patch['track_id']!r}") from None
            if conn.execute("SELECT 1 FROM tracks WHERE id = %s", (cleaned_track,)).fetchone() is None:
                raise TopicValidationError(f"track_id 不存在：{patch['track_id']}")
            fields["track_id"] = cleaned_track
    my_work_ids: list[str] | None = None
    if "my_work_ids" in patch:
        my_work_ids = _clean_uuid_list(patch["my_work_ids"], field="my_work_ids", max_items=20)
        _validate_my_works(conn, my_work_ids)
    if "inspiration_ids" in patch:
        insp_ids = _clean_uuid_list(patch["inspiration_ids"], field="inspiration_ids", max_items=100)
        _validate_inspirations(conn, insp_ids)
    else:
        insp_ids = None

    with conn.transaction():
        if fields:
            assignments = []
            params: list[Any] = []
            for key, value in fields.items():
                if key == "reference_work_ids":
                    assignments.append(f"{key} = %s::uuid[]")
                else:
                    assignments.append(f"{key} = %s")
                params.append(value)
            assignments.append("updated_at = %s")
            params.extend([current, topic_id])
            conn.execute(f"UPDATE topics SET {', '.join(assignments)} WHERE id = %s", params)
        if my_work_ids is not None:
            conn.execute("DELETE FROM topic_my_works WHERE topic_id = %s", (topic_id,))
            for my_work_id in my_work_ids:
                conn.execute(
                    "INSERT INTO topic_my_works (topic_id, my_work_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (topic_id, my_work_id),
                )
            conn.execute(
                "UPDATE topics SET my_work_id = %s, updated_at = %s WHERE id = %s",
                (my_work_ids[0] if my_work_ids else None, current, topic_id),
            )
            fields["my_work_ids"] = my_work_ids
        if insp_ids is not None:
            conn.execute("DELETE FROM topic_sources WHERE topic_id = %s", (topic_id,))
            for insp_id in insp_ids:
                conn.execute(
                    "INSERT INTO topic_sources (topic_id, inspiration_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (topic_id, insp_id),
                )
            fields["inspiration_ids"] = insp_ids
        if fields:
            _log_activity(conn, "topic", topic_id, "updated", {"fields": sorted(fields.keys())}, current)
    return get_topic(conn, topic_id)  # type: ignore[return-value]


def transition_topic(
    conn: Any,
    topic_id: str,
    to_status: str,
    *,
    my_work_id: Any = None,
    my_work_ids: Any = None,
    published_at: Any = None,
    now: datetime | None = None,
) -> tuple[dict[str, Any], str | None]:
    """受校验的状态迁移；返回 (选题卡详情, 未关联我的作品提示或 None)。"""
    current = now or datetime.now(timezone.utc)
    if to_status not in STATUS_LABELS:
        raise TopicValidationError(f"未知的选题状态：{to_status!r}（允许：{', '.join(STATUS_ORDER)}）")
    row = conn.execute("SELECT status FROM topics WHERE id = %s", (topic_id,)).fetchone()
    if row is None:
        raise TopicNotFound(topic_id)
    from_status = str(row[0])
    allowed = TRANSITIONS.get(from_status, ())
    if to_status not in allowed:
        raise TopicTransitionError(from_status, to_status, allowed)

    link_ids: list[str] = []
    if my_work_ids is not None:
        link_ids = _clean_uuid_list(my_work_ids if isinstance(my_work_ids, (list, tuple)) else [my_work_ids], field="my_work_ids", max_items=20)
    elif my_work_id:
        link_ids = _clean_uuid_list([my_work_id], field="my_work_id", max_items=1)
    _validate_my_works(conn, link_ids)

    published_value: datetime | None = None
    if to_status == PUBLISHED:
        published_value = _parse_datetime(published_at, field="published_at") or current

    warning: str | None = None
    with conn.transaction():
        conn.execute("UPDATE topics SET status = %s, updated_at = %s WHERE id = %s", (to_status, current, topic_id))
        if published_value is not None:
            conn.execute("UPDATE topics SET published_at = %s WHERE id = %s", (published_value, topic_id))
        if link_ids:
            for wid in link_ids:
                conn.execute(
                    "INSERT INTO topic_my_works (topic_id, my_work_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (topic_id, wid),
                )
            conn.execute("UPDATE topics SET my_work_id = %s WHERE id = %s", (link_ids[0], topic_id))
        if to_status == PUBLISHED:
            linked = conn.execute("SELECT count(*) FROM topic_my_works WHERE topic_id = %s", (topic_id,)).fetchone()[0]
            if not linked:
                warning = UNLINKED_WARNING
        detail: dict[str, Any] = {"from": from_status, "to": to_status}
        if published_value is not None:
            detail["published_at"] = published_value.isoformat()
        if link_ids:
            detail["my_work_ids"] = link_ids
        _log_activity(conn, "topic", topic_id, "status_changed", detail, current)
    return get_topic(conn, topic_id), warning  # type: ignore[return-value]


def list_topics(
    conn: Any,
    *,
    status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    conditions: list[str] = []
    params: list[Any] = []
    if status:
        if status not in STATUS_LABELS:
            raise TopicValidationError(f"未知的选题状态：{status!r}")
        conditions.append("t.status = %s")
        params.append(status)
    where_sql = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    total = int(conn.execute(f"SELECT count(*) FROM topics t {where_sql}", params).fetchone()[0])
    rows = conn.execute(
        f"""
        SELECT {_TOPIC_COLUMNS},
               (SELECT count(*) FROM topic_sources ts WHERE ts.topic_id = t.id)::int AS inspiration_count,
               (SELECT count(*) FROM topic_my_works tm WHERE tm.topic_id = t.id)::int AS my_work_count
        FROM topics t {where_sql}
        ORDER BY t.updated_at DESC, t.created_at DESC, t.id DESC
        LIMIT %s OFFSET %s
        """,
        [*params, page_size, (page - 1) * page_size],
    ).fetchall()
    items: list[dict[str, Any]] = []
    for row in rows:
        item = _row_to_topic(row[: len(_TOPIC_KEYS)])
        item["inspiration_count"] = int(row[len(_TOPIC_KEYS)] or 0)
        item["my_work_count"] = int(row[len(_TOPIC_KEYS) + 1] or 0)
        items.append(item)
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size if total else 0,
    }


def get_board(conn: Any, *, now: datetime | None = None) -> dict[str, Any]:
    """选题看板：按 6 个状态分列（待评估/已排期/脚本中/已发布/已复盘/已放弃）。"""
    current = now or datetime.now(timezone.utc)
    result = list_topics(conn, page=1, page_size=500)
    columns: dict[str, list[dict[str, Any]]] = {status: [] for status in STATUS_ORDER}
    for item in result["items"]:
        columns.setdefault(item["status"], []).append(item)
    return {
        "columns": [
            {
                "status": status,
                "label": STATUS_LABELS[status],
                "terminal": not TRANSITIONS[status],
                "items": columns[status],
                "count": len(columns[status]),
            }
            for status in STATUS_ORDER
        ],
        "transitions": {status: list(TRANSITIONS[status]) for status in STATUS_ORDER},
        "generated_at": current.isoformat(),
    }


def list_my_works(conn: Any, *, limit: int = 100) -> dict[str, Any]:
    """我的作品下拉（T7-F5 发布关联用；T8 扩展导入/编辑）。"""
    rows = conn.execute(
        """
        SELECT m.id::text, m.account_id::text, a.nickname, m.title, m.platform_work_id, m.publish_time,
               m.play_count, m.digg_count, m.source
        FROM my_works m JOIN accounts a ON a.id = m.account_id
        ORDER BY COALESCE(m.publish_time, m.created_at) DESC
        LIMIT %s
        """,
        (limit,),
    ).fetchall()
    items = [
        {
            "id": r[0],
            "account_id": r[1],
            "account_nickname": r[2],
            "title": r[3],
            "platform_work_id": r[4],
            "publish_time": r[5],
            "play_count": int(r[6]) if r[6] is not None else None,
            "digg_count": int(r[7]) if r[7] is not None else None,
            "source": r[8],
        }
        for r in rows
    ]
    return {"items": items, "total": len(items)}


__all__ = [
    "PENDING", "PLANNED", "SCRIPTING", "PUBLISHED", "REVIEWED", "DROPPED",
    "STATUS_ORDER", "STATUS_LABELS", "TRANSITIONS", "UNLINKED_WARNING",
    "TopicValidationError", "TopicNotFound", "TopicTransitionError",
    "create_topic", "update_topic", "transition_topic", "get_topic", "list_topics", "get_board", "list_my_works",
]
