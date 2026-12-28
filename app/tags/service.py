"""标签体系服务（T2-F3）：系统标签计算、自定义标签 CRUD/合并、账号标签挂载、内容形式 AI 初判。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Callable

from psycopg import errors as pg_errors

from app.jobs.queue import ensure_utc
from app.metrics.thresholds import (
    BURST_HIGH_RATE,
    BURST_MID_RATE,
    BURST_MIN_SAMPLE,
    BURST_WINDOW_DAYS,
    FREQ_DAILY_MIN,
    FREQ_ONE_MIN,
    FREQ_THREE_MIN,
    SIZE_DAILY_FOLLOWERS,
    SIZE_GROWTH_FOLLOWERS,
    SIZE_MID_FOLLOWERS,
    WEEKLY_FACTOR,
    WORK_METRICS_COMPUTED_SQL,
    WORK_VIRAL_SQL,
)
from app.tags.form_classifier import (
    FORM_TAG_PREFIX,
    FORM_TAGS,
    FormClassificationError,
    FormSuggestion,
    build_form_messages,
    parse_form_response,
)

logger = logging.getLogger("tracklens.tags")

FORM_CATEGORY = "内容形式"
SYSTEM_CATEGORIES = ("量级", "更新频率", "爆款率")

_UNSET: Any = object()


class TagNotFoundError(LookupError):
    pass


class TagAccountNotFoundError(LookupError):
    pass


class TagValidationError(ValueError):
    pass


class TagProtectedError(ValueError):
    """系统标签受保护：不可修改、删除或作为合并来源。"""


def _tag_data(row: tuple[Any, ...]) -> dict[str, Any]:
    keys = ("id", "name", "kind", "category", "color", "description", "sort")
    return dict(zip(keys, row))


def _tag_with_counts(row: tuple[Any, ...]) -> dict[str, Any]:
    keys = (
        "id", "name", "kind", "category", "color", "description", "sort",
        "account_count", "pending_count",
    )
    return dict(zip(keys, row))


def _validate_name(name: Any) -> str:
    if not isinstance(name, str):
        raise TagValidationError("标签名称必须是字符串")
    cleaned = name.strip()
    if not cleaned or len(cleaned) > 30:
        raise TagValidationError("标签名称长度需在 1–30 个字符之间")
    return cleaned


def _validate_optional_text(value: Any, *, field: str, max_len: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TagValidationError(f"{field} 必须是字符串")
    cleaned = value.strip()
    if len(cleaned) > max_len:
        raise TagValidationError(f"{field} 不能超过 {max_len} 个字符")
    return cleaned or None


def _validate_color(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TagValidationError("color 必须是形如 #RRGGBB 的字符串")
    cleaned = value.strip()
    if not cleaned:
        return None
    if not (len(cleaned) == 7 and cleaned.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in cleaned[1:])):
        raise TagValidationError("color 必须是形如 #RRGGBB 的十六进制颜色")
    return cleaned.lower()


def _fetch_tag_row(conn: Any, tag_id: str) -> tuple[Any, ...] | None:
    return conn.execute(
        "SELECT id::text, name, kind, category, color, description, sort FROM tags WHERE id = %s",
        (tag_id,),
    ).fetchone()


def get_tag(conn: Any, tag_id: str) -> dict[str, Any]:
    row = _fetch_tag_row(conn, tag_id)
    if row is None:
        raise TagNotFoundError(f"tag not found: {tag_id}")
    return _tag_data(row)


def list_tags(conn: Any) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT tg.id::text, tg.name, tg.kind, tg.category, tg.color, tg.description, tg.sort,
               COALESCE(agg.confirmed_count, 0)::int, COALESCE(agg.pending_count, 0)::int
        FROM tags tg
        LEFT JOIN (
            SELECT tag_id,
                   count(*) FILTER (WHERE confirmed) AS confirmed_count,
                   count(*) FILTER (WHERE NOT confirmed) AS pending_count
            FROM account_tags
            GROUP BY tag_id
        ) agg ON agg.tag_id = tg.id
        ORDER BY CASE WHEN tg.kind = 'system' THEN 0 ELSE 1 END, tg.sort ASC, tg.name ASC
        """
    ).fetchall()
    return [_tag_with_counts(row) for row in rows]


def create_tag(
    conn: Any,
    *,
    name: str,
    category: str | None = None,
    color: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    cleaned_name = _validate_name(name)
    cleaned_category = _validate_optional_text(category, field="category", max_len=20)
    cleaned_color = _validate_color(color)
    cleaned_desc = _validate_optional_text(description, field="description", max_len=200)
    try:
        row = conn.execute(
            """
            INSERT INTO tags (name, kind, category, color, description, sort)
            VALUES (%s, 'custom', %s, %s, %s, 500)
            RETURNING id::text, name, kind, category, color, description, sort
            """,
            (cleaned_name, cleaned_category, cleaned_color, cleaned_desc),
        ).fetchone()
    except pg_errors.UniqueViolation:
        raise TagValidationError(f"标签名称已存在：{cleaned_name}") from None
    return _tag_data(row)


def update_tag(
    conn: Any,
    tag_id: str,
    *,
    name: Any = _UNSET,
    category: Any = _UNSET,
    color: Any = _UNSET,
    description: Any = _UNSET,
) -> dict[str, Any]:
    current = get_tag(conn, tag_id)
    if current["kind"] != "custom":
        raise TagProtectedError("系统标签不可修改")
    fields: dict[str, Any] = {}
    if name is not _UNSET:
        if name is None:
            raise TagValidationError("标签名称不能为空")
        fields["name"] = _validate_name(name)
    if category is not _UNSET:
        fields["category"] = _validate_optional_text(category, field="category", max_len=20)
    if color is not _UNSET:
        fields["color"] = _validate_color(color)
    if description is not _UNSET:
        fields["description"] = _validate_optional_text(description, field="description", max_len=200)
    if not fields:
        return current
    assignments = ", ".join(f"{column} = %s" for column in fields)
    try:
        row = conn.execute(
            f"UPDATE tags SET {assignments} WHERE id = %s RETURNING id::text, name, kind, category, color, description, sort",
            (*fields.values(), tag_id),
        ).fetchone()
    except pg_errors.UniqueViolation:
        raise TagValidationError("标签名称已存在") from None
    return _tag_data(row)


def delete_tag(conn: Any, tag_id: str) -> dict[str, Any]:
    current = get_tag(conn, tag_id)
    if current["kind"] != "custom":
        raise TagProtectedError("系统标签不可删除")
    with conn.transaction():
        affected = conn.execute("SELECT count(*) FROM account_tags WHERE tag_id = %s", (tag_id,)).fetchone()[0]
        conn.execute("DELETE FROM tags WHERE id = %s", (tag_id,))
    # account_tags 通过外键 ON DELETE CASCADE 一并清理；账号本身不受影响
    return {"deleted": True, "affected_accounts": int(affected)}


def merge_tags(conn: Any, source_tag_id: str, target_tag_id: str) -> dict[str, Any]:
    if source_tag_id == target_tag_id:
        raise TagValidationError("不能将标签合并到自身")
    source = get_tag(conn, source_tag_id)
    target = get_tag(conn, target_tag_id)  # 目标必须存在
    if source["kind"] != "custom":
        raise TagProtectedError("系统标签不可作为合并来源")
    if target["kind"] != "custom":
        raise TagProtectedError("系统标签不可作为合并目标")
    with conn.transaction():
        moved = conn.execute("SELECT count(*) FROM account_tags WHERE tag_id = %s", (source_tag_id,)).fetchone()[0]
        conn.execute(
            """
            INSERT INTO account_tags (account_id, tag_id, source, confirmed, confidence, created_at)
            SELECT account_id, %s, source, confirmed, confidence, created_at
            FROM account_tags WHERE tag_id = %s
            ON CONFLICT (account_id, tag_id) DO UPDATE SET
                confirmed = (account_tags.confirmed OR EXCLUDED.confirmed),
                source = CASE WHEN account_tags.source = 'manual' OR EXCLUDED.source = 'manual'
                              THEN 'manual' ELSE account_tags.source END,
                confidence = COALESCE(account_tags.confidence, EXCLUDED.confidence)
            """,
            (target_tag_id, source_tag_id),
        )
        conn.execute("DELETE FROM account_tags WHERE tag_id = %s AND tag_id <> %s", (source_tag_id, target_tag_id))
        conn.execute("DELETE FROM tags WHERE id = %s", (source_tag_id,))
    return {"merged_into": target_tag_id, "moved_accounts": int(moved), "source_deleted": True}


# --------------------------------------------------------------------------- 系统标签自动计算


def size_tag_for(followers: int | None) -> str | None:
    if followers is None:
        return None
    if followers >= SIZE_DAILY_FOLLOWERS:
        return "量级·头部"
    if followers >= SIZE_MID_FOLLOWERS:
        return "量级·腰部"
    if followers >= SIZE_GROWTH_FOLLOWERS:
        return "量级·成长"
    return "量级·新锐"


def frequency_tag_for(weekly_posts: float) -> str:
    if weekly_posts >= FREQ_DAILY_MIN:
        return "更新频率·日更"
    if weekly_posts >= FREQ_THREE_MIN:
        return "更新频率·周更3+"
    if weekly_posts >= FREQ_ONE_MIN:
        return "更新频率·周更1-2"
    return "更新频率·断更"


def burst_tag_for(rate: float | None, sample: int) -> str | None:
    if sample < BURST_MIN_SAMPLE or rate is None:
        return None
    if rate >= BURST_HIGH_RATE:
        return "爆款率·高"
    if rate >= BURST_MID_RATE:
        return "爆款率·中"
    return "爆款率·低"


def _system_tag_ids(conn: Any) -> dict[str, str]:
    rows = conn.execute("SELECT id::text, name FROM tags WHERE kind = 'system'").fetchall()
    return {name: tag_id for tag_id, name in rows}


def _apply_auto_category(
    conn: Any,
    account_id: str,
    category: str,
    desired_names: set[str],
    system_ids: dict[str, str],
) -> None:
    rows = conn.execute(
        """
        SELECT at.tag_id::text, tg.name
        FROM account_tags at JOIN tags tg ON tg.id = at.tag_id
        WHERE at.account_id = %s AND tg.kind = 'system' AND tg.category = %s AND at.source = 'auto'
        """,
        (account_id, category),
    ).fetchall()
    existing = {name: tag_id for tag_id, name in rows}
    for name, tag_id in existing.items():
        if name not in desired_names:
            conn.execute(
                "DELETE FROM account_tags WHERE account_id = %s AND tag_id = %s AND source = 'auto'",
                (account_id, tag_id),
            )
    for name in desired_names:
        tag_id = system_ids.get(name)
        if not tag_id:
            continue
        conn.execute(
            """
            INSERT INTO account_tags (account_id, tag_id, source, confirmed)
            VALUES (%s, %s, 'auto', true)
            ON CONFLICT (account_id, tag_id) DO UPDATE SET confirmed = true
            """,
            (account_id, tag_id),
        )


def recompute_account_tags(conn: Any, account_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    """重算一个账号的系统标签：量级 / 更新频率（近 30 天周均）/ 爆款率（近 30 天 BI≥90 占比）。"""
    current = ensure_utc(now)
    row = conn.execute("SELECT id::text, followers FROM accounts WHERE id = %s", (account_id,)).fetchone()
    if row is None:
        raise TagAccountNotFoundError(account_id)
    followers = row[1]
    since = current - timedelta(days=BURST_WINDOW_DAYS)
    system_ids = _system_tag_ids(conn)

    metrics_row = conn.execute(
        f"""
        SELECT
            count(*) FILTER (
                WHERE publish_time IS NOT NULL AND publish_time >= %s AND publish_time <= %s
            )::int,
            count(*) FILTER (
                WHERE publish_time IS NOT NULL AND publish_time >= %s AND publish_time <= %s
                  AND ({WORK_METRICS_COMPUTED_SQL})
            )::int,
            count(*) FILTER (
                WHERE publish_time IS NOT NULL AND publish_time >= %s AND publish_time <= %s
                  AND ({WORK_VIRAL_SQL})
            )::int
        FROM works
        WHERE account_id = %s
        """,
        (since, current, since, current, since, current, account_id),
    ).fetchone()
    posts_30d = int(metrics_row[0] or 0)
    burst_sample = int(metrics_row[1] or 0)
    burst_viral = int(metrics_row[2] or 0)
    weekly_posts = posts_30d * WEEKLY_FACTOR
    burst_rate = (burst_viral / burst_sample) if burst_sample else None

    size_name = size_tag_for(followers)
    freq_name = frequency_tag_for(weekly_posts)
    burst_name = burst_tag_for(burst_rate, burst_sample)

    with conn.transaction():
        _apply_auto_category(conn, account_id, "量级", {size_name} if size_name else set(), system_ids)
        _apply_auto_category(conn, account_id, "更新频率", {freq_name}, system_ids)
        _apply_auto_category(conn, account_id, "爆款率", {burst_name} if burst_name else set(), system_ids)

    return {
        "account_id": account_id,
        "tags": [name for name in (size_name, freq_name, burst_name) if name],
        "posts_30d": posts_30d,
        "weekly_posts": round(weekly_posts, 2),
        "burst_rate": round(burst_rate, 4) if burst_rate is not None else None,
        "burst_sample": burst_sample,
    }


def recompute_all_account_tags(conn: Any, *, now: datetime | None = None) -> list[dict[str, Any]]:
    """重算所有未弃用账号的系统标签。"""
    rows = conn.execute("SELECT id::text FROM accounts WHERE role <> 'dropped' ORDER BY created_at ASC").fetchall()
    return [recompute_account_tags(conn, row[0], now=now) for row in rows]


# --------------------------------------------------------------------------- 账号标签


def _ensure_account(conn: Any, account_id: str) -> None:
    exists = conn.execute("SELECT 1 FROM accounts WHERE id = %s", (account_id,)).fetchone()
    if exists is None:
        raise TagAccountNotFoundError(account_id)


def list_account_tags(conn: Any, account_id: str) -> list[dict[str, Any]]:
    _ensure_account(conn, account_id)
    rows = conn.execute(
        """
        SELECT tg.id::text, tg.name, tg.kind, tg.category, tg.color,
               at.source, at.confirmed, at.confidence
        FROM account_tags at JOIN tags tg ON tg.id = at.tag_id
        WHERE at.account_id = %s
        ORDER BY CASE WHEN tg.kind = 'system' THEN 0 ELSE 1 END, tg.sort ASC, tg.name ASC
        """,
        (account_id,),
    ).fetchall()
    keys = ("id", "name", "kind", "category", "color", "source", "confirmed", "confidence")
    result: list[dict[str, Any]] = []
    for row in rows:
        data = dict(zip(keys, row))
        data["confidence"] = float(data["confidence"]) if data["confidence"] is not None else None
        result.append(data)
    return result


def attach_custom_tag(conn: Any, account_id: str, tag_id: str) -> dict[str, Any]:
    _ensure_account(conn, account_id)
    tag = get_tag(conn, tag_id)
    if tag["kind"] != "custom":
        raise TagValidationError("只能手动添加自定义标签（系统标签由自动计算或内容形式确认维护）")
    conn.execute(
        """
        INSERT INTO account_tags (account_id, tag_id, source, confirmed)
        VALUES (%s, %s, 'manual', true)
        ON CONFLICT (account_id, tag_id) DO UPDATE SET source = 'manual', confirmed = true
        """,
        (account_id, tag_id),
    )
    return {"account_id": account_id, "tag_id": tag_id, "name": tag["name"]}


def detach_tag(conn: Any, account_id: str, tag_id: str) -> dict[str, Any]:
    _ensure_account(conn, account_id)
    get_tag(conn, tag_id)
    result = conn.execute(
        "DELETE FROM account_tags WHERE account_id = %s AND tag_id = %s",
        (account_id, tag_id),
    )
    return {"deleted": True, "was_attached": int(result.rowcount or 0) > 0}


def confirm_account_tag(conn: Any, account_id: str, tag_id: str) -> dict[str, Any]:
    """人工确认某条账号标签（AI 初判建议）；确认内容形式时替换同账号其它内容形式标签。"""
    _ensure_account(conn, account_id)
    tag = get_tag(conn, tag_id)
    attached = conn.execute(
        "SELECT 1 FROM account_tags WHERE account_id = %s AND tag_id = %s",
        (account_id, tag_id),
    ).fetchone()
    if attached is None:
        raise TagNotFoundError(f"tag {tag_id} is not attached to account {account_id}")
    with conn.transaction():
        if tag["category"] == FORM_CATEGORY:
            conn.execute(
                """
                DELETE FROM account_tags at USING tags tg
                WHERE at.tag_id = tg.id AND at.account_id = %s
                  AND tg.category = '内容形式' AND at.tag_id <> %s
                """,
                (account_id, tag_id),
            )
        conn.execute(
            "UPDATE account_tags SET confirmed = true, source = CASE WHEN source = 'manual' THEN 'manual' ELSE 'auto' END WHERE account_id = %s AND tag_id = %s",
            (account_id, tag_id),
        )
    return {"account_id": account_id, "tag_id": tag_id, "confirmed": True}


def set_content_form(conn: Any, account_id: str, form: str) -> dict[str, Any]:
    """手动设置账号内容形式（系统标签 内容形式·<form>，source=manual, confirmed=true），替换其它内容形式标签。"""
    if form not in FORM_TAGS:
        raise TagValidationError(f"不支持的内容形式：{form!r}（允许：{', '.join(FORM_TAGS)}）")
    _ensure_account(conn, account_id)
    tag_row = conn.execute(
        "SELECT id::text FROM tags WHERE kind = 'system' AND name = %s",
        (FORM_TAG_PREFIX + form,),
    ).fetchone()
    if tag_row is None:
        raise TagNotFoundError(f"system tag missing: {FORM_TAG_PREFIX}{form}")
    tag_id = str(tag_row[0])
    with conn.transaction():
        conn.execute(
            """
            DELETE FROM account_tags at USING tags tg
            WHERE at.tag_id = tg.id AND at.account_id = %s AND tg.category = '内容形式'
            """,
            (account_id,),
        )
        conn.execute(
            """
            INSERT INTO account_tags (account_id, tag_id, source, confirmed)
            VALUES (%s, %s, 'manual', true)
            """,
            (account_id, tag_id),
        )
    return {"account_id": account_id, "form": form, "tag_id": tag_id}


def classify_account_form_ai(
    conn: Any,
    account_id: str,
    *,
    llm_call: Callable[[list[dict[str, str]]], str] | None = None,
) -> dict[str, Any]:
    """内容形式 AI 初判：读简介 + 最近 10 条作品 → LLM → 解析校验（失败重试 1 次）→ 保存待确认建议标签。

    若账号已有相同且已确认的内容形式，则不新建待确认建议（needs_confirmation=False）。
    """
    row = conn.execute(
        "SELECT id::text, nickname, douyin_id, bio, followers FROM accounts WHERE id = %s",
        (account_id,),
    ).fetchone()
    if row is None:
        raise TagAccountNotFoundError(account_id)
    profile = {"nickname": row[1], "douyin_id": row[2], "bio": row[3], "followers": row[4]}
    work_rows = conn.execute(
        """
        SELECT title, description, hashtags, work_type
        FROM works WHERE account_id = %s
        ORDER BY publish_time DESC NULLS LAST, first_seen_at DESC, platform_work_id DESC
        LIMIT 10
        """,
        (account_id,),
    ).fetchall()
    works = [
        {"title": r[0], "description": r[1], "hashtags": r[2] or [], "work_type": r[3]}
        for r in work_rows
    ]
    messages = build_form_messages(profile, works)
    if llm_call is None:
        # T5：所有 LLM 调用统一经预算守卫与用量记账（调用前查当日额度，成功/失败都写 llm_usage）
        from app.analysis.budget import guarded_chat_completion

        def caller(messages: list[dict[str, str]]) -> str:
            return guarded_chat_completion(conn, messages, purpose="account_form", timeout=30.0).content
    else:
        caller = llm_call
    suggestion: FormSuggestion | None = None
    last_error: FormClassificationError | None = None
    for _ in range(2):
        text = caller(messages)
        try:
            suggestion = parse_form_response(text)
            break
        except FormClassificationError as exc:
            last_error = exc
    if suggestion is None:
        raise last_error or FormClassificationError("无法解析模型输出")

    tag_row = conn.execute(
        "SELECT id::text FROM tags WHERE kind = 'system' AND name = %s",
        (FORM_TAG_PREFIX + suggestion.form,),
    ).fetchone()
    if tag_row is None:
        raise TagNotFoundError(f"system tag missing: {FORM_TAG_PREFIX}{suggestion.form}")
    tag_id = str(tag_row[0])

    confirmed = conn.execute(
        """
        SELECT tg.id::text, tg.name
        FROM account_tags at JOIN tags tg ON tg.id = at.tag_id
        WHERE at.account_id = %s AND tg.category = '内容形式' AND at.confirmed = true
        """,
        (account_id,),
    ).fetchone()
    needs_confirmation = True
    if confirmed is not None and confirmed[1] == FORM_TAG_PREFIX + suggestion.form:
        needs_confirmation = False
    else:
        with conn.transaction():
            conn.execute(
                """
                DELETE FROM account_tags at USING tags tg
                WHERE at.tag_id = tg.id AND at.account_id = %s
                  AND tg.category = '内容形式' AND at.confirmed = false
                """,
                (account_id,),
            )
            conn.execute(
                """
                INSERT INTO account_tags (account_id, tag_id, source, confirmed, confidence)
                VALUES (%s, %s, 'auto', false, %s)
                ON CONFLICT (account_id, tag_id) DO UPDATE SET
                    source = 'auto', confirmed = false, confidence = EXCLUDED.confidence
                """,
                (account_id, tag_id, suggestion.confidence),
            )
    return {
        "account_id": account_id,
        "suggested_form": suggestion.form,
        "confidence": suggestion.confidence,
        "low_confidence": suggestion.low_confidence,
        "reason": suggestion.reason,
        "tag_id": tag_id,
        "needs_confirmation": needs_confirmation,
    }
