"""关键词与订阅词路由（T4-F4）：订阅词 CRUD、赛道关键词编辑、最近命中提示。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from app import db
from app.errors import bad_request, conflict, not_found
from app.trends import keywords as keyword_service

router = APIRouter(prefix="/api/keywords", tags=["keywords"])


class SubscriptionCreateRequest(BaseModel):
    word: str = Field(min_length=1, max_length=60, description="订阅词（1–30 个字符，自动做全半角/大小写/简繁归一）")


class SubscriptionUpdateRequest(BaseModel):
    word: str = Field(min_length=1, max_length=60)


class TrackKeywordsRequest(BaseModel):
    keywords: list[str] = Field(max_length=100, description="赛道关键词数组（清洗去重后最多 50 个）")


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


@router.get("")
def keywords_overview(request: Request) -> dict:
    """关键词配置总览：{subscriptions: [{id, word, created_at}], tracks: [{id, name, keywords[]}]}。"""
    with _connect(request) as conn:
        return keyword_service.get_keywords_overview(conn)


@router.get("/subscriptions")
def list_subscriptions(request: Request) -> dict:
    with _connect(request) as conn:
        items = keyword_service.list_subscriptions(conn)
    return {"items": items, "total": len(items)}


@router.post("/subscriptions", status_code=201)
def create_subscription(payload: SubscriptionCreateRequest, request: Request) -> dict:
    """新增订阅词；归一化后重复返回 409。新订阅词对下一批热榜快照与热词查询生效。"""
    with _connect(request) as conn:
        try:
            return keyword_service.create_subscription(conn, payload.word)
        except keyword_service.KeywordValidationError as exc:
            raise bad_request(str(exc)) from None
        except keyword_service.KeywordConflictError as exc:
            raise conflict(str(exc)) from None


@router.patch("/subscriptions/{subscription_id}")
def update_subscription(subscription_id: str, payload: SubscriptionUpdateRequest, request: Request) -> dict:
    with _connect(request) as conn:
        try:
            return keyword_service.update_subscription(conn, subscription_id, payload.word)
        except keyword_service.KeywordNotFoundError:
            raise not_found("subscription", subscription_id) from None
        except keyword_service.KeywordValidationError as exc:
            raise bad_request(str(exc)) from None
        except keyword_service.KeywordConflictError as exc:
            raise conflict(str(exc)) from None


@router.delete("/subscriptions/{subscription_id}")
def delete_subscription(subscription_id: str, request: Request) -> dict:
    with _connect(request) as conn:
        try:
            return keyword_service.delete_subscription(conn, subscription_id)
        except keyword_service.KeywordNotFoundError:
            raise not_found("subscription", subscription_id) from None


@router.put("/tracks/{track_id}")
def update_track_keywords(track_id: str, payload: TrackKeywordsRequest, request: Request) -> dict:
    """整体替换某赛道的赛道关键词（清洗去重，最多 50 个）。热词高亮即时生效，热榜下一批快照生效。"""
    with _connect(request) as conn:
        try:
            return keyword_service.set_track_keywords(conn, track_id, payload.keywords)
        except keyword_service.TrackNotFoundError:
            raise not_found("track", track_id) from None
        except keyword_service.KeywordValidationError as exc:
            raise bad_request(str(exc)) from None


@router.get("/hits")
def recent_keyword_hits(
    request: Request,
    hours: int = Query(default=24, ge=1, le=168, description="回看小时数（1–168）"),
    limit: int = Query(default=20, ge=1, le=100, description="最多返回条数（1–100）"),
) -> dict:
    """最近 N 小时内命中订阅词/赛道关键词的热榜条目（时间倒序）：站内提示点与 P1 推送 hook 的统一数据源。"""
    with _connect(request) as conn:
        return keyword_service.get_recent_hits(conn, hours=hours, limit=limit)
