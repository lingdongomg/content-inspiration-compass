"""TrackLens worker 进程入口（T1-F3）：启动恢复 → 调度器 → 轮询执行 collection_jobs。

业务 handler 由各模块在 `app/jobs/handlers.py::register_default_handlers` 中登记；
当前阶段没有业务 handler，worker 保持空闲轮询，仅当日志出现异常时输出告警。
"""

from __future__ import annotations

import logging
import time

from app.config import get_settings
from app.jobs.handlers import HandlerRegistry, register_default_handlers
from app.jobs.scheduler import build_scheduler
from app.jobs.worker import Worker
from app.logging import setup_logging

logger = logging.getLogger("tracklens.worker")

POLL_INTERVAL_SEC = 2.0


def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)

    handlers = HandlerRegistry()
    register_default_handlers(handlers)

    worker = Worker(
        database_url=settings.database_url,
        handlers=handlers,
        poll_interval=POLL_INTERVAL_SEC,
    )
    try:
        recovered = worker.recover()
    except Exception:  # noqa: BLE001 - 启动时数据库短暂不可用不应让进程退出
        logger.exception("worker.recover_failed", extra={"event": "worker_recover_failed"})
        recovered = 0

    scheduler = build_scheduler(settings.database_url, handlers)
    scheduler.start()

    logger.info(
        "worker.started",
        extra={
            "event": "worker.started",
            "recovered": recovered,
            "handlers": sorted(handlers.job_types()),
            "scheduled_ticks": [job.id for job in scheduler.get_jobs()],
            "poll_interval_sec": POLL_INTERVAL_SEC,
        },
    )

    try:
        while True:
            try:
                processed = worker.run_once()
            except Exception:  # noqa: BLE001 - 单次循环失败不退出，下轮重试
                logger.exception("worker.loop_failed", extra={"event": "worker.loop_failed"})
                processed = False
            if not processed:
                time.sleep(POLL_INTERVAL_SEC)
    except (KeyboardInterrupt, SystemExit):
        logger.info("worker.stopping", extra={"event": "worker.stopping"})
    finally:
        scheduler.shutdown(wait=False)


if __name__ == "__main__":
    main()
