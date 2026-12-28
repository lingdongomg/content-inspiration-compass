"""T5 分析路由：文案转写（Whisper）与爆款拆解（LLM）的触发、查询、人工修订、重新生成与要点转灵感。"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field

from app import db
from app import llm as llm_module
from app.analysis import breakdown, budget, transcription
from app.config import Settings
from app.errors import AppError, bad_request, conflict, not_found
from app.inspirations import service as inspiration_service
from app.jobs import queue

router = APIRouter(prefix="/api/works", tags=["analysis"])


class TranscriptUpdateRequest(BaseModel):
    transcript: str = Field(min_length=1, max_length=20000)


class AnalysisUpdateRequest(BaseModel):
    report: dict[str, Any]


class AnalysisRegenerateRequest(BaseModel):
    confirm: bool = Field(default=False, description="已有报告时必须为 true，确认覆盖后再重新生成")


class AnalysisInspirationRequest(BaseModel):
    point: Literal["hook", "structure", "golden_line", "risk"]
    index: int | None = Field(default=None, ge=0, description="structure / golden_line / risk 列表的下标（从 0 开始）")
    my_judgment: str | None = Field(default=None, max_length=1000)
    tags: list[str] | None = Field(default=None, max_length=20)


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _parse_work_id(work_id: str) -> str:
    try:
        return str(uuid.UUID(work_id))
    except (ValueError, AttributeError, TypeError):
        raise not_found("work", work_id) from None


def _transcript_payload(conn: Any, work_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT transcript, language, model, duration_sec, media_fingerprint, created_at, updated_at
        FROM work_transcripts WHERE work_id = %s
        """,
        (work_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "transcript": row[0],
        "language": row[1],
        "model": row[2],
        "duration_sec": row[3],
        "media_fingerprint": row[4],
        "created_at": row[5],
        "updated_at": row[6],
    }


def _precheck_llm(conn: Any, settings: Settings) -> None:
    """入队前双重检查之一：未配置 Key → 503；当日预算用尽 → 429。"""
    try:
        budget.precheck_llm(conn, settings=settings)
    except llm_module.LLMNotConfiguredError as exc:
        raise AppError("LLM_NOT_CONFIGURED", str(exc), status_code=503) from None
    except budget.BudgetExceededError as exc:
        raise AppError("LLM_BUDGET_EXCEEDED", str(exc), status_code=429) from None


# --------------------------------------------------------------------------- 文案转写（T5-F1）


@router.get("/{work_id}/transcript")
def get_transcript(work_id: str, request: Request) -> dict:
    normalized = _parse_work_id(work_id)
    with _connect(request) as conn:
        work = conn.execute(
            "SELECT transcript_status, transcript_error FROM works WHERE id = %s", (normalized,)
        ).fetchone()
        if work is None:
            raise not_found("work", work_id)
        return {
            "work_id": normalized,
            "status": work[0],
            "error": work[1],
            "transcript": _transcript_payload(conn, normalized),
        }


@router.post("/{work_id}/transcript")
def trigger_transcript(
    work_id: str,
    request: Request,
    response: Response,
    force: bool = Query(default=False, description="true 时忽略缓存重新下载并转写"),
) -> dict:
    """触发转写：已转写且指纹有效 → 200 命中缓存；否则入队 work_transcript（202），由 worker 执行不阻塞 API。"""
    normalized = _parse_work_id(work_id)
    with _connect(request) as conn:
        work = conn.execute(
            "SELECT transcript_status, transcript_error FROM works WHERE id = %s", (normalized,)
        ).fetchone()
        if work is None:
            raise not_found("work", work_id)
        status, error = str(work[0]), work[1]
        existing = _transcript_payload(conn, normalized)
        if not force and existing is not None and existing["transcript"].strip():
            if status != "done":
                conn.execute("UPDATE works SET transcript_status = 'done', transcript_error = NULL WHERE id = %s", (normalized,))
            response.status_code = 200
            return {
                "work_id": normalized,
                "status": "done",
                "cached": True,
                "job_id": None,
                "already_running": False,
                "transcript": existing,
            }
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_WORK_TRANSCRIPT,
            target_type="work",
            target_id=normalized,
            dedupe_key=f"work_transcript:{normalized}",
            priority=queue.JOB_PRIORITIES[queue.JOB_WORK_TRANSCRIPT],
            payload={"force": bool(force)},
        )
        if job_id:
            conn.execute(
                "UPDATE works SET transcript_status = 'pending', transcript_error = NULL WHERE id = %s", (normalized,)
            )
            response.status_code = 202
            return {
                "work_id": normalized,
                "status": "pending",
                "cached": False,
                "job_id": job_id,
                "already_running": False,
                "transcript": None,
            }
        response.status_code = 202
        return {
            "work_id": normalized,
            "status": status if status in ("pending", "running") else "pending",
            "cached": False,
            "error": error,
            "job_id": None,
            "already_running": True,
            "transcript": existing,
        }


@router.put("/{work_id}/transcript")
def update_transcript(work_id: str, payload: TranscriptUpdateRequest, request: Request) -> dict:
    """人工编辑转写文案（保留缓存指纹与模型信息）；没有转写记录时 404。"""
    normalized = _parse_work_id(work_id)
    with _connect(request) as conn:
        work = conn.execute("SELECT 1 FROM works WHERE id = %s", (normalized,)).fetchone()
        if work is None:
            raise not_found("work", work_id)
        try:
            updated = transcription.update_transcript_text(conn, normalized, payload.transcript)
        except ValueError as exc:
            raise bad_request(str(exc)) from None
        if not updated:
            raise AppError("TRANSCRIPT_NOT_FOUND", "尚未生成转写文案，无法编辑", status_code=404)
        return {
            "work_id": normalized,
            "status": "done",
            "error": None,
            "transcript": _transcript_payload(conn, normalized),
        }


# --------------------------------------------------------------------------- 爆款拆解（T5-F2 / F3）


@router.get("/{work_id}/analysis")
def get_analysis(work_id: str, request: Request) -> dict:
    normalized = _parse_work_id(work_id)
    with _connect(request) as conn:
        result = breakdown.get_analysis(conn, normalized)
    if result is None:
        raise not_found("work", work_id)
    return result


@router.post("/{work_id}/analysis", status_code=202)
def generate_analysis(work_id: str, request: Request) -> dict:
    """发起爆款拆解（入队 work_analysis）。已有报告 → 409（请走重新生成并确认）；运行中 → 202 去重。"""
    normalized = _parse_work_id(work_id)
    settings = _settings(request)
    with _connect(request) as conn:
        work = conn.execute("SELECT analysis_status FROM works WHERE id = %s", (normalized,)).fetchone()
        if work is None:
            raise not_found("work", work_id)
        status = str(work[0])
        if status in ("pending", "running"):
            job_id = queue.enqueue(
                conn,
                job_type=queue.JOB_WORK_ANALYSIS,
                target_type="work",
                target_id=normalized,
                dedupe_key=f"work_analysis:{normalized}",
                priority=queue.JOB_PRIORITIES[queue.JOB_WORK_ANALYSIS],
                payload={},
            )
            return {"work_id": normalized, "status": status, "job_id": job_id, "already_running": job_id is None}
        existing = conn.execute("SELECT 1 FROM work_analyses WHERE work_id = %s", (normalized,)).fetchone()
        if existing is not None:
            raise conflict("已有拆解报告；如需覆盖请调用重新生成并确认", details={"requires_regenerate": True})
        _precheck_llm(conn, settings)
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_WORK_ANALYSIS,
            target_type="work",
            target_id=normalized,
            dedupe_key=f"work_analysis:{normalized}",
            priority=queue.JOB_PRIORITIES[queue.JOB_WORK_ANALYSIS],
            payload={},
        )
        if job_id is None:
            return {"work_id": normalized, "status": status, "job_id": None, "already_running": True}
        conn.execute("UPDATE works SET analysis_status = 'pending', analysis_error = NULL WHERE id = %s", (normalized,))
        return {"work_id": normalized, "status": "pending", "job_id": job_id, "already_running": False}


@router.put("/{work_id}/analysis")
def update_analysis(work_id: str, payload: AnalysisUpdateRequest, request: Request) -> dict:
    """保存人工修订：整份报告校验通过后写入，status=final、edited_by_user=true（保留 AI 原文）。"""
    normalized = _parse_work_id(work_id)
    try:
        breakdown.validate_report(payload.report)
    except breakdown.BreakdownValidationError as exc:
        raise bad_request(str(exc), details={"errors": exc.errors}) from None
    with _connect(request) as conn:
        work = conn.execute("SELECT 1 FROM works WHERE id = %s", (normalized,)).fetchone()
        if work is None:
            raise not_found("work", work_id)
        updated = breakdown.save_manual_report(conn, normalized, payload.report)
        if updated is None:
            raise AppError("ANALYSIS_NOT_FOUND", "尚未生成拆解报告，无法保存人工修订", status_code=404)
        return updated


@router.post("/{work_id}/analysis/regenerate", status_code=202)
def regenerate_analysis(work_id: str, payload: AnalysisRegenerateRequest, request: Request) -> dict:
    """重新生成拆解报告：已有报告时必须 confirm=true（覆盖前二次确认）；旧报告在新报告成功前保留。"""
    normalized = _parse_work_id(work_id)
    settings = _settings(request)
    with _connect(request) as conn:
        work = conn.execute("SELECT analysis_status FROM works WHERE id = %s", (normalized,)).fetchone()
        if work is None:
            raise not_found("work", work_id)
        status = str(work[0])
        existing = conn.execute("SELECT 1 FROM work_analyses WHERE work_id = %s", (normalized,)).fetchone()
        if existing is not None and not payload.confirm:
            raise conflict("重新生成将覆盖当前报告，请确认后重试", details={"requires_confirm": True})
        if status in ("pending", "running"):
            job_id = queue.enqueue(
                conn,
                job_type=queue.JOB_WORK_ANALYSIS,
                target_type="work",
                target_id=normalized,
                dedupe_key=f"work_analysis:{normalized}",
                priority=queue.JOB_PRIORITIES[queue.JOB_WORK_ANALYSIS],
                payload={},
            )
            return {"work_id": normalized, "status": status, "job_id": job_id, "already_running": job_id is None}
        _precheck_llm(conn, settings)
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_WORK_ANALYSIS,
            target_type="work",
            target_id=normalized,
            dedupe_key=f"work_analysis:{normalized}",
            priority=queue.JOB_PRIORITIES[queue.JOB_WORK_ANALYSIS],
            payload={"regenerate": True},
        )
        if job_id is None:
            return {"work_id": normalized, "status": status, "job_id": None, "already_running": True}
        conn.execute("UPDATE works SET analysis_status = 'pending', analysis_error = NULL WHERE id = %s", (normalized,))
        return {"work_id": normalized, "status": "pending", "job_id": job_id, "already_running": False}


@router.post("/{work_id}/analysis/inspiration")
def breakdown_point_to_inspiration(
    work_id: str, payload: AnalysisInspirationRequest, request: Request, response: Response
) -> dict:
    """拆解要点转灵感卡：hook→hook、structure→structure、golden_line→golden_line、risk→counter_example（source_type=work）。"""
    normalized = _parse_work_id(work_id)
    with _connect(request) as conn:
        info = breakdown.get_analysis(conn, normalized)
        if info is None:
            raise not_found("work", work_id)
        if info["analysis"] is None:
            raise conflict("尚未生成拆解报告，请先生成拆解")
        try:
            insight_type, excerpt = breakdown.resolve_point_excerpt(
                info["analysis"]["report"], payload.point, payload.index
            )
        except breakdown.BreakdownValidationError as exc:
            raise bad_request(str(exc)) from None
        try:
            with conn.transaction():
                card = inspiration_service.create_work_inspiration(
                    conn,
                    normalized,
                    insight_type=insight_type,
                    excerpt=excerpt,
                    my_judgment=payload.my_judgment,
                    tags=payload.tags,
                )
        except inspiration_service.InspirationValidationError as exc:
            raise bad_request(str(exc)) from None
    response.status_code = 201 if card.get("created") else 200
    return card
