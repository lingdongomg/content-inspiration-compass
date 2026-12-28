"""灵感卡路由（T3-F5 起提供统一创建入口；T7 扩展 CRUD / 状态流）。"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field

from app import db
from app.errors import bad_request, not_found
from app.exports import collect_pages, tabular_response
from app.inspirations import service as inspiration_service

router = APIRouter(prefix="/api/inspirations", tags=["inspirations"])


class InspirationCreateRequest(BaseModel):
    source_type: Literal["work", "comment", "hot_item", "hot_word", "manual"]
    source_id: str | None = Field(default=None, max_length=200)
    source_url: str | None = Field(default=None, max_length=2000)
    excerpt: str | None = Field(default=None, max_length=2000)
    insight_type: Literal["topic", "hook", "structure", "golden_line", "demand", "counter_example", "other"] | None = None
    my_judgment: str | None = Field(default=None, max_length=1000)
    track_id: str | None = None
    tags: list[str] | None = Field(default=None, max_length=20)


class InspirationUpdateRequest(BaseModel):
    excerpt: str | None = Field(default=None, max_length=2000)
    insight_type: Literal["topic", "hook", "structure", "golden_line", "demand", "counter_example", "other"] | None = None
    my_judgment: str | None = Field(default=None, max_length=1000)
    tags: list[str] | None = Field(default=None, max_length=20)
    track_id: str | None = None
    status: Literal["new", "evaluated", "adopted", "dropped"] | None = None


class InspirationBatchDeleteRequest(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


def _parse_inspiration_id(raw: str) -> str:
    try:
        return str(uuid.UUID(raw))
    except (ValueError, AttributeError, TypeError):
        raise not_found("inspiration", raw) from None


@router.get("")
def list_inspirations(
    request: Request,
    status: str | None = Query(default=None),
    insight_type: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    track_id: str | None = Query(default=None),
    source_type: str | None = Query(default=None),
    q: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    """灵感库列表（状态 / 洞察类型 / 标签 / 赛道 / 来源类型 / 关键词 + 分页）。"""
    with _connect(request) as conn:
        try:
            return inspiration_service.list_inspirations(
                conn,
                status=status,
                insight_type=insight_type,
                tag=tag,
                track_id=track_id,
                source_type=source_type,
                q=q,
                page=page,
                page_size=page_size,
            )
        except inspiration_service.InspirationValidationError as exc:
            raise bad_request(str(exc)) from None


@router.post("/batch-delete")
def batch_delete_inspirations(payload: InspirationBatchDeleteRequest, request: Request) -> dict:
    """批量删除已放弃（status=dropped）的灵感卡；其余状态与不存在的 id 跳过并返回原因。"""
    with _connect(request) as conn:
        try:
            return inspiration_service.batch_delete_inspirations(conn, payload.ids)
        except inspiration_service.InspirationValidationError as exc:
            raise bad_request(str(exc)) from None


@router.get("/export")
def export_inspirations(
    request: Request,
    status: str | None = Query(default=None),
    insight_type: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    track_id: str | None = Query(default=None),
    source_type: str | None = Query(default=None),
    q: str | None = Query(default=None),
    format: Literal["csv", "xlsx"] = Query(default="csv"),
) -> Response:
    """按灵感库列表同一组筛选导出 CSV/Excel。"""
    try:
        with _connect(request) as conn:
            items = collect_pages(
                lambda page: inspiration_service.list_inspirations(
                    conn, status=status, insight_type=insight_type, tag=tag, track_id=track_id,
                    source_type=source_type, q=q, page=page, page_size=100,
                )
            )
    except inspiration_service.InspirationValidationError as exc:
        raise bad_request(str(exc)) from None
    headers = ["灵感ID", "来源类型", "来源ID", "来源链接", "摘录", "洞察类型", "我的判断", "标签", "赛道ID", "状态", "来源对象标题", "来源对象链接", "创建时间", "更新时间"]
    rows = [
        [
            item["id"], item["source_type"], item["source_id"], item["source_url"], item["excerpt"],
            item["insight_type"], item["my_judgment"], item["tags"], item["track_id"], item["status"],
            (item.get("source_resolved") or {}).get("title"), (item.get("source_resolved") or {}).get("href"),
            item["created_at"], item["updated_at"],
        ]
        for item in items
    ]
    return tabular_response(headers=headers, rows=rows, filename_base="tracklens-inspirations", fmt=format)


@router.get("/{inspiration_id}")
def get_inspiration(inspiration_id: str, request: Request) -> dict:
    """灵感卡详情（含来源解析与已关联选题）。"""
    normalized = _parse_inspiration_id(inspiration_id)
    with _connect(request) as conn:
        card = inspiration_service.get_inspiration_detail(conn, normalized)
    if card is None:
        raise not_found("inspiration", inspiration_id)
    return card


@router.patch("/{inspiration_id}")
def update_inspiration(inspiration_id: str, payload: InspirationUpdateRequest, request: Request) -> dict:
    """编辑灵感卡（摘录 / 类型 / 判断 / 标签 / 赛道 / 状态）；状态变化写 activity_logs。"""
    normalized = _parse_inspiration_id(inspiration_id)
    patch = payload.model_dump(exclude_unset=True)
    if not patch:
        raise bad_request("没有可更新的字段")
    with _connect(request) as conn:
        try:
            updated = inspiration_service.update_inspiration(conn, normalized, patch)
        except inspiration_service.InspirationValidationError as exc:
            raise bad_request(str(exc)) from None
    if updated is None:
        raise not_found("inspiration", inspiration_id)
    return updated


@router.post("")
def create_inspiration(payload: InspirationCreateRequest, request: Request, response: Response) -> dict:
    """统一创建灵感卡（跨来源）：来源存在性校验、摘录默认值、同来源同类型去重；新建 201 / 已存在 200。"""
    with _connect(request) as conn:
        try:
            with conn.transaction():
                card = inspiration_service.create_inspiration(
                    conn,
                    source_type=payload.source_type,
                    source_id=payload.source_id,
                    source_url=payload.source_url,
                    excerpt=payload.excerpt,
                    insight_type=payload.insight_type,
                    my_judgment=payload.my_judgment,
                    track_id=payload.track_id,
                    tags=payload.tags,
                )
        except inspiration_service.InspirationValidationError as exc:
            raise bad_request(str(exc)) from None
        except inspiration_service.InspirationSourceNotFound as exc:
            raise not_found("inspiration_source", payload.source_id) from None
    response.status_code = 201 if card.get("created") else 200
    return card
