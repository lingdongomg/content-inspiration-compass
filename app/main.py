"""TrackLens API 应用工厂（T0-F3）。

启动顺序：setup_logging → 异常处理器 → 中间件（RequestContext 在内、CORS 在外）→ 路由。
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api import accounts as accounts_api
from app.api import analysis as analysis_api
from app.api import comments as comments_api
from app.api import demands as demands_api
from app.api import groups as groups_api
from app.api import health as health_api
from app.api import hot_words as hot_words_api
from app.api import imports as imports_api
from app.api import inspirations as inspirations_api
from app.api import jobs as jobs_api
from app.api import keywords as keywords_api
from app.api import me as me_api
from app.api import metrics as metrics_api
from app.api import plugin as plugin_api
from app.api import reports as reports_api
from app.api import tags as tags_api
from app.api import topics as topics_api
from app.api import trend_boards as trend_boards_api
from app.api import trends as trends_api
from app.api import works as works_api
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
        allow_origin_regex=r"^(chrome-extension|moz-extension)://[a-z0-9-]+$",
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
    app.include_router(works_api.router)
    app.include_router(metrics_api.router)
    app.include_router(trends_api.router)
    app.include_router(trend_boards_api.router)
    app.include_router(hot_words_api.router)
    app.include_router(inspirations_api.router)
    app.include_router(keywords_api.router)
    app.include_router(analysis_api.router)
    app.include_router(imports_api.router)
    app.include_router(jobs_api.router)
    app.include_router(topics_api.router)
    app.include_router(topics_api.my_works_router)
    app.include_router(comments_api.router)
    app.include_router(comments_api.comments_router)
    app.include_router(me_api.router)
    app.include_router(plugin_api.router)
    app.include_router(demands_api.router)
    app.include_router(reports_api.router)
    return app


app = create_app()
