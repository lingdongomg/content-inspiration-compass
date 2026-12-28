"""周报任务 Handler 入口（P1-F4）：执行时生成周报，并按配置自动推送。"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from app import db
from app.config import get_settings
from app.jobs.handlers import HandlerResult
from app.jobs.queue import JobRow
from app.reports.service import (
    REPORT_CHANNELS,
    generate_weekly_report,
    push_weekly_report,
    resolve_webhook,
)


def run_weekly_report_job(
    conn: Any,
    job: JobRow,
    *,
    opener: Callable[[str, dict[str, Any], float], tuple[int, str]] | None = None,
    settings: Mapping[str, Any] | None = None,
) -> HandlerResult:
    payload = job.payload or {}
    report, _created = generate_weekly_report(conn, week_start=payload.get("week_start"))
    auto_push = payload.get("auto_push", True)
    if auto_push:
        requested = payload.get("channels")
        candidates = list(requested) if requested else list(REPORT_CHANNELS)
        configured = [channel for channel in candidates if resolve_webhook(channel, settings)]
        if configured:
            push_weekly_report(
                conn,
                report["week_start"],
                channels=configured,
                opener=opener,
                settings=settings,
            )
    return HandlerResult(items_count=1, adapter="weekly_report")


def weekly_report_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_weekly_report_job(conn, job)