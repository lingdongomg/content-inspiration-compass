"""T6 评论区挖掘路由：采集触发/状态、评论列表与导出、聚类洞察、需求清单、神评标记、带引用问答。"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field

from app import db
from app import llm as llm_module
from app.analysis import budget
from app.comments import clustering as comment_clustering
from app.comments import qa as comment_qa
from app.comments import service as comment_service
from app.errors import AppError, bad_request, not_found
from app.jobs import queue

router = APIRouter(prefix="/api/works", tags=["comments"])
comments_router = APIRouter(prefix="/api/comments", tags=["comments"])


class CommentSyncBatchRequest(BaseModel):
    work_ids: list[str] = Field(min_length=1, max_length=100)


class CommentQARequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)


class CommentPatchRequest(BaseModel):
    quote_mark: Literal["golden_line", "hook"] | None = None


class AutoCollectRequest(BaseModel):
    limit: int | None = Field(default=None, ge=1, le=100)


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


def _parse_work_id(work_id: str) -> str:
    try:
        return str(uuid.UUID(work_id))
    except (ValueError, AttributeError, TypeError):
        raise not_found("work", work_id) from None


def _parse_comment_id(comment_id: str) -> str:
    try:
        return str(uuid.UUID(comment_id))
    except (ValueError, AttributeError, TypeError):
        raise not_found("comment", comment_id) from None


def _llm_error(exc: Exception) -> AppError:
    if isinstance(exc, llm_module.LLMNotConfiguredError):
        return AppError("LLM_NOT_CONFIGURED", str(exc), status_code=503)
    if isinstance(exc, budget.BudgetExceededError):
        return AppError("LLM_BUDGET_EXCEEDED", str(exc), status_code=429)
    if isinstance(exc, llm_module.LLMCallError):
        return AppError("LLM_CALL_FAILED", str(exc), status_code=502)
    return AppError("COMMENT_QA_FAILED", f"评论问答失败：{type(exc).__name__}", status_code=500)


# --------------------------------------------------------------------------- 采集触发与状态


@router.get("/{work_id}/comments/status")
def comment_sync_status(work_id: str, request: Request) -> dict:
    normalized = _parse_work_id(work_id)
    with _connect(request) as conn:
        status = comment_service.get_comment_status(conn, normalized)
    if status is None:
        raise not_found("work", work_id)
    return status


@router.post("/{work_id}/comments/sync", status_code=202)
def trigger_comment_sync(work_id: str, request: Request) -> dict:
    """手动采集/补采评论（不受 BI 阈值限制；活跃任务去重）。"""
    normalized = _parse_work_id(work_id)
    with _connect(request) as conn:
        result = comment_service.enqueue_comment_sync(conn, normalized)
    if result is None:
        raise not_found("work", work_id)
    return result


@router.post("/{work_id}/comments/replies/sync", status_code=202)
def trigger_comment_replies_sync(work_id: str, request: Request) -> dict:
    """1.1.6 二级回复专项补采：主评论已完成采集且存在回复缺口时，仅补采二级回复。"""
    normalized = _parse_work_id(work_id)
    with _connect(request) as conn:
        result = comment_service.enqueue_comment_replies_sync(conn, normalized)
    if result is None:
        raise not_found("work", work_id)
    return result


@router.post("/{work_id}/comments/cluster", status_code=202)
def trigger_comment_cluster(work_id: str, request: Request) -> dict:
    """触发作品评论聚类 + 意图标注 + 需求清单（comment_cluster 任务，活跃去重）。"""
    normalized = _parse_work_id(work_id)
    with _connect(request) as conn:
        exists = conn.execute(
            "SELECT comment_cluster_status FROM works WHERE id = %s", (normalized,)
        ).fetchone()
        if exists is None:
            raise not_found("work", work_id)
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_COMMENT_CLUSTER,
            target_type="work",
            target_id=normalized,
            dedupe_key=f"comment_cluster:{normalized}",
            priority=queue.JOB_PRIORITIES[queue.JOB_COMMENT_CLUSTER],
        )
        if job_id is not None:
            conn.execute(
                "UPDATE works SET comment_cluster_status = 'pending', comment_cluster_error = NULL WHERE id = %s",
                (normalized,),
            )
            status = "pending"
        else:
            status = str(exists[0])
        return {
            "work_id": normalized,
            "job_id": job_id,
            "already_running": job_id is None,
            "status": status,
        }


@comments_router.post("/sync-batch")
def trigger_comment_sync_batch(payload: CommentSyncBatchRequest, request: Request) -> dict:
    """批量入队评论采集（最多 100 个作品）；逐项返回入队/去重/不存在结果。"""
    normalized_ids: list[str] = []
    for raw in payload.work_ids:
        try:
            normalized = str(uuid.UUID(str(raw)))
        except (ValueError, AttributeError, TypeError):
            raise bad_request(f"work_ids 包含非法 UUID：{raw!r}") from None
        if normalized not in normalized_ids:
            normalized_ids.append(normalized)
    items: list[dict] = []
    with _connect(request) as conn:
        for work_id in normalized_ids:
            result = comment_service.enqueue_comment_sync(conn, work_id)
            if result is None:
                items.append({"work_id": work_id, "job_id": None, "already_running": False, "status": "not_found"})
            else:
                items.append(result)
    return {
        "items": items,
        "enqueued": sum(1 for item in items if item.get("job_id")),
        "already_running": sum(1 for item in items if item.get("already_running")),
        "not_found": sum(1 for item in items if item.get("status") == "not_found"),
    }


# --------------------------------------------------------------------------- 评论列表 / 导出 / 洞察 / 需求


@router.get("/{work_id}/comments")
def list_work_comments(
    work_id: str,
    request: Request,
    sort: str = Query(default="digg_desc", description="digg_desc / time_desc / time_asc"),
    q: str | None = Query(default=None, max_length=100),
    min_digg: int | None = Query(default=None, ge=0),
    only_replies: bool = Query(default=False, description="仅看二级回复（扁平列表）"),
    intent_label: str | None = Query(default=None),
    cluster_id: str | None = Query(default=None),
    top_only: bool = Query(default=False, description="仅看神评候选"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    """作品评论列表：默认主评论树（回复挂载在主评论下），支持排序/搜索/高赞阈值/仅回复/意图/聚类筛选。"""
    normalized = _parse_work_id(work_id)
    with _connect(request) as conn:
        try:
            result = comment_service.list_work_comments(
                conn,
                normalized,
                sort=sort,
                q=q,
                min_digg=min_digg,
                only_replies=only_replies,
                intent_label=intent_label,
                cluster_id=cluster_id,
                top_only=top_only,
                page=page,
                page_size=page_size,
            )
        except ValueError as exc:
            raise bad_request(str(exc)) from None
    if result is None:
        raise not_found("work", work_id)
    return result


@router.get("/{work_id}/comments/export")
def export_work_comments(
    work_id: str,
    request: Request,
    format: str = Query(default="csv", description="csv / xlsx"),
    mask: bool = Query(default=False, description="脱敏：隐藏评论者昵称与平台评论 ID"),
    sort: str = Query(default="digg_desc"),
    q: str | None = Query(default=None, max_length=100),
    min_digg: int | None = Query(default=None, ge=0),
    only_replies: bool = Query(default=False),
    intent_label: str | None = Query(default=None),
    cluster_id: str | None = Query(default=None),
    top_only: bool = Query(default=False),
) -> Response:
    """按与列表一致的筛选条件导出评论 CSV/Excel（扁平行，行数 = matched_total）。"""
    normalized = _parse_work_id(work_id)
    with _connect(request) as conn:
        try:
            result = comment_service.export_work_comments(
                conn,
                normalized,
                fmt=format,
                mask=mask,
                sort=sort,
                q=q,
                min_digg=min_digg,
                only_replies=only_replies,
                intent_label=intent_label,
                cluster_id=cluster_id,
                top_only=top_only,
            )
        except ValueError as exc:
            raise bad_request(str(exc)) from None
    if result is None:
        raise not_found("work", work_id)
    headers = {
        "Content-Disposition": f'attachment; filename="{result["filename"]}"',
        "X-Export-Rows": str(result["rows"]),
    }
    return Response(content=result["content"], media_type=result["media_type"], headers=headers)


@router.get("/{work_id}/comments/insights")
def work_comment_insights(work_id: str, request: Request) -> dict:
    """评论洞察聚合：状态/计量、意图分布、聚类簇（含样本与比例）、高赞神评、需求清单。"""
    normalized = _parse_work_id(work_id)
    with _connect(request) as conn:
        result = comment_clustering.get_comment_insights(conn, normalized, settings=request.app.state.settings)
    if result is None:
        raise not_found("work", work_id)
    return result


@router.get("/{work_id}/demands")
def work_comment_demands(work_id: str, request: Request) -> dict:
    """需求清单（由持久化 comment_demands 聚合，含代表评论与原文引用）。"""
    normalized = _parse_work_id(work_id)
    with _connect(request) as conn:
        result = comment_clustering.get_comment_insights(conn, normalized, settings=request.app.state.settings)
    if result is None:
        raise not_found("work", work_id)
    items = result["demands"]
    return {
        "work_id": normalized,
        "cluster_status": result["cluster_status"],
        "items": items,
        "total": len(items),
    }


@router.post("/{work_id}/comment-qa")
def work_comment_qa(work_id: str, payload: CommentQARequest, request: Request) -> dict:
    """带引用的评论问答：返回 answer / refused / citations / usage；受 LLM 预算熔断与记账约束。"""
    normalized = _parse_work_id(work_id)
    settings = request.app.state.settings
    with _connect(request) as conn:
        try:
            result = comment_qa.answer_comment_question(
                conn,
                normalized,
                payload.question,
                settings=settings,
                llm_call=getattr(request.app.state, "comment_qa_llm_call", None),
            )
        except comment_qa.CommentQAError as exc:
            raise bad_request(str(exc)) from None
        except (llm_module.LLMError, budget.BudgetExceededError) as exc:
            raise _llm_error(exc) from None
    if result is None:
        raise not_found("work", work_id)
    return result


@comments_router.get("")
def list_all_comments(
    request: Request,
    sort: str = Query(default="digg_desc", description="digg_desc / time_desc / time_asc"),
    q: str | None = Query(default=None, max_length=100),
    min_digg: int | None = Query(default=None, ge=0),
    only_replies: bool = Query(default=False, description="仅看二级回复"),
    intent_label: str | None = Query(default=None),
    top_only: bool = Query(default=False, description="仅看神评候选"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    """全部作品评论（跨作品扁平列表）：支持排序/搜索/高赞阈值/意图/仅回复/神评筛选，并返回全局统计摘要。"""
    with _connect(request) as conn:
        try:
            return comment_service.list_all_comments(
                conn,
                sort=sort,
                q=q,
                min_digg=min_digg,
                only_replies=only_replies,
                intent_label=intent_label,
                top_only=top_only,
                page=page,
                page_size=page_size,
            )
        except ValueError as exc:
            raise bad_request(str(exc)) from None


@comments_router.get("/export")
def export_all_comments(
    request: Request,
    format: str = Query(default="csv", description="csv / xlsx"),
    mask: bool = Query(default=False, description="脱敏：隐藏评论者昵称与平台评论 ID"),
    sort: str = Query(default="digg_desc"),
    q: str | None = Query(default=None, max_length=100),
    min_digg: int | None = Query(default=None, ge=0),
    only_replies: bool = Query(default=False),
    intent_label: str | None = Query(default=None),
    top_only: bool = Query(default=False),
) -> Response:
    """导出全部作品评论（沿用列表筛选条件；CSV/XLSX/脱敏）。"""
    with _connect(request) as conn:
        try:
            result = comment_service.export_all_comments(
                conn, fmt=format, mask=mask, sort=sort, q=q, min_digg=min_digg,
                only_replies=only_replies, intent_label=intent_label, top_only=top_only,
            )
        except ValueError as exc:
            raise bad_request(str(exc)) from None
    headers = {
        "Content-Disposition": f'attachment; filename="{result["filename"]}"',
        "X-Export-Rows": str(result["rows"]),
    }
    return Response(content=result["content"], media_type=result["media_type"], headers=headers)


@comments_router.post("/auto-collect")
def auto_collect_comments(request: Request, payload: AutoCollectRequest | None = None) -> dict:
    """自动采集高价值作品评论（按爆款指数→互动量→发布时间挑选未采作品，受每日配额约束）。"""
    limit = payload.limit if payload is not None else None
    with _connect(request) as conn:
        return comment_service.enqueue_auto_comment_sync(
            conn, settings=request.app.state.settings, limit=limit
        )


@comments_router.patch("/{comment_id}")
def patch_comment(comment_id: str, payload: CommentPatchRequest, request: Request) -> dict:
    """标记评论为「可复用金句 / 钩子」或取消标记。"""
    normalized = _parse_comment_id(comment_id)
    patch = payload.model_dump(exclude_unset=True)
    if "quote_mark" not in patch:
        raise bad_request("没有可更新的字段（仅支持 quote_mark）")
    with _connect(request) as conn:
        try:
            updated = comment_service.update_comment_quote_mark(conn, normalized, patch["quote_mark"])
        except ValueError as exc:
            raise bad_request(str(exc)) from None
    if updated is None:
        raise not_found("comment", comment_id)
    return updated
