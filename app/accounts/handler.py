"""account_sync 任务的 Worker 入口（T2-F1）：使用进程配置打开数据库连接后调用服务层。"""

from __future__ import annotations

from app import db
from app.accounts.service import run_account_resolve, run_account_sync
from app.accounts.snapshots import run_account_snapshot
from app.config import get_settings
from app.jobs.handlers import HandlerResult
from app.jobs.queue import JobRow


def account_sync_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_account_sync(conn, job)


def account_resolve_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_account_resolve(conn, job)


def account_snapshot_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_account_snapshot(conn, job)
