"""爆款拆解服务（T5-F2/F3/F4）：Prompt v1、JSON 校验、LLM 调用（预算守卫）、报告读写与要点提取。"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from psycopg.types.json import Jsonb

from app import llm as llm_module
from app.analysis import budget
from app.config import Settings, get_settings
from app.jobs.handlers import HandlerResult, PermanentJobError
from app.jobs.queue import JobRow, ensure_utc

logger = logging.getLogger("tracklens.analysis")

PROMPT_VERSION = "breakdown_v1"
PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "breakdown_v1.md"
TRANSCRIPT_MAX_CHARS = 6000
MAX_INVALID_OUTPUT_ATTEMPTS = 2  # 首次 + 非法输出重试 1 次

PROMPT_FIELD_LIMITS: dict[str, int] = {
    "topic_type": 30,
    "audience": 60,
    "hook": 200,
    "emotion": 80,
}
STRUCTURE_MIN_ITEMS, STRUCTURE_MAX_ITEMS = 2, 8
STRUCTURE_PART_MAX, STRUCTURE_CONTENT_MAX = 20, 120
GOLDEN_MIN_ITEMS, GOLDEN_MAX_ITEMS, GOLDEN_ITEM_MAX = 1, 6, 80
PLAYBOOK_MIN_ITEMS, PLAYBOOK_MAX_ITEMS, PLAYBOOK_ITEM_MAX = 1, 6, 120
RISKS_MAX_ITEMS, RISK_ITEM_MAX = 5, 120


class BreakdownValidationError(ValueError):
    """拆解报告不符合 JSON Schema 或字段约束。"""

    def __init__(self, message: str, *, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.errors = list(errors or [message])


def _clean_text(value: Any, *, field: str, max_len: int, errors: list[str], min_len: int = 1) -> str | None:
    if not isinstance(value, str):
        errors.append(f"{field} 必须是字符串")
        return None
    text = value.strip()
    if len(text) < min_len:
        errors.append(f"{field} 不能为空")
        return None
    if len(text) > max_len:
        errors.append(f"{field} 不能超过 {max_len} 个字符（当前 {len(text)}）")
        return None
    return text


def _clean_str_list(
    value: Any,
    *,
    field: str,
    min_items: int,
    max_items: int,
    item_max_len: int,
    errors: list[str],
) -> list[str] | None:
    if not isinstance(value, list):
        errors.append(f"{field} 必须是字符串数组")
        return None
    if not (min_items <= len(value) <= max_items):
        errors.append(f"{field} 需包含 {min_items}–{max_items} 条（当前 {len(value)}）")
        return None
    result: list[str] = []
    for index, item in enumerate(value):
        cleaned = _clean_text(item, field=f"{field}[{index}]", max_len=item_max_len, errors=errors)
        if cleaned is None:
            return None
        result.append(cleaned)
    return result


def validate_report(data: Any) -> dict[str, Any]:
    """校验并归一化拆解报告；非法时抛 BreakdownValidationError（带 errors 列表）。"""
    if not isinstance(data, dict):
        raise BreakdownValidationError("拆解报告必须是 JSON 对象", errors=["report 必须是 JSON 对象"])
    errors: list[str] = []
    topic_type = _clean_text(data.get("topic_type"), field="topic_type", max_len=PROMPT_FIELD_LIMITS["topic_type"], errors=errors)
    audience = _clean_text(data.get("audience"), field="audience", max_len=PROMPT_FIELD_LIMITS["audience"], errors=errors)
    hook = _clean_text(data.get("hook"), field="hook", max_len=PROMPT_FIELD_LIMITS["hook"], errors=errors)
    emotion = _clean_text(data.get("emotion"), field="emotion", max_len=PROMPT_FIELD_LIMITS["emotion"], errors=errors)

    structure_raw = data.get("structure")
    structure: list[dict[str, str]] | None = None
    if not isinstance(structure_raw, list):
        errors.append("structure 必须是数组")
    elif not (STRUCTURE_MIN_ITEMS <= len(structure_raw) <= STRUCTURE_MAX_ITEMS):
        errors.append(f"structure 需包含 {STRUCTURE_MIN_ITEMS}–{STRUCTURE_MAX_ITEMS} 段（当前 {len(structure_raw)}）")
    else:
        structure = []
        for index, item in enumerate(structure_raw):
            if not isinstance(item, dict):
                errors.append(f"structure[{index}] 必须是对象 {{part, content}}")
                continue
            part = _clean_text(item.get("part"), field=f"structure[{index}].part", max_len=STRUCTURE_PART_MAX, errors=errors)
            content = _clean_text(item.get("content"), field=f"structure[{index}].content", max_len=STRUCTURE_CONTENT_MAX, errors=errors)
            if part is not None and content is not None:
                structure.append({"part": part, "content": content})

    golden_lines = _clean_str_list(
        data.get("golden_lines"), field="golden_lines", min_items=GOLDEN_MIN_ITEMS, max_items=GOLDEN_MAX_ITEMS,
        item_max_len=GOLDEN_ITEM_MAX, errors=errors,
    )
    playbook = _clean_str_list(
        data.get("playbook"), field="playbook", min_items=PLAYBOOK_MIN_ITEMS, max_items=PLAYBOOK_MAX_ITEMS,
        item_max_len=PLAYBOOK_ITEM_MAX, errors=errors,
    )
    risks = _clean_str_list(
        data.get("risks", []), field="risks", min_items=0, max_items=RISKS_MAX_ITEMS,
        item_max_len=RISK_ITEM_MAX, errors=errors,
    )

    if errors:
        raise BreakdownValidationError("拆解报告字段不合法：" + "；".join(errors[:5]), errors=errors)
    return {
        "topic_type": topic_type,
        "audience": audience,
        "hook": hook,
        "structure": structure,
        "emotion": emotion,
        "golden_lines": golden_lines,
        "playbook": playbook,
        "risks": risks,
    }


def parse_breakdown_response(text: Any) -> dict[str, Any]:
    """解析模型输出（容忍 ```json 代码块包裹）并校验；非法抛 BreakdownValidationError。"""
    if not isinstance(text, str) or not text.strip():
        raise BreakdownValidationError("模型输出为空", errors=["模型输出为空"])
    cleaned = text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    if not cleaned.startswith("{"):
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise BreakdownValidationError(f"模型输出不是合法 JSON：{exc.msg}", errors=[f"JSON 解析失败：{exc.msg}"]) from None
    return validate_report(parsed)


def _load_prompt() -> str:
    try:
        return PROMPT_PATH.read_text(encoding="utf-8")
    except OSError:
        raise PermanentJobError(f"提示词文件缺失：{PROMPT_PATH}") from None


def fetch_work_context(conn: Any, work_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT w.id::text, w.platform, w.platform_work_id, w.title, w.description, w.hashtags, w.work_type,
               w.duration_sec, w.publish_time, w.digg, w.comment_count, w.collect_count, w.share_count,
               w.play_count, w.engagement, w.viral_index, w.rising_score, w.analysis_status, w.analysis_error,
               w.analysis_mark, a.nickname, a.followers, t.transcript
        FROM works w
        JOIN accounts a ON a.id = w.account_id
        LEFT JOIN work_transcripts t ON t.work_id = w.id
        WHERE w.id = %s
        """,
        (work_id,),
    ).fetchone()
    if row is None:
        return None
    keys = (
        "id", "platform", "platform_work_id", "title", "description", "hashtags", "work_type",
        "duration_sec", "publish_time", "digg", "comment_count", "collect_count", "share_count",
        "play_count", "engagement", "viral_index", "rising_score", "analysis_status", "analysis_error",
        "analysis_mark", "author_nickname", "author_followers", "transcript",
    )
    data = dict(zip(keys, row))
    data["hashtags"] = list(data.get("hashtags") or [])
    return data


def build_breakdown_messages(work: dict[str, Any], transcript: str | None = None) -> list[dict[str, str]]:
    """构造拆解 Prompt 消息：system = breakdown_v1.md，user = 作品结构化信息 + 口播转写（截断）。"""
    hashtags = " ".join(f"#{tag}" for tag in (work.get("hashtags") or [])) or "（无）"
    duration = work.get("duration_sec")
    duration_text = f"{duration} 秒" if duration is not None else "未知"
    play_text = work.get("play_count") if work.get("play_count") is not None else "未知（对标作品通常不可得）"
    viral_text = work.get("viral_index") if work.get("viral_index") is not None else "未知（样本不足或未计算）"
    rising_text = work.get("rising_score") if work.get("rising_score") is not None else "未知"
    transcript_text = (transcript or "").strip()
    if transcript_text:
        transcript_text = transcript_text[:TRANSCRIPT_MAX_CHARS]
        transcript_block = f"【口播转写】\n{transcript_text}"
    else:
        transcript_block = "【口播转写】\n（无转写；请主要依据标题、文案与话题标签分析，不要编造未提供的视频画面或台词）"
    user_content = "\n".join(
        [
            "【作品信息】",
            f"标题：{work.get('title') or '（无）'}",
            f"文案：{work.get('description') or '（无）'}",
            f"话题标签：{hashtags}",
            f"作品类型：{work.get('work_type') or '未知'} · 时长：{duration_text} · 发布时间：{work.get('publish_time') or '未知'}",
            f"作者：{work.get('author_nickname') or '未知'}（粉丝 {work.get('author_followers') if work.get('author_followers') is not None else '未知'}）",
            (
                f"互动数据：点赞 {work.get('digg') or 0} · 评论 {work.get('comment_count') or 0} · "
                f"收藏 {work.get('collect_count') or 0} · 转发 {work.get('share_count') or 0} · 播放 {play_text}"
            ),
            f"爆款指数：{viral_text} · 起飞指数：{rising_text}",
            "",
            transcript_block,
            "",
            "请严格按系统要求输出 JSON 对象（字段：topic_type / audience / hook / structure / emotion / golden_lines / playbook / risks）。",
        ]
    )
    return [
        {"role": "system", "content": _load_prompt()},
        {"role": "user", "content": user_content},
    ]


def _mark_failed(conn: Any, work_id: str, reason: str) -> None:
    try:
        conn.execute(
            "UPDATE works SET analysis_status = 'failed', analysis_error = %s WHERE id = %s",
            (reason[:1000], work_id),
        )
    except Exception:  # noqa: BLE001
        logger.exception("analysis.mark_failed_error", extra={"event": "analysis_mark_failed_error", "work_id": work_id})


def _upsert_analysis(
    conn: Any,
    work_id: str,
    report: dict[str, Any],
    *,
    status: str,
    model: str | None,
    prompt_version: str | None,
    edited_by_user: bool,
    now: datetime,
) -> None:
    conn.execute(
        """
        INSERT INTO work_analyses
            (work_id, status, report, ai_report_original, model, prompt_version, edited_by_user, created_at, updated_at)
        VALUES (%s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s)
        ON CONFLICT (work_id) DO UPDATE SET
            status = EXCLUDED.status,
            report = EXCLUDED.report,
            ai_report_original = COALESCE(EXCLUDED.ai_report_original, work_analyses.ai_report_original),
            model = COALESCE(EXCLUDED.model, work_analyses.model),
            prompt_version = COALESCE(EXCLUDED.prompt_version, work_analyses.prompt_version),
            edited_by_user = EXCLUDED.edited_by_user,
            updated_at = EXCLUDED.updated_at
        """,
        (
            work_id,
            status,
            Jsonb(report),
            Jsonb(report) if edited_by_user is False else None,
            model,
            prompt_version,
            edited_by_user,
            now,
            now,
        ),
    )


def run_work_analysis(
    conn: Any,
    job: JobRow,
    *,
    llm_call: Callable[[list[dict[str, str]]], Any] | None = None,
    llm_opener: Any | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> HandlerResult:
    """执行 work_analysis 任务：读取作品与转写 → LLM（预算守卫）→ JSON 校验（非法重试 1 次）→ 写 work_analyses。"""
    current = ensure_utc(now)
    try:
        work_id = str(uuid.UUID(str(job.target_id)))
    except (ValueError, AttributeError, TypeError):
        raise PermanentJobError(f"work_analysis job has invalid target_id: {job.target_id!r}") from None
    work = fetch_work_context(conn, work_id)
    if work is None:
        raise PermanentJobError(f"work not found: {work_id}")
    settings = settings or get_settings()
    messages = build_breakdown_messages(work, work.get("transcript"))

    conn.execute("UPDATE works SET analysis_status = 'running', analysis_error = NULL WHERE id = %s", (work_id,))

    def call_llm() -> str:
        if llm_call is not None:
            result = llm_call(messages)
            if hasattr(result, "content"):
                return str(result.content)
            return str(result)
        completion = budget.guarded_chat_completion(
            conn,
            messages,
            purpose="work_analysis",
            settings=settings,
            timeout=settings.llm_timeout_sec,
            opener=llm_opener,
            temperature=0.2,
            json_mode=True,
        )
        return completion.content

    report: dict[str, Any] | None = None
    last_error: str | None = None
    attempts = 0
    for attempt in range(1, MAX_INVALID_OUTPUT_ATTEMPTS + 1):
        attempts = attempt
        try:
            text = call_llm()
        except llm_module.LLMNotConfiguredError as exc:
            reason = f"llm_not_configured: {exc}"
            _mark_failed(conn, work_id, reason)
            raise PermanentJobError(reason[:1000]) from None
        except budget.BudgetExceededError as exc:
            reason = f"llm_budget_exceeded: {exc}"
            _mark_failed(conn, work_id, reason)
            raise PermanentJobError(reason[:1000]) from None
        except llm_module.LLMCallError as exc:
            reason = f"llm_call_failed: {exc}"
            _mark_failed(conn, work_id, reason)
            raise PermanentJobError(reason[:1000]) from None
        except Exception as exc:  # noqa: BLE001
            reason = f"llm_call_error: {type(exc).__name__}: {exc}"
            _mark_failed(conn, work_id, reason)
            raise PermanentJobError(reason[:1000]) from None
        try:
            report = parse_breakdown_response(text)
            last_error = None
            break
        except BreakdownValidationError as exc:
            last_error = f"invalid_output: {exc}"
            logger.warning(
                "analysis.invalid_output",
                extra={"event": "analysis_invalid_output", "work_id": work_id, "attempt": attempt, "error": str(exc)[:300]},
            )

    if report is None:
        reason = last_error or "invalid_output: 未知错误"
        _mark_failed(conn, work_id, reason)
        raise PermanentJobError(reason[:1000])

    model_name = settings.llm_model if llm_call is None else "injected-llm"
    with conn.transaction():
        _upsert_analysis(
            conn,
            work_id,
            report,
            status="draft",
            model=model_name,
            prompt_version=PROMPT_VERSION,
            edited_by_user=False,
            now=current,
        )
        conn.execute("UPDATE works SET analysis_status = 'done', analysis_error = NULL WHERE id = %s", (work_id,))

    logger.info(
        "analysis.done",
        extra={
            "event": "analysis_done",
            "work_id": work_id,
            "model": model_name,
            "prompt_version": PROMPT_VERSION,
            "attempts": attempts,
        },
    )
    return HandlerResult(
        items_count=1,
        request_info={
            "work_analysis": {
                "work_id": work_id,
                "model": model_name,
                "prompt_version": PROMPT_VERSION,
                "attempts": attempts,
            }
        },
    )


# --------------------------------------------------------------------------- 报告读写（T5-F3）


def get_analysis(conn: Any, work_id: str) -> dict[str, Any] | None:
    """读取作品拆解状态与报告；作品不存在返回 None。"""
    row = conn.execute(
        "SELECT analysis_status, analysis_error, analysis_mark FROM works WHERE id = %s", (work_id,)
    ).fetchone()
    if row is None:
        return None
    analysis_row = conn.execute(
        """
        SELECT status, report, ai_report_original, model, prompt_version, edited_by_user, created_at, updated_at
        FROM work_analyses WHERE work_id = %s
        """,
        (work_id,),
    ).fetchone()
    analysis = None
    if analysis_row is not None:
        analysis = {
            "status": analysis_row[0],
            "report": analysis_row[1],
            "ai_report_original": analysis_row[2],
            "model": analysis_row[3],
            "prompt_version": analysis_row[4],
            "edited_by_user": bool(analysis_row[5]),
            "created_at": analysis_row[6],
            "updated_at": analysis_row[7],
        }
    return {
        "work_id": work_id,
        "status": row[0],
        "error": row[1],
        "analysis_mark": row[2],
        "analysis": analysis,
    }


def save_manual_report(conn: Any, work_id: str, report: Any, *, now: datetime | None = None) -> dict[str, Any] | None:
    """保存人工修订（整份报告校验；status=final, edited_by_user=true，保留 ai_report_original）。"""
    current = ensure_utc(now)
    normalized = validate_report(report)
    exists = conn.execute("SELECT 1 FROM work_analyses WHERE work_id = %s", (work_id,)).fetchone()
    if exists is None:
        return None
    with conn.transaction():
        conn.execute(
            """
            UPDATE work_analyses
            SET report = %s::jsonb, status = 'final', edited_by_user = true, updated_at = %s
            WHERE work_id = %s
            """,
            (Jsonb(normalized), current, work_id),
        )
        conn.execute("UPDATE works SET analysis_status = 'done', analysis_error = NULL WHERE id = %s", (work_id,))
    return get_analysis(conn, work_id)


def resolve_point_excerpt(report: dict[str, Any], point: str, index: int | None = None) -> tuple[str, str]:
    """拆解要点 → (insight_type, excerpt)：(hook→hook, structure→structure, golden_line→golden_line, risk→counter_example)。"""
    idx = 0 if index is None else int(index)
    if point == "hook":
        return "hook", str(report.get("hook") or "").strip()
    if point == "structure":
        items = report.get("structure") or []
        if not items:
            raise BreakdownValidationError("该报告没有结构分段可转灵感")
        if not (0 <= idx < len(items)):
            raise BreakdownValidationError(f"structure index 越界（共 {len(items)} 段）")
        item = items[idx]
        if isinstance(item, dict):
            part = str(item.get("part") or "").strip()
            content = str(item.get("content") or "").strip()
            return "structure", f"{part}：{content}" if part else content
        return "structure", str(item)
    if point == "golden_line":
        items = report.get("golden_lines") or []
        if not items:
            raise BreakdownValidationError("该报告没有金句可转灵感")
        if not (0 <= idx < len(items)):
            raise BreakdownValidationError(f"golden_line index 越界（共 {len(items)} 条）")
        return "golden_line", str(items[idx])
    if point == "risk":
        items = report.get("risks") or []
        if not items:
            raise BreakdownValidationError("该报告没有风险点可转灵感")
        if not (0 <= idx < len(items)):
            raise BreakdownValidationError(f"risk index 越界（共 {len(items)} 条）")
        return "counter_example", str(items[idx])
    raise BreakdownValidationError(f"不支持的拆解要点类型：{point!r}（允许 hook / structure / golden_line / risk）")


__all__ = [
    "PROMPT_VERSION",
    "PROMPT_PATH",
    "BreakdownValidationError",
    "validate_report",
    "parse_breakdown_response",
    "fetch_work_context",
    "build_breakdown_messages",
    "run_work_analysis",
    "get_analysis",
    "save_manual_report",
    "resolve_point_excerpt",
]
