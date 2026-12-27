"""group_recompute 任务的 Worker 入口（T2-F4）：使用进程配置打开数据库连接后重算全部智能分组。"""

from __future__ import annotations

import logging

from app import db
from app.config import get_settings
from app.groups.service import recompute_all_smart_groups
from app.jobs.handlers import HandlerResult
from app.jobs.queue import JobRow

logger = logging.getLogger("tracklens.groups")


def group_recompute_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        results = recompute_all_smart_groups(conn)
    logger.info(
        "groups.recompute_job_done",
        extra={"event": "groups_recomputed", "job_id": job.id, "groups": len(results)},
    )
    return HandlerResult(items_count=len(results))
