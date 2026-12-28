"""趋势雷达任务 Handler 入口（T4-F1）：打开数据库连接后调用服务层。"""

from __future__ import annotations

from app import db
from app.config import get_settings
from app.jobs.handlers import HandlerResult
from app.jobs.queue import JobRow
from app.trends.hot_words import run_hot_words_week
from app.trends.service import run_hot_backfill, run_hot_snapshot


def hot_snapshot_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_hot_snapshot(conn, job)


def hot_backfill_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_hot_backfill(conn, job)


def hot_words_compute_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_hot_words_week(conn, job)
