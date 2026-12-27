"""APScheduler 定时入队（T1-F3）：只负责入队，不执行业务。

六个 tick：
- tick_hot_snapshot      每 30 分钟（minute=*/30）→ hot_snapshot（priority 3）
- tick_account_sync      每天 02:05 与 14:05（Asia/Shanghai）→ 对 active 且非 dropped 账号入队 account_sync（priority 5）
- tick_account_snapshot  每天 03:10 → 对同一账号范围入队 account_snapshot（priority 5，每日快照兜底）
- tick_work_discover     每 6 小时（00:15/06:15/12:15/18:15）→ 同上账号范围入队 work_discover（priority 6）
- tick_work_snapshot     每 15 分钟 → 扫描近 7 天到期作品入队 work_snapshot（priority 7，单次 ≤500）
- tick_group_recompute   每 6 小时（00:25/06:25/12:25/18:25）→ 入队 group_recompute（priority 8，全量智能分组重算）

只有 HandlerRegistry 中存在对应 job_type 的 handler 时才注册对应 tick（避免入队无人能执行的任务）。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler

from app import db
from app.jobs import queue
from app.jobs.handlers import HandlerRegistry
from app.jobs.queue import ensure_utc

logger = logging.getLogger("tracklens.scheduler")
SCHEDULER_TZ = "Asia/Shanghai"


def _active_account_ids(conn: Any) -> list[str]:
    rows = conn.execute(
        "SELECT id::text FROM accounts WHERE status = 'active' AND role <> 'dropped' AND build_status = 'ready' ORDER BY created_at ASC"
    ).fetchall()
    return [row[0] for row in rows]


def enqueue_hot_snapshot_tick(conn: Any, *, now: datetime | None = None) -> str | None:
    """入队一条热榜快照任务（活跃期间同 dedupe_key 不重复）。"""
    return queue.enqueue(
        conn,
        job_type=queue.JOB_HOT_SNAPSHOT,
        target_type="hot_board",
        target_id="trending",
        dedupe_key="hot_snapshot:trending",
        priority=3,
        now=now,
    )


def enqueue_account_sync_tick(conn: Any, *, now: datetime | None = None) -> list[str]:
    enqueued: list[str] = []
    for account_id in _active_account_ids(conn):
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_ACCOUNT_SYNC,
            target_type="account",
            target_id=account_id,
            dedupe_key=f"account_sync:{account_id}",
            priority=5,
            now=now,
        )
        if job_id:
            enqueued.append(job_id)
    return enqueued


def enqueue_account_snapshot_tick(conn: Any, *, now: datetime | None = None) -> list[str]:
    """为 active 且非 dropped 且已建档账号入队每日粉丝快照任务。"""
    enqueued: list[str] = []
    for account_id in _active_account_ids(conn):
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_ACCOUNT_SNAPSHOT,
            target_type="account",
            target_id=account_id,
            dedupe_key=f"account_snapshot:{account_id}",
            priority=5,
            now=now,
        )
        if job_id:
            enqueued.append(job_id)
    return enqueued


def enqueue_work_discover_tick(conn: Any, *, now: datetime | None = None) -> list[str]:
    enqueued: list[str] = []
    for account_id in _active_account_ids(conn):
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_WORK_DISCOVER,
            target_type="account",
            target_id=account_id,
            dedupe_key=f"work_discover:{account_id}",
            priority=6,
            now=now,
        )
        if job_id:
            enqueued.append(job_id)
    return enqueued


def enqueue_work_snapshot_tick(conn: Any, *, now: datetime | None = None) -> list[str]:
    """扫描近 7 天作品：首见 ≤72h 且近 6h 无快照，或首见 3–7 天且近 24h 无快照 → 入队快照任务。"""
    current = ensure_utc(now)
    rows = conn.execute(
        """
        SELECT w.id::text
        FROM works w
        JOIN accounts a ON a.id = w.account_id
        WHERE a.status = 'active' AND a.role <> 'dropped' AND a.build_status = 'ready'
          AND w.first_seen_at <= %s
          AND w.first_seen_at >= %s - interval '7 days'
          AND (
                (w.first_seen_at >= %s - interval '72 hours'
                 AND NOT EXISTS (SELECT 1 FROM work_snapshots s
                                 WHERE s.work_id = w.id AND s.captured_at > %s - interval '6 hours'))
             OR (w.first_seen_at < %s - interval '72 hours'
                 AND NOT EXISTS (SELECT 1 FROM work_snapshots s
                                 WHERE s.work_id = w.id AND s.captured_at > %s - interval '24 hours'))
          )
        ORDER BY w.first_seen_at DESC
        LIMIT 500
        """,
        (current, current, current, current, current, current),
    ).fetchall()
    enqueued: list[str] = []
    for (work_id,) in rows:
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_WORK_SNAPSHOT,
            target_type="work",
            target_id=work_id,
            dedupe_key=f"work_snapshot:{work_id}",
            priority=7,
            now=now,
        )
        if job_id:
            enqueued.append(job_id)
    return enqueued


def enqueue_group_recompute_tick(conn: Any, *, now: datetime | None = None) -> str | None:
    """入队一条全量智能分组重算任务（活跃期间同 dedupe_key 不重复）。"""
    return queue.enqueue(
        conn,
        job_type=queue.JOB_GROUP_RECOMPUTE,
        target_type="all",
        target_id="*",
        dedupe_key="group_recompute:all",
        priority=8,
        now=now,
    )


def _run_hot_snapshot_tick(database_url: str) -> None:
    with db.connect(database_url, connect_timeout=5) as conn:
        job_id = enqueue_hot_snapshot_tick(conn)
    if job_id:
        logger.info(
            "scheduler.enqueued",
            extra={"event": "scheduler_enqueued", "tick": "tick_hot_snapshot", "enqueued": 1},
        )


def _run_account_sync_tick(database_url: str) -> None:
    with db.connect(database_url, connect_timeout=5) as conn:
        count = len(enqueue_account_sync_tick(conn))
    logger.info(
        "scheduler.tick_done",
        extra={"event": "scheduler_tick_done", "tick": "tick_account_sync", "enqueued": count},
    )


def _run_account_snapshot_tick(database_url: str) -> None:
    with db.connect(database_url, connect_timeout=5) as conn:
        count = len(enqueue_account_snapshot_tick(conn))
    logger.info(
        "scheduler.tick_done",
        extra={"event": "scheduler_tick_done", "tick": "tick_account_snapshot", "enqueued": count},
    )


def _run_work_discover_tick(database_url: str) -> None:
    with db.connect(database_url, connect_timeout=5) as conn:
        count = len(enqueue_work_discover_tick(conn))
    logger.info(
        "scheduler.tick_done",
        extra={"event": "scheduler_tick_done", "tick": "tick_work_discover", "enqueued": count},
    )


def _run_work_snapshot_tick(database_url: str) -> None:
    with db.connect(database_url, connect_timeout=5) as conn:
        count = len(enqueue_work_snapshot_tick(conn))
    logger.info(
        "scheduler.tick_done",
        extra={"event": "scheduler_tick_done", "tick": "tick_work_snapshot", "enqueued": count},
    )


def _run_group_recompute_tick(database_url: str) -> None:
    with db.connect(database_url, connect_timeout=5) as conn:
        job_id = enqueue_group_recompute_tick(conn)
    if job_id:
        logger.info(
            "scheduler.enqueued",
            extra={"event": "scheduler_enqueued", "tick": "tick_group_recompute", "enqueued": 1},
        )


_TICK_SPECS = (
    ("hot_snapshot", "tick_hot_snapshot", _run_hot_snapshot_tick, {"minute": "*/30"}),
    ("account_sync", "tick_account_sync", _run_account_sync_tick, {"hour": "2,14", "minute": "5"}),
    ("account_snapshot", "tick_account_snapshot", _run_account_snapshot_tick, {"hour": "3", "minute": "10"}),
    ("work_discover", "tick_work_discover", _run_work_discover_tick, {"hour": "*/6", "minute": "15"}),
    ("work_snapshot", "tick_work_snapshot", _run_work_snapshot_tick, {"minute": "*/15"}),
    ("group_recompute", "tick_group_recompute", _run_group_recompute_tick, {"hour": "*/6", "minute": "25"}),
)


def build_scheduler(
    database_url: str,
    handlers: HandlerRegistry,
    *,
    timezone_name: str = SCHEDULER_TZ,
) -> BackgroundScheduler:
    """构造（未启动的）BackgroundScheduler；仅注册已有 handler 的 tick。"""
    scheduler = BackgroundScheduler(timezone=ZoneInfo(timezone_name))
    for job_type, tick_id, func, cron_kwargs in _TICK_SPECS:
        if job_type not in handlers:
            continue
        scheduler.add_job(
            func,
            "cron",
            args=[database_url],
            id=tick_id,
            name=tick_id,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=120,
            **cron_kwargs,
        )
    return scheduler
