"""我的账号复盘扫描 Handler 入口（P1-F7）：把到期占位标 due、超期标 missed，并回填到期项。"""

from __future__ import annotations

from typing import Any

from app import db
from app.config import get_settings
from app.jobs.handlers import HandlerResult
from app.jobs.queue import JobRow
from app.me import reviews as review_service


def run_my_review_scan_job(conn: Any, job: JobRow) -> HandlerResult:
    payload = job.payload or {}
    result = review_service.scan_review_slots(conn, account_id=payload.get("account_id"))
    return HandlerResult(
        items_count=int(result.get("marked_due", 0)) + int(result.get("marked_missed", 0)),
        adapter="my_review_scan",
    )


def my_review_scan_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_my_review_scan_job(conn, job)