"""P1-F5 选题卡 AI 脚本大纲服务。

- 生成：基于选题卡 + 来源灵感 + 参考作品，经 `budget.guarded_chat_completion`（purpose=topic_script）
  调用 LLM，Prompt 版本 `topic_script_v1`，输出结构化 JSON（hooks/outline/script/title_variants/shooting_notes）；
- 草稿持久化到 topic_scripts（topic_id 主键 1:1），已人工编辑草稿需 confirm=true 才允许覆盖（否则 409）；
- 编辑：PUT 保存人工修改后的 draft，status='edited'、edited_by_user=true，并保留 ai_original。
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from psycopg.types.json import Jsonb

from app import llm as llm_module
from app.analysis import budget
from app.config import Settings, get_settings

SCRIPT_PROMPT_VERSION = "topic_script_v1"
SCRIPT_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "topic_script_v1.md"
MAX_REQUIREMENTS_LEN = 2000
MIN_DURATION_SEC = 15
MAX_DURATION_SEC = 600
DEFAULT_DURATION_SEC = 60

MAX_HOOKS = 6
HOOK_MAX_LEN = 200
MAX_OUTLINE_ITEMS = 12
OUTLINE_PART_MAX_LEN = 100
OUTLINE_CONTENT_MAX_LEN = 500
SCRIPT_MAX_LEN = 8000
MAX_TITLE_VARIANTS = 8
TITLE_VARIANT_MAX_LEN = 120
MAX_SHOOTING_NOTES = 10
SHOOTING_NOTE_MAX_LEN = 200


class ScriptError(Exception):
    """脚本能力业务错误基类：带 HTTP 状态码与错误码。"""

    code = "SCRIPT_ERROR"
    status_code = 400


class TopicNotFound(ScriptError):
    code = "TOPIC_NOT_FOUND"
    status_code = 404


class ScriptInvalidInput(ScriptError):
    code = "SCRIPT_INVALID_INPUT"
    status_code = 400


class ScriptOverwriteConfirm(ScriptError):
    code = "SCRIPT_OVERWRITE_CONFIRM"
    status_code = 409


class ScriptOutputError(ScriptError):
    code = "LLM_INVALID_OUTPUT"
    status_code = 422


class ScriptLLMNotConfigured(ScriptError):
    code = "LLM_NOT_CONFIGURED"
    status_code = 503


class ScriptBudgetExceeded(ScriptError):
    code = "LLM_BUDGET_EXCEEDED"
    status_code = 429


class ScriptLLMCallFailed(ScriptError):
    code = "LLM_CALL_FAILED"
    status_code = 502


def _load_prompt() -> str:
    try:
        return SCRIPT_PROMPT_PATH.read_text(encoding="utf-8")
    except OSError as exc:  # pragma: no cover - 提示词随仓库分发
        raise RuntimeError(f"提示词文件缺失：{SCRIPT_PROMPT_PATH}") from exc


def _clean_str_list(
    value: Any,
    *,
    field: str,
    min_items: int,
    max_items: int,
    max_len: int,
) -> list[str]:
    if value is None and min_items == 0:
        return []
    if not isinstance(value, list):
        raise ScriptOutputError(f"{field} 必须是字符串数组")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not text:
            continue
        cleaned.append(text[:max_len])
        if len(cleaned) >= max_items:
            break
    if len(cleaned) < min_items:
        raise ScriptOutputError(f"{field} 至少需要 {min_items} 条有效内容")
    return cleaned


def validate_script_draft(data: Any) -> dict[str, Any]:
    """校验并清洗脚本草稿结构；不合法抛 ScriptOutputError（422 LLM_INVALID_OUTPUT）。"""
    if not isinstance(data, dict):
        raise ScriptOutputError("脚本草稿必须是 JSON 对象")

    hooks = _clean_str_list(
        data.get("hooks"), field="hooks", min_items=1, max_items=MAX_HOOKS, max_len=HOOK_MAX_LEN
    )

    raw_outline = data.get("outline")
    if not isinstance(raw_outline, list):
        raise ScriptOutputError("outline 必须是分段数组")
    outline: list[dict[str, str]] = []
    for item in raw_outline:
        if not isinstance(item, dict):
            continue
        part = str(item.get("part") or "").strip()
        content = str(item.get("content") or "").strip()
        if not part and not content:
            continue
        if not part or not content:
            raise ScriptOutputError("outline 每段都必须同时包含 part 与 content")
        outline.append({"part": part[:OUTLINE_PART_MAX_LEN], "content": content[:OUTLINE_CONTENT_MAX_LEN]})
        if len(outline) >= MAX_OUTLINE_ITEMS:
            break
    if not outline:
        raise ScriptOutputError("outline 至少需要 1 个分段")

    raw_script = data.get("script")
    if not isinstance(raw_script, str) or not raw_script.strip():
        raise ScriptOutputError("script 不能为空")
    script = raw_script.strip()[:SCRIPT_MAX_LEN]

    title_variants = _clean_str_list(
        data.get("title_variants"),
        field="title_variants",
        min_items=1,
        max_items=MAX_TITLE_VARIANTS,
        max_len=TITLE_VARIANT_MAX_LEN,
    )
    shooting_notes = _clean_str_list(
        data.get("shooting_notes"),
        field="shooting_notes",
        min_items=0,
        max_items=MAX_SHOOTING_NOTES,
        max_len=SHOOTING_NOTE_MAX_LEN,
    )
    return {
        "hooks": hooks,
        "outline": outline,
        "script": script,
        "title_variants": title_variants,
        "shooting_notes": shooting_notes,
    }


def _parse_script_response(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    if not cleaned.startswith("{"):
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    try:
        parsed = json.loads(cleaned)
    except (json.JSONDecodeError, TypeError):
        raise ScriptOutputError("LLM 输出不是合法 JSON") from None
    return validate_script_draft(parsed)


def _normalize_topic_id(topic_id: Any) -> str:
    try:
        return str(uuid.UUID(str(topic_id)))
    except (ValueError, AttributeError, TypeError):
        raise TopicNotFound(f"选题不存在：{topic_id!r}") from None


def _fetch_topic(conn: Any, topic_id: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT id::text, title_candidates, angle, audience, expected_highlight, reference_work_ids
        FROM topics WHERE id = %s
        """,
        (topic_id,),
    ).fetchone()
    if row is None:
        raise TopicNotFound(f"选题不存在：{topic_id}")
    return {
        "id": row[0],
        "title_candidates": list(row[1] or []),
        "angle": row[2],
        "audience": row[3],
        "expected_highlight": row[4],
        "reference_work_ids": [str(item) for item in (row[5] or [])],
    }


def build_script_context(conn: Any, topic_id: str) -> dict[str, Any]:
    topic = _fetch_topic(conn, topic_id)
    insp_rows = conn.execute(
        """
        SELECT i.source_type, i.excerpt, i.insight_type, i.my_judgment
        FROM topic_sources ts JOIN inspirations i ON i.id = ts.inspiration_id
        WHERE ts.topic_id = %s
        ORDER BY ts.created_at ASC, i.created_at ASC
        LIMIT 5
        """,
        (topic_id,),
    ).fetchall()
    inspirations = [
        {
            "source_type": row[0],
            "excerpt": (row[1] or "")[:300],
            "insight_type": row[2],
            "my_judgment": (row[3] or "")[:200] if row[3] else None,
        }
        for row in insp_rows
    ]
    works: list[dict[str, Any]] = []
    if topic["reference_work_ids"]:
        work_rows = conn.execute(
            """
            SELECT id::text, title, description, digg
            FROM works WHERE id::text = ANY(%s)
            LIMIT 3
            """,
            (topic["reference_work_ids"],),
        ).fetchall()
        works = [
            {"title": row[1] or "未命名作品", "description": (row[2] or "")[:300], "digg": row[3]}
            for row in work_rows
        ]
    return {"topic": topic, "inspirations": inspirations, "reference_works": works}


def build_script_messages(
    context: dict[str, Any],
    *,
    requirements: str | None,
    duration_sec: int | None,
) -> list[dict[str, str]]:
    duration = duration_sec or DEFAULT_DURATION_SEC
    brief = {
        "选题": {
            "标题候选": context["topic"]["title_candidates"],
            "切入角度": context["topic"].get("angle"),
            "目标受众": context["topic"].get("audience"),
            "预期亮点": context["topic"].get("expected_highlight"),
        },
        "来源灵感": context["inspirations"],
        "参考作品": context["reference_works"],
        "补充要求": requirements or "",
        "目标时长秒": duration,
    }
    user_content = (
        "以下是选题卡信息与生成要求（JSON）：\n"
        + json.dumps(brief, ensure_ascii=False, indent=2)
        + "\n\n请严格按 topic_script_v1 规范只输出 JSON 对象。"
    )
    return [
        {"role": "system", "content": _load_prompt()},
        {"role": "user", "content": user_content},
    ]


def _row_to_script(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "topic_id": row[0],
        "status": row[1],
        "draft": row[2],
        "ai_original": row[3],
        "requirements": row[4],
        "duration_sec": row[5],
        "model": row[6],
        "prompt_version": row[7],
        "edited_by_user": bool(row[8]),
        "generated_at": row[9].astimezone(timezone.utc).isoformat() if row[9] else None,
        "created_at": row[10].astimezone(timezone.utc).isoformat() if row[10] else None,
        "updated_at": row[11].astimezone(timezone.utc).isoformat() if row[11] else None,
    }


_SCRIPT_COLUMNS = (
    "topic_id::text, status, draft, ai_original, requirements, duration_sec, model, prompt_version, "
    "edited_by_user, generated_at, created_at, updated_at"
)

_EMPTY_SCRIPT: dict[str, Any] = {
    "status": "none",
    "draft": None,
    "ai_original": None,
    "requirements": None,
    "duration_sec": None,
    "model": None,
    "prompt_version": None,
    "edited_by_user": False,
    "generated_at": None,
    "created_at": None,
    "updated_at": None,
}


def get_script(conn: Any, topic_id: Any) -> dict[str, Any]:
    """读取选题脚本草稿；选题不存在 404，无草稿返回 status='none'。"""
    normalized = _normalize_topic_id(topic_id)
    _fetch_topic(conn, normalized)
    row = conn.execute(
        f"SELECT {_SCRIPT_COLUMNS} FROM topic_scripts WHERE topic_id = %s",
        (normalized,),
    ).fetchone()
    if row is None:
        return {"topic_id": normalized, **_EMPTY_SCRIPT}
    return _row_to_script(row)


def _clean_requirements(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ScriptInvalidInput("requirements 必须是字符串")
    text = value.strip()
    if len(text) > MAX_REQUIREMENTS_LEN:
        raise ScriptInvalidInput(f"requirements 不能超过 {MAX_REQUIREMENTS_LEN} 个字符")
    return text or None


def _clean_duration(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ScriptInvalidInput("duration_sec 必须是 15–600 的整数")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ScriptInvalidInput("duration_sec 必须是 15–600 的整数") from None
    if not (MIN_DURATION_SEC <= number <= MAX_DURATION_SEC):
        raise ScriptInvalidInput(f"duration_sec 需在 {MIN_DURATION_SEC}–{MAX_DURATION_SEC} 之间")
    return number


def generate_script(
    conn: Any,
    topic_id: Any,
    *,
    requirements: Any = None,
    duration_sec: Any = None,
    confirm: bool = False,
    settings: Settings | None = None,
    opener: Callable[..., Any] | None = None,
    llm_call: Callable[[list[dict[str, str]]], Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """生成（或确认覆盖）选题脚本草稿；返回完整脚本记录。"""
    normalized = _normalize_topic_id(topic_id)
    _fetch_topic(conn, normalized)
    cleaned_requirements = _clean_requirements(requirements)
    cleaned_duration = _clean_duration(duration_sec)
    current = now or datetime.now(timezone.utc)

    existing = conn.execute(
        "SELECT status, edited_by_user FROM topic_scripts WHERE topic_id = %s",
        (normalized,),
    ).fetchone()
    if existing is not None and (existing[0] == "edited" or bool(existing[1])) and not confirm:
        raise ScriptOverwriteConfirm("该选题已存在人工编辑过的脚本草稿；重新生成会覆盖草稿，请传 confirm=true 确认")

    context = build_script_context(conn, normalized)
    messages = build_script_messages(context, requirements=cleaned_requirements, duration_sec=cleaned_duration)

    settings = settings or get_settings()
    model_name: str | None = None
    if llm_call is not None:
        try:
            raw = llm_call(messages)
        except llm_module.LLMCallError as exc:
            raise ScriptLLMCallFailed(str(exc)) from exc
        content = str(getattr(raw, "content", raw))
        model_name = getattr(raw, "model", None) or getattr(settings, "llm_model", None) or "stub"
    else:
        try:
            completion = budget.guarded_chat_completion(
                conn,
                messages,
                purpose="topic_script",
                settings=settings,
                timeout=settings.llm_timeout_sec,
                temperature=0.4,
                json_mode=True,
            )
        except llm_module.LLMNotConfiguredError as exc:
            raise ScriptLLMNotConfigured(str(exc)) from exc
        except budget.BudgetExceededError as exc:
            raise ScriptBudgetExceeded(str(exc)) from exc
        except llm_module.LLMCallError as exc:
            raise ScriptLLMCallFailed(str(exc)) from exc
        content = completion.content
        model_name = completion.model

    draft = _parse_script_response(content)

    row = conn.execute(
        f"""
        INSERT INTO topic_scripts
            (topic_id, status, draft, ai_original, requirements, duration_sec, model, prompt_version,
             edited_by_user, generated_at, created_at, updated_at)
        VALUES (%s, 'draft', %s, %s, %s, %s, %s, %s, false, %s, %s, %s)
        ON CONFLICT (topic_id) DO UPDATE
           SET status = 'draft',
               draft = EXCLUDED.draft,
               ai_original = EXCLUDED.ai_original,
               requirements = EXCLUDED.requirements,
               duration_sec = EXCLUDED.duration_sec,
               model = EXCLUDED.model,
               prompt_version = EXCLUDED.prompt_version,
               edited_by_user = false,
               generated_at = EXCLUDED.generated_at,
               updated_at = EXCLUDED.updated_at
        RETURNING {_SCRIPT_COLUMNS}
        """,
        (
            normalized,
            Jsonb(draft),
            Jsonb(draft),
            cleaned_requirements,
            cleaned_duration,
            model_name,
            SCRIPT_PROMPT_VERSION,
            current,
            current,
            current,
        ),
    ).fetchone()
    return _row_to_script(row)


def save_script(
    conn: Any,
    topic_id: Any,
    draft: Any,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """人工保存编辑后的脚本草稿：status='edited'、edited_by_user=true，保留原 ai_original。"""
    normalized = _normalize_topic_id(topic_id)
    _fetch_topic(conn, normalized)
    cleaned = validate_script_draft(draft)
    current = now or datetime.now(timezone.utc)
    row = conn.execute(
        f"""
        INSERT INTO topic_scripts
            (topic_id, status, draft, ai_original, edited_by_user, created_at, updated_at)
        VALUES (%s, 'edited', %s, %s, true, %s, %s)
        ON CONFLICT (topic_id) DO UPDATE
           SET status = 'edited',
               draft = EXCLUDED.draft,
               ai_original = COALESCE(topic_scripts.ai_original, EXCLUDED.ai_original),
               edited_by_user = true,
               updated_at = EXCLUDED.updated_at
        RETURNING {_SCRIPT_COLUMNS}
        """,
        (normalized, Jsonb(cleaned), Jsonb(cleaned), current, current),
    ).fetchone()
    return _row_to_script(row)


__all__ = [
    "SCRIPT_PROMPT_VERSION",
    "ScriptError",
    "TopicNotFound",
    "ScriptInvalidInput",
    "ScriptOverwriteConfirm",
    "ScriptOutputError",
    "ScriptLLMNotConfigured",
    "ScriptBudgetExceeded",
    "ScriptLLMCallFailed",
    "validate_script_draft",
    "build_script_context",
    "build_script_messages",
    "get_script",
    "generate_script",
    "save_script",
]