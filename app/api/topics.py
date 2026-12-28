"""选题卡路由（T7-F3/F4/F5）：合并创建 / 列表 / 看板 / 详情 / 编辑 / 状态迁移 / 我的作品关联。"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from app import db
from app.errors import AppError, bad_request, not_found
from app.exports import tabular_response
from app.topics import calendar_view
from app.topics import script as script_service
from app.topics import service as topic_service

router = APIRouter(prefix="/api/topics", tags=["topics"])
my_works_router = APIRouter(prefix="/api/my-works", tags=["my-works"])


class TopicCreateRequest(BaseModel):
    title_candidates: list[str] = Field(default_factory=list, max_length=5)
    angle: str | None = Field(default=None, max_length=500)
    audience: str | None = Field(default=None, max_length=300)
    expected_highlight: str | None = Field(default=None, max_length=300)
    reference_work_ids: list[str] | None = None
    inspiration_ids: list[str] | None = None
    track_id: str | None = None
    planned_date: str | None = None


class TopicUpdateRequest(BaseModel):
    title_candidates: list[str] | None = None
    angle: str | None = Field(default=None, max_length=500)
    audience: str | None = Field(default=None, max_length=300)
    expected_highlight: str | None = Field(default=None, max_length=300)
    reference_work_ids: list[str] | None = None
    inspiration_ids: list[str] | None = None
    my_work_ids: list[str] | None = None
    track_id: str | None = None
    planned_date: str | None = None


class TopicTransitionRequest(BaseModel):
    to_status: str = Field(min_length=1, max_length=20)
    my_work_id: str | None = None
    my_work_ids: list[str] | None = None
    published_at: str | None = None


class ScriptGenerateRequest(BaseModel):
    requirements: Any = None
    duration_sec: Any = None
    confirm: bool = False


class ScriptSaveRequest(BaseModel):
    draft: Any = None


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


def _parse_topic_id(raw: str) -> str:
    try:
        return str(uuid.UUID(raw))
    except (ValueError, AttributeError, TypeError):
        raise not_found("topic", raw) from None


def _handle_error(exc: Exception) -> Exception:
    if isinstance(exc, topic_service.TopicNotFound):
        return not_found("topic", str(exc))
    if isinstance(exc, topic_service.TopicTransitionError):
        return AppError(
            "INVALID_TOPIC_TRANSITION",
            str(exc),
            status_code=409,
            details={
                "from": exc.from_status,
                "to": exc.to_status,
                "allowed": exc.allowed,
                "allowed_labels": [topic_service.STATUS_LABELS[s] for s in exc.allowed],
            },
        )
    if isinstance(exc, topic_service.TopicValidationError):
        return bad_request(str(exc))
    return exc


@router.get("/board")
def topic_board(request: Request) -> dict:
    """选题看板：按 6 个状态分列（待评估/已排期/脚本中/已发布/已复盘/已放弃）与迁移规则。"""
    with _connect(request) as conn:
        return topic_service.get_board(conn)


@router.get("")
def list_topics(
    request: Request,
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    with _connect(request) as conn:
        try:
            return topic_service.list_topics(conn, status=status, page=page, page_size=page_size)
        except topic_service.TopicValidationError as exc:
            raise bad_request(str(exc)) from None


@router.post("", status_code=201)
def create_topic(payload: TopicCreateRequest, request: Request) -> dict:
    """合并创建选题卡（≥1 个标题候选；可挂 1..N 张灵感卡；自动汇总参考作品与来源链）。"""
    with _connect(request) as conn:
        try:
            return topic_service.create_topic(
                conn,
                title_candidates=payload.title_candidates,
                angle=payload.angle,
                audience=payload.audience,
                expected_highlight=payload.expected_highlight,
                reference_work_ids=payload.reference_work_ids,
                inspiration_ids=payload.inspiration_ids,
                track_id=payload.track_id,
                planned_date=payload.planned_date,
            )
        except (topic_service.TopicValidationError, topic_service.TopicNotFound) as exc:
            raise _handle_error(exc) from None


@router.get("/export")
def export_topics(
    request: Request,
    status: str | None = Query(default=None),
    format: Literal["csv", "xlsx"] = Query(default="csv"),
) -> Response:
    """按选题卡状态筛选导出 CSV/Excel（全部字段 + 灵感/我的作品计数）。"""
    with _connect(request) as conn:
        try:
            result = topic_service.list_topics(conn, status=status, page=1, page_size=5000)
        except topic_service.TopicValidationError as exc:
            raise bad_request(str(exc)) from None
    headers = ["选题ID", "标题候选", "切入角度", "目标人群", "预期亮点", "状态", "计划日期", "发布时间", "灵感卡数", "我的作品数", "参考作品ID", "主关联我的作品ID", "赛道ID", "创建时间", "更新时间"]
    rows = [
        [
            item["id"], item["title_candidates"], item["angle"], item["audience"], item["expected_highlight"],
            item["status_label"], item["planned_date"], item["published_at"], item.get("inspiration_count", 0),
            item.get("my_work_count", 0), item["reference_work_ids"], item["my_work_id"], item["track_id"],
            item["created_at"], item["updated_at"],
        ]
        for item in result["items"]
    ]
    return tabular_response(headers=headers, rows=rows, filename_base="tracklens-topics", fmt=format)


@router.get("/calendar")
def topic_calendar(
    request: Request,
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
) -> dict:
    """内容日历：区间内每天的排期（planned_date）与已发布（published_at 东八区日期）选题，缺省当前自然月。"""
    with _connect(request) as conn:
        try:
            return calendar_view.get_calendar(conn, start, end)
        except calendar_view.CalendarValidationError as exc:
            raise bad_request(str(exc)) from None


@router.get("/{topic_id}")
def get_topic(topic_id: str, request: Request) -> dict:
    normalized = _parse_topic_id(topic_id)
    with _connect(request) as conn:
        topic = topic_service.get_topic(conn, normalized)
    if topic is None:
        raise not_found("topic", topic_id)
    return topic


@router.patch("/{topic_id}")
def update_topic(topic_id: str, payload: TopicUpdateRequest, request: Request) -> dict:
    """编辑选题卡字段 / 调整来源灵感卡 / 关联我的作品。"""
    normalized = _parse_topic_id(topic_id)
    patch: dict[str, Any] = payload.model_dump(exclude_unset=True)
    if not patch:
        raise bad_request("没有可更新的字段")
    with _connect(request) as conn:
        try:
            return topic_service.update_topic(conn, normalized, patch)
        except (topic_service.TopicValidationError, topic_service.TopicNotFound) as exc:
            raise _handle_error(exc) from None


@router.post("/{topic_id}/transition")
def transition_topic(topic_id: str, payload: TopicTransitionRequest, request: Request) -> dict:
    """受校验的状态迁移（非法迁移 409 + 允许的下一状态列表）；发布时可关联我的作品并记录 published_at。"""
    normalized = _parse_topic_id(topic_id)
    with _connect(request) as conn:
        try:
            topic, warning = topic_service.transition_topic(
                conn,
                normalized,
                payload.to_status,
                my_work_id=payload.my_work_id,
                my_work_ids=payload.my_work_ids,
                published_at=payload.published_at,
            )
        except (topic_service.TopicValidationError, topic_service.TopicNotFound, topic_service.TopicTransitionError) as exc:
            raise _handle_error(exc) from None
    return {"topic": topic, "warning": warning}


def _handle_script_error(exc: script_service.ScriptError) -> AppError:
    return AppError(exc.code, str(exc), status_code=exc.status_code)


@router.get("/{topic_id}/script")
def get_topic_script(topic_id: str, request: Request) -> dict:
    """读取选题脚本草稿（无草稿 status='none'；选题不存在 404）。"""
    with _connect(request) as conn:
        try:
            return script_service.get_script(conn, topic_id)
        except script_service.ScriptError as exc:
            raise _handle_script_error(exc) from None


@router.post("/{topic_id}/script/generate")
def generate_topic_script(topic_id: str, payload: ScriptGenerateRequest, request: Request) -> dict:
    """基于选题卡生成 AI 脚本大纲（受 LLM 预算守卫；已编辑草稿需 confirm=true 才覆盖）。"""
    settings = request.app.state.settings
    with _connect(request) as conn:
        try:
            return script_service.generate_script(
                conn,
                topic_id,
                requirements=payload.requirements,
                duration_sec=payload.duration_sec,
                confirm=bool(payload.confirm),
                settings=settings,
            )
        except script_service.ScriptError as exc:
            raise _handle_script_error(exc) from None


@router.put("/{topic_id}/script")
def save_topic_script(topic_id: str, payload: ScriptSaveRequest, request: Request) -> dict:
    """保存人工编辑后的脚本草稿（status='edited'、edited_by_user=true，保留 ai_original）。"""
    if payload.draft is None:
        raise bad_request("缺少 draft 字段")
    with _connect(request) as conn:
        try:
            return script_service.save_script(conn, topic_id, payload.draft)
        except script_service.ScriptError as exc:
            raise _handle_script_error(exc) from None


@my_works_router.get("")
def list_my_works(request: Request, limit: int = Query(default=100, ge=1, le=500)) -> dict:
    """我的作品下拉选项（T7-F5 发布关联用；T8 扩展导入/编辑/复盘）。"""
    with _connect(request) as conn:
        return topic_service.list_my_works(conn, limit=limit)
