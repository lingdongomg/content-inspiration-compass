"""系统健康检查路由（T0-F3）。

- /api/health/live：存活探针，永远 200（不检查依赖）
- /api/health：就绪探针，检查 PostgreSQL 与 Redis；任一失败返回 503 状态文档
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import __version__
from app.config import Settings
from app.health import check_database, check_redis

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health/live")
def health_live() -> dict[str, str]:
    """存活探针：仅表示 API 进程可响应。"""
    return {"status": "ok", "service": "api", "version": __version__}


@router.get("/health")
def health(request: Request) -> JSONResponse:
    """就绪探针：数据库与 Redis 均可用时 200，否则 503（返回 checks 详情）。"""
    settings: Settings = request.app.state.settings
    checks = {
        "database": check_database(settings),
        "redis": check_redis(settings),
    }
    healthy = all(item.get("status") == "ok" for item in checks.values())
    payload = {
        "status": "ok" if healthy else "degraded",
        "service": "api",
        "version": __version__,
        "checks": checks,
    }
    return JSONResponse(status_code=200 if healthy else 503, content=payload)
