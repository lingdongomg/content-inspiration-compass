"""浏览器插件入库路由（P1-F2）：`POST /api/plugin/ingest` + `GET /api/plugin/ping`。"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from app import __version__, db
from app.errors import AppError
from app.inspirations import plugin as plugin_service

router = APIRouter(prefix="/api/plugin", tags=["plugin"])

PageType = Literal["work", "comment", "hot_item", "hot_word", "profile", "other"]
InsightType = Literal["topic", "hook", "structure", "golden_line", "demand", "counter_example", "other"]


class PluginIngestRequest(BaseModel):
    page_type: PageType = "other"
    url: str = Field(min_length=1, max_length=2048)
    title: str | None = Field(default=None, max_length=2000)
    excerpt: str | None = Field(default=None, max_length=2000)
    insight_type: InsightType | None = None
    author: str | None = Field(default=None, max_length=200)
    stats: dict[str, Any] | None = None
    tags: list[Annotated[str, Field(max_length=30)]] | None = Field(default=None, max_length=10)
    extension_version: str | None = Field(default=None, max_length=40)

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        return plugin_service.normalize_url(value)


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


@router.get("/ping")
def ping() -> dict[str, Any]:
    """插件连通性检查。"""
    return {
        "ok": True,
        "service": "tracklens",
        "version": __version__,
        "ingest_endpoint": "/api/plugin/ingest",
    }


@router.post("/ingest")
def ingest(payload: PluginIngestRequest, request: Request):
    """接收插件页面上下文：首次 201 新建，同一规范化 URL + page_type 重复提交 200 去重。"""
    with _connect(request) as conn:
        try:
            result = plugin_service.ingest_page_context(conn, payload.model_dump())
        except plugin_service.PluginValidationError as exc:
            raise AppError("VALIDATION_ERROR", str(exc), status_code=422) from None
    status_code = 201 if result["created"] else 200
    return JSONResponse(status_code=status_code, content=jsonable_encoder(result))