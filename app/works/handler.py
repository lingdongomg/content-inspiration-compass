"""作品任务 Handler 入口（T3-F1）：使用进程配置打开数据库连接后调用服务层。"""

from __future__ import annotations

from app import db
from app.config import get_settings
from app.jobs.handlers import HandlerResult
from app.jobs.queue import JobRow
from app.works.service import (
    run_metrics_recompute,
    run_work_detail,
    run_work_discover,
    run_work_metrics,
    run_work_snapshot,
)


def work_discover_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_work_discover(conn, job)


def work_detail_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_work_detail(conn, job)


def work_snapshot_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_work_snapshot(conn, job)


def work_metrics_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_work_metrics(conn, job)


def metrics_recompute_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_metrics_recompute(conn, job)
