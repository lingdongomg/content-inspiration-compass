"""T6 评论任务 Handler 入口：打开数据库连接后调用评论采集 / 聚类服务。"""

from __future__ import annotations

from app import db
from app.comments.clustering import run_comment_cluster
from app.comments.service import run_comment_replies_sync, run_comment_sync
from app.config import get_settings
from app.jobs.handlers import HandlerResult
from app.jobs.queue import JobRow


def comment_sync_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_comment_sync(conn, job, settings=settings)


def comment_replies_sync_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_comment_replies_sync(conn, job, settings=settings)


def comment_cluster_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_comment_cluster(conn, job, settings=settings)
