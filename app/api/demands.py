"""需求聚合榜路由（P1-F3）：`/api/demands/aggregate|trend|clusters/to-inspiration`。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from app import db
from app.demands import aggregation
from app.errors import bad_request, not_found

router = APIRouter(prefix="/api/demands", tags=["demands"])

InsightType = Literal["topic", "hook", "structure", "golden_line", "demand", "counter_example", "other"]


class DemandToInspirationRequest(BaseModel):
    comment_id: str | None = Field(default=None, max_length=100)
    demand_text: str | None = Field(default=None, max_length=2000)
    track_id: str | None = None
    insight_type: InsightType | None = None


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


@router.get("/aggregate")
def demand_aggregate(
    request: Request,
    track_id: str | None = Query(default=None),
    days: int = Query(default=30, ge=1, le=180),
    limit: int = Query(default=20, ge=1, le=100),
    min_mentions: int = Query(default=1, ge=1, le=100),
) -> dict:
    """跨作品/赛道级需求聚合榜（同类型内相似文本簇化）。"""
    with _connect(request) as conn:
        try:
            return aggregation.aggregate_demands(
                conn, track_id=track_id, days=days, limit=limit, min_mentions=min_mentions
            )
        except aggregation.DemandValidationError as exc:
            raise bad_request(str(exc)) from None


@router.get("/trend")
def demand_trend(
    request: Request,
    track_id: str | None = Query(default=None),
    weeks: int = Query(default=8, ge=1, le=26),
) -> dict:
    """近 N 周需求趋势（ISO 周桶，含按需求类型分布）。"""
    with _connect(request) as conn:
        try:
            return aggregation.demand_trend(conn, track_id=track_id, weeks=weeks)
        except aggregation.DemandValidationError as exc:
            raise bad_request(str(exc)) from None


@router.post("/clusters/to-inspiration")
def demand_cluster_to_inspiration(payload: DemandToInspirationRequest, request: Request) -> dict:
    """把需求簇转为评论来源灵感卡；同评论同灵感类型重复提交幂等返回已有卡片。"""
    with _connect(request) as conn:
        try:
            return aggregation.demands_to_inspiration(
                conn,
                comment_id=payload.comment_id,
                demand_text=payload.demand_text,
                track_id=payload.track_id,
                insight_type=payload.insight_type,
            )
        except aggregation.DemandValidationError as exc:
            raise bad_request(str(exc)) from None
        except LookupError as exc:
            raise not_found("comment", payload.comment_id) from None