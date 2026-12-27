"""TrackLens API 应用工厂（T0-F3）。

启动顺序：setup_logging → 异常处理器 → 中间件（RequestContext 在内、CORS 在外）→ 路由。
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api import accounts as accounts_api
from app.api import groups as groups_api
from app.api import health as health_api
from app.api import tags as tags_api
from app.config import Settings, get_settings
from app.errors import register_exception_handlers
from app.logging import setup_logging
from app.middleware import RequestContextMiddleware

APP_NAME = "TrackLens API"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)

    app = FastAPI(title=APP_NAME, version=__version__)
    app.state.settings = settings

    register_exception_handlers(app)

    # 中间件：后 add 的在外层。CORS 在最外层，保证 500 响应也带 CORS 头。
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )

    app.include_router(health_api.router)
    app.include_router(accounts_api.router)
    app.include_router(tags_api.router)
    app.include_router(tags_api.account_tags_router)
    app.include_router(groups_api.router)
    return app


app = create_app()
