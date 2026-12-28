"""灵感卡路由（T3-F5 起提供统一创建入口；T7 扩展 CRUD / 状态流）。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from app import db
from app.errors import bad_request, not_found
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


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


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
