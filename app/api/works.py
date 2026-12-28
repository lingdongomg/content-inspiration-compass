"""作品路由（T3-F2 起）：手动重算单作品指标；列表 / 详情 / 快照 / 转灵感在 T3-F3–F5 扩展。"""

from __future__ import annotations

import uuid

from typing import Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field

from app import db
from app.errors import bad_request, not_found
from app.exports import collect_pages, tabular_response
from app.inspirations import service as inspiration_service
from app.metrics.thresholds import MetricThresholds
from app.works import detail as works_detail
from app.works import listing
from app.works import marks as works_marks
from app.works.metrics import compute_work_metrics

router = APIRouter(prefix="/api/works", tags=["works"])


class WorkMarksRequest(BaseModel):
    is_favorited: bool | None = None
    analysis_mark: Literal["none", "pending", "done", "referenced"] | None = None


class WorkInspirationRequest(BaseModel):
    insight_type: Literal["topic", "hook", "structure", "golden_line", "demand", "counter_example", "other"] = "topic"
    excerpt: str | None = Field(default=None, max_length=2000)
    my_judgment: str | None = Field(default=None, max_length=1000)
    tags: list[str] | None = Field(default=None, max_length=20)


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


def parse_work_id(raw: str) -> str:
    try:
        return str(uuid.UUID(raw))
    except (ValueError, AttributeError, TypeError):
        raise not_found("work", raw) from None


def _parse_filters(
    *,
    account: str | None,
    group: str | None,
    group_match: str,
    tag: str | None,
    tag_match: str,
    q: str | None,
    publish_from: str | None,
    publish_to: str | None,
    duration_min: str | None,
    duration_max: str | None,
    engagement_min: str | None,
    engagement_max: str | None,
    viral_min: str | None,
    viral_max: str | None,
    rising_min: str | None,
    rising_max: str | None,
    is_viral: bool | None,
    is_rising: bool | None,
    is_low_fan_viral: bool | None,
    analysis_status: str | None,
    analysis_mark: str | None,
    favorite: bool | None,
    has_inspiration: bool | None,
    work_type: str | None,
) -> listing.WorkFilters:
    """解析列表/筛选项接口共用的查询参数；非法参数由 listing 层兜底校验并转为 400。"""
    try:
        return listing.parse_filters(
            account=account,
            group=group,
            group_match=group_match,
            tag=tag,
            tag_match=tag_match,
            q=q,
            publish_from=publish_from,
            publish_to=publish_to,
            duration_min=duration_min,
            duration_max=duration_max,
            engagement_min=engagement_min,
            engagement_max=engagement_max,
            viral_min=viral_min,
            viral_max=viral_max,
            rising_min=rising_min,
            rising_max=rising_max,
            is_viral=is_viral,
            is_rising=is_rising,
            is_low_fan_viral=is_low_fan_viral,
            analysis_status=analysis_status,
            analysis_mark=analysis_mark,
            favorite=favorite,
            has_inspiration=has_inspiration,
            work_type=work_type,
        )
    except listing.WorkQueryError as exc:
        raise bad_request(str(exc)) from None


@router.get("")
def list_works(
    request: Request,
    account: str | None = Query(default=None, description="账号 ID，逗号分隔"),
    group: str | None = Query(default=None, description="分组 ID，逗号分隔"),
    group_match: str = Query(default="any", description="any=任一分组 / all=全部命中"),
    tag: str | None = Query(default=None, description="账号标签 ID，逗号分隔"),
    tag_match: str = Query(default="any", description="any=任一标签 / all=全部命中"),
    q: str | None = Query(default=None, description="标题/文案关键词"),
    publish_from: str | None = Query(default=None, description="发布时间起（YYYY-MM-DD 或 ISO 时间）"),
    publish_to: str | None = Query(default=None, description="发布时间止"),
    duration_min: str | None = Query(default=None, description="时长下限（秒）"),
    duration_max: str | None = Query(default=None, description="时长上限（秒）"),
    engagement_min: str | None = Query(default=None, description="互动量 E 下限"),
    engagement_max: str | None = Query(default=None, description="互动量 E 上限"),
    viral_min: str | None = Query(default=None, description="爆款指数 BI 下限"),
    viral_max: str | None = Query(default=None, description="爆款指数 BI 上限"),
    rising_min: str | None = Query(default=None, description="起飞指数下限"),
    rising_max: str | None = Query(default=None, description="起飞指数上限"),
    is_viral: bool | None = Query(default=None, description="是否爆款"),
    is_rising: bool | None = Query(default=None, description="是否起飞中"),
    is_low_fan_viral: bool | None = Query(default=None, description="是否低粉爆款"),
    analysis_status: str | None = Query(default=None, description="拆解状态（none/pending/running/done/failed）"),
    analysis_mark: str | None = Query(default=None, description="拆解标记（none/pending/done/referenced）"),
    favorite: bool | None = Query(default=None, description="是否已收藏"),
    has_inspiration: bool | None = Query(default=None, description="是否已入灵感"),
    work_type: str | None = Query(default=None, description="作品类型（video/image/other）"),
    sort: str = Query(default="publish_time", description="排序字段"),
    order: str | None = Query(default=None, description="asc / desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=24, ge=1, le=100),
) -> dict:
    """作品库列表：多维筛选 + 白名单排序 + 分页（T3-F3）。"""
    filters = _parse_filters(
        account=account, group=group, group_match=group_match, tag=tag, tag_match=tag_match, q=q,
        publish_from=publish_from, publish_to=publish_to, duration_min=duration_min, duration_max=duration_max,
        engagement_min=engagement_min, engagement_max=engagement_max, viral_min=viral_min, viral_max=viral_max,
        rising_min=rising_min, rising_max=rising_max, is_viral=is_viral, is_rising=is_rising,
        is_low_fan_viral=is_low_fan_viral, analysis_status=analysis_status, analysis_mark=analysis_mark,
        favorite=favorite, has_inspiration=has_inspiration, work_type=work_type,
    )
    with _connect(request) as conn:
        try:
            return listing.list_works(conn, filters, sort=sort, order=order, page=page, page_size=page_size)
        except listing.WorkQueryError as exc:
            raise bad_request(str(exc)) from None


@router.get("/filters")
def work_filter_options(
    request: Request,
    account: str | None = Query(default=None),
    group: str | None = Query(default=None),
    group_match: str = Query(default="any"),
    tag: str | None = Query(default=None),
    tag_match: str = Query(default="any"),
) -> dict:
    """筛选项联动：标签/分组筛选 → 账号、分组、标签候选范围（T3-F3）。"""
    filters = _parse_filters(
        account=account, group=group, group_match=group_match, tag=tag, tag_match=tag_match, q=None,
        publish_from=None, publish_to=None, duration_min=None, duration_max=None, engagement_min=None,
        engagement_max=None, viral_min=None, viral_max=None, rising_min=None, rising_max=None,
        is_viral=None, is_rising=None, is_low_fan_viral=None, analysis_status=None, analysis_mark=None,
        favorite=None, has_inspiration=None, work_type=None,
    )
    with _connect(request) as conn:
        return listing.get_filter_options(conn, filters=filters)


@router.get("/export")
def export_works(
    request: Request,
    account: str | None = Query(default=None),
    group: str | None = Query(default=None),
    group_match: str = Query(default="any"),
    tag: str | None = Query(default=None),
    tag_match: str = Query(default="any"),
    q: str | None = Query(default=None),
    publish_from: str | None = Query(default=None),
    publish_to: str | None = Query(default=None),
    duration_min: str | None = Query(default=None),
    duration_max: str | None = Query(default=None),
    engagement_min: str | None = Query(default=None),
    engagement_max: str | None = Query(default=None),
    viral_min: str | None = Query(default=None),
    viral_max: str | None = Query(default=None),
    rising_min: str | None = Query(default=None),
    rising_max: str | None = Query(default=None),
    is_viral: bool | None = Query(default=None),
    is_rising: bool | None = Query(default=None),
    is_low_fan_viral: bool | None = Query(default=None),
    analysis_status: str | None = Query(default=None),
    analysis_mark: str | None = Query(default=None),
    favorite: bool | None = Query(default=None),
    has_inspiration: bool | None = Query(default=None),
    work_type: str | None = Query(default=None),
    sort: str = Query(default="publish_time"),
    order: str | None = Query(default=None),
    format: Literal["csv", "xlsx"] = Query(default="csv"),
) -> Response:
    """按作品库列表同一组筛选/排序导出 CSV/Excel（最多 5000 行）。"""
    filters = _parse_filters(
        account=account, group=group, group_match=group_match, tag=tag, tag_match=tag_match, q=q,
        publish_from=publish_from, publish_to=publish_to, duration_min=duration_min, duration_max=duration_max,
        engagement_min=engagement_min, engagement_max=engagement_max, viral_min=viral_min, viral_max=viral_max,
        rising_min=rising_min, rising_max=rising_max, is_viral=is_viral, is_rising=is_rising,
        is_low_fan_viral=is_low_fan_viral, analysis_status=analysis_status, analysis_mark=analysis_mark,
        favorite=favorite, has_inspiration=has_inspiration, work_type=work_type,
    )
    with _connect(request) as conn:
        try:
            items = collect_pages(
                lambda page: listing.list_works(conn, filters, sort=sort, order=order, page=page, page_size=100)
            )
        except listing.WorkQueryError as exc:
            raise bad_request(str(exc)) from None
    headers = ["作品ID", "平台作品ID", "标题", "文案", "作者", "作者粉丝", "发布时间", "时长(秒)", "类型", "点赞", "评论", "收藏", "分享", "播放", "互动量E", "互动率IR", "爆款指数BI", "起飞指数", "爆款", "起飞中", "低粉爆款", "拆解状态", "转写状态", "拆解标记", "来源", "已入灵感", "作品链接"]
    rows = [
        [
            item["id"], item["platform_work_id"], item["title"], item["description"],
            (item.get("author") or {}).get("nickname"), (item.get("author") or {}).get("followers"),
            item["publish_time"], item["duration_sec"], item["work_type"], item["digg"], item["comment_count"],
            item["collect_count"], item["share_count"], item["play_count"], item["engagement"], item["interaction_rate"],
            item["viral_index"], item["rising_score"], item["is_viral"], item["is_rising"], item["is_low_fan_viral"],
            item["analysis_status"], item["transcript_status"], item["analysis_mark"], item["source"],
            item["has_inspiration"], item.get("share_url") or "",
        ]
        for item in items
    ]
    return tabular_response(headers=headers, rows=rows, filename_base="tracklens-works", fmt=format)


@router.get("/{work_id}")
def get_work_detail(work_id: str, request: Request) -> dict:
    """作品详情：基础信息 + 指标 + 快照序列（缺失为 null）+ 转写/拆解/评论/灵感入口状态。"""
    normalized = parse_work_id(work_id)
    with _connect(request) as conn:
        detail = works_detail.get_work_detail(conn, normalized)
    if detail is None:
        raise not_found("work", work_id)
    return detail


@router.get("/{work_id}/snapshots")
def get_work_snapshots(work_id: str, request: Request) -> dict:
    """作品快照序列（按 captured_at 升序；缺失值为 null，不补零）。"""
    normalized = parse_work_id(work_id)
    with _connect(request) as conn:
        snapshots = works_detail.get_work_snapshots(conn, normalized)
    if snapshots is None:
        raise not_found("work", work_id)
    return {"work_id": normalized, "items": snapshots, "total": len(snapshots)}


@router.patch("/{work_id}/marks")
def update_work_marks(work_id: str, payload: WorkMarksRequest, request: Request) -> dict:
    """更新作品收藏 / 拆解标记（部分更新，至少提供一项）。"""
    normalized = parse_work_id(work_id)
    kwargs: dict[str, object] = {}
    if payload.is_favorited is not None:
        kwargs["is_favorited"] = payload.is_favorited
    if payload.analysis_mark is not None:
        kwargs["analysis_mark"] = payload.analysis_mark
    if not kwargs:
        raise bad_request("至少提供 is_favorited 或 analysis_mark 之一")
    with _connect(request) as conn:
        try:
            marks = works_marks.update_work_marks(conn, normalized, **kwargs)
        except works_marks.MarksValidationError as exc:
            raise bad_request(str(exc)) from None
    if marks is None:
        raise not_found("work", work_id)
    return marks


@router.post("/{work_id}/inspiration")
def create_work_inspiration(
    work_id: str,
    payload: WorkInspirationRequest,
    request: Request,
    response: Response,
) -> dict:
    """一键转灵感：创建 source_type=work 的灵感卡并回填 analysis_mark=referenced；重复点击返回已有卡片。"""
    normalized = parse_work_id(work_id)
    with _connect(request) as conn:
        exists = conn.execute("SELECT 1 FROM works WHERE id = %s", (normalized,)).fetchone()
        if exists is None:
            raise not_found("work", work_id)
        try:
            with conn.transaction():
                card = inspiration_service.create_work_inspiration(
                    conn,
                    normalized,
                    insight_type=payload.insight_type,
                    excerpt=payload.excerpt,
                    my_judgment=payload.my_judgment,
                    tags=payload.tags,
                )
        except (inspiration_service.InspirationValidationError, inspiration_service.InspirationSourceNotFound) as exc:
            raise bad_request(str(exc)) from None
    response.status_code = 201 if card.get("created") else 200
    return card


@router.post("/{work_id}/metrics/recompute")
def recompute_work_metrics(work_id: str, request: Request) -> dict:
    """同步重算单个作品指标并返回结果（窗口外作品只更新 E/IR，保留历史 BI/rising）。"""
    normalized = parse_work_id(work_id)
    thresholds = MetricThresholds.from_settings(request.app.state.settings)
    with _connect(request) as conn:
        result = compute_work_metrics(conn, normalized, thresholds=thresholds)
        if result is not None:
            from app.comments.service import maybe_auto_enqueue_comment_sync

            maybe_auto_enqueue_comment_sync(
                conn, [result], settings=request.app.state.settings, now=result.get("metrics_computed_at")
            )
    if result is None:
        raise not_found("work", work_id)
    return {
        **result,
        "metrics_computed_at": (
            result["metrics_computed_at"].isoformat()
            if hasattr(result.get("metrics_computed_at"), "isoformat")
            else result.get("metrics_computed_at")
        ),
    }
