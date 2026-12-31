"""APScheduler 定时入队（T1-F3）：只负责入队，不执行业务。

八个 tick：
- tick_hot_snapshot      每 30 分钟（minute=*/30）→ 入队当前 30 分钟槽位的 hot_snapshot（priority 3）
- tick_hot_backfill      每小时第 5 分钟 → 入队 hot_backfill（扫描缺失热榜槽位并为每个缺口入队 hot_snapshot，priority 4）
- tick_hot_words         每周一 01:30 → 入队 hot_words_compute，为上一完整周计算全部赛道的热词（priority 8）
- tick_account_sync      每天 02:05 与 14:05（Asia/Shanghai）→ 对 active 且非 dropped 账号入队 account_sync（priority 5）
- tick_account_snapshot  每天 03:10 → 对同一账号范围入队 account_snapshot（priority 5，每日快照兜底）
- tick_work_discover     每 6 小时（00:15/06:15/12:15/18:15）→ 同上账号范围入队 work_discover（priority 6）
- tick_work_snapshot     每 15 分钟 → 扫描近 7 天到期作品入队 work_snapshot（priority 7，单次 ≤500）
- tick_group_recompute   每 6 小时（00:25/06:25/12:25/18:25）→ 入队 group_recompute（priority 8，全量智能分组重算）

只有 HandlerRegistry 中存在对应 job_type 的 handler 时才注册对应 tick（避免入队无人能执行的任务）。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler

from app import db
from app.jobs import queue
from app.jobs.handlers import HandlerRegistry
from app.jobs.queue import ensure_utc
from app.trends.hot_words import current_week_start
from app.trends.service import floor_slot

logger = logging.getLogger("tracklens.scheduler")
SCHEDULER_TZ = "Asia/Shanghai"


def _active_account_ids(conn: Any) -> list[str]:
    # 演示/合成账号（is_demo）不参与任何定时采集调度：无真实平台对象，采集只会持续失败
    rows = conn.execute(
        "SELECT id::text FROM accounts WHERE status = 'active' AND role <> 'dropped' AND build_status = 'ready' "
        "AND NOT is_demo ORDER BY created_at ASC"
    ).fetchall()
    return [row[0] for row in rows]


def enqueue_hot_snapshot_tick(conn: Any, *, now: datetime | None = None) -> str | None:
    """入队当前 30 分钟槽位的热榜快照任务（同槽位活跃期不重复；payload 固定槽位起点）。"""
    current = ensure_utc(now)
    slot = floor_slot(current)
    return queue.enqueue(
        conn,
        job_type=queue.JOB_HOT_SNAPSHOT,
        target_type="hot_board",
        target_id="trending",
        dedupe_key=f"hot_snapshot:trending:{slot.isoformat()}",
        priority=queue.JOB_PRIORITIES[queue.JOB_HOT_SNAPSHOT],
        payload={"snapshot_at": slot.isoformat()},
        now=current,
    )


def enqueue_hot_words_tick(conn: Any, *, now: datetime | None = None) -> str | None:
    """每周一入队上一完整周的赛道热词计算（dedupe_key 含周次，同周活跃期不重复）。"""
    current = ensure_utc(now)
    stat_week = current_week_start(current) - timedelta(days=7)
    return queue.enqueue(
        conn,
        job_type=queue.JOB_HOT_WORDS,
        target_type="all",
        target_id="*",
        dedupe_key=f"hot_words:all:{stat_week.isoformat()}",
        priority=queue.JOB_PRIORITIES[queue.JOB_HOT_WORDS],
        payload={"stat_week": stat_week.isoformat()},
        now=current,
    )


def enqueue_hot_backfill_tick(conn: Any, *, now: datetime | None = None) -> str | None:
    """入队一条热榜缺采补采任务（活跃期间同 dedupe_key 不重复）。"""
    return queue.enqueue(
        conn,
        job_type=queue.JOB_HOT_BACKFILL,
        target_type="all",
        target_id="*",
        dedupe_key="hot_backfill:all",
        priority=queue.JOB_PRIORITIES[queue.JOB_HOT_BACKFILL],
        payload={"board_type": "trending"},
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
            priority=queue.JOB_PRIORITIES[queue.JOB_ACCOUNT_SYNC],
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
            priority=queue.JOB_PRIORITIES[queue.JOB_ACCOUNT_SNAPSHOT],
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
            priority=queue.JOB_PRIORITIES[queue.JOB_WORK_DISCOVER],
            now=now,
        )
        if job_id:
            enqueued.append(job_id)
    return enqueued


def enqueue_work_snapshot_tick(conn: Any, *, now: datetime | None = None) -> list[str]:
    """扫描近 7 天作品：首见 ≤72h 且近 6h 无快照，或首见 3–7 天且近 24h 无快照 → 入队快照任务。

    近 7 天曾因作品被删除/不可见（采集器 `NOT_FOUND`）失败的作品跳过，避免每个快照周期重复失败。
    """
    current = ensure_utc(now)
    rows = conn.execute(
        """
        SELECT w.id::text
        FROM works w
        JOIN accounts a ON a.id = w.account_id
        WHERE a.status = 'active' AND a.role <> 'dropped' AND a.build_status = 'ready' AND NOT a.is_demo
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
          AND NOT EXISTS (
                SELECT 1 FROM collection_jobs j
                WHERE j.job_type = 'work_snapshot' AND j.target_type = 'work'
                  AND j.target_id = w.id::text
                  AND j.status IN ('failed', 'dead')
                  AND j.last_error LIKE 'NOT_FOUND:%%'
                  AND j.created_at >= %s - interval '7 days'
          )
        ORDER BY w.first_seen_at DESC
        LIMIT 500
        """,
        (current, current, current, current, current, current, current),
    ).fetchall()
    enqueued: list[str] = []
    for (work_id,) in rows:
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_WORK_SNAPSHOT,
            target_type="work",
            target_id=work_id,
            dedupe_key=f"work_snapshot:{work_id}",
            priority=queue.JOB_PRIORITIES[queue.JOB_WORK_SNAPSHOT],
            now=now,
        )
        if job_id:
            enqueued.append(job_id)
    return enqueued


def enqueue_comment_sync_tick(
    conn: Any, *, now: datetime | None = None, settings: Any | None = None
) -> list[str]:
    """自动评论采集 tick：按爆款指数/互动量挑选未采评论的高价值作品入队 comment_sync（受每日配额约束）。"""
    from app.comments import service as comment_service

    result = comment_service.enqueue_auto_comment_sync(conn, now=now, settings=settings)
    return list(result["enqueued"])


def enqueue_group_recompute_tick(conn: Any, *, now: datetime | None = None) -> str | None:
    """入队一条全量智能分组重算任务（活跃期间同 dedupe_key 不重复）。"""
    return queue.enqueue(
        conn,
        job_type=queue.JOB_GROUP_RECOMPUTE,
        target_type="all",
        target_id="*",
        dedupe_key="group_recompute:all",
        priority=queue.JOB_PRIORITIES[queue.JOB_GROUP_RECOMPUTE],
        now=now,
    )


def enqueue_metrics_recompute_tick(conn: Any, *, now: datetime | None = None) -> str | None:
    """入队一条全量指标重算任务（夜间兜底 + 手动重算共用；活跃期间同 dedupe_key 不重复）。"""
    return queue.enqueue(
        conn,
        job_type=queue.JOB_METRICS_RECOMPUTE,
        target_type="all",
        target_id="*",
        dedupe_key="metrics_recompute:all",
        priority=queue.JOB_PRIORITIES[queue.JOB_METRICS_RECOMPUTE],
        now=now,
    )


def enqueue_weekly_report_tick(conn: Any, *, now: datetime | None = None) -> str | None:
    """每周一 08:30 入队上一自然周的周报生成任务（dedupe_key 含周起始日，同周不重复）。"""
    current = ensure_utc(now)
    local_today = current.astimezone(ZoneInfo(SCHEDULER_TZ)).date()
    this_monday = local_today - timedelta(days=local_today.weekday())
    stat_week = this_monday - timedelta(days=7)
    return queue.enqueue(
        conn,
        job_type=queue.JOB_WEEKLY_REPORT,
        target_type="all",
        target_id="*",
        dedupe_key=f"weekly_report:{stat_week.isoformat()}",
        priority=queue.JOB_PRIORITIES[queue.JOB_WEEKLY_REPORT],
        payload={"week_start": stat_week.isoformat(), "auto_push": True},
        now=current,
    )


def enqueue_my_review_scan_tick(conn: Any, *, now: datetime | None = None) -> str | None:
    """每日 04:10 入队我的作品复盘占位扫描任务（dedupe_key 含本地日期，同一天不重复）。"""
    current = ensure_utc(now)
    local_date = current.astimezone(ZoneInfo(SCHEDULER_TZ)).date().isoformat()
    return queue.enqueue(
        conn,
        job_type=queue.JOB_MY_REVIEW_SCAN,
        target_type="all",
        target_id="*",
        dedupe_key=f"my_review_scan:{local_date}",
        priority=queue.JOB_PRIORITIES[queue.JOB_MY_REVIEW_SCAN],
        payload={},
        now=current,
    )


def _run_my_review_scan_tick(database_url: str) -> None:
    with db.connect(database_url, connect_timeout=5) as conn:
        job_id = enqueue_my_review_scan_tick(conn)
    if job_id:
        logger.info(
            "scheduler.enqueued",
            extra={"event": "scheduler_enqueued", "tick": "tick_my_review_scan", "enqueued": 1},
        )


def _run_hot_snapshot_tick(database_url: str) -> None:
    with db.connect(database_url, connect_timeout=5) as conn:
        job_id = enqueue_hot_snapshot_tick(conn)
    if job_id:
        logger.info(
            "scheduler.enqueued",
            extra={"event": "scheduler_enqueued", "tick": "tick_hot_snapshot", "enqueued": 1},
        )


def _run_hot_words_tick(database_url: str) -> None:
    with db.connect(database_url, connect_timeout=5) as conn:
        job_id = enqueue_hot_words_tick(conn)
    if job_id:
        logger.info(
            "scheduler.enqueued",
            extra={"event": "scheduler_enqueued", "tick": "tick_hot_words", "enqueued": 1},
        )


def _run_weekly_report_tick(database_url: str) -> None:
    with db.connect(database_url, connect_timeout=5) as conn:
        job_id = enqueue_weekly_report_tick(conn)
    if job_id:
        logger.info(
            "scheduler.enqueued",
            extra={"event": "scheduler_enqueued", "tick": "tick_weekly_report", "enqueued": 1},
        )


def _run_hot_backfill_tick(database_url: str) -> None:
    with db.connect(database_url, connect_timeout=5) as conn:
        job_id = enqueue_hot_backfill_tick(conn)
    if job_id:
        logger.info(
            "scheduler.enqueued",
            extra={"event": "scheduler_enqueued", "tick": "tick_hot_backfill", "enqueued": 1},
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


def _run_metrics_recompute_tick(database_url: str) -> None:
    with db.connect(database_url, connect_timeout=5) as conn:
        job_id = enqueue_metrics_recompute_tick(conn)
    if job_id:
        logger.info(
            "scheduler.enqueued",
            extra={"event": "scheduler_enqueued", "tick": "tick_metrics_recompute", "enqueued": 1},
        )


def _run_comment_sync_tick(database_url: str) -> None:
    with db.connect(database_url, connect_timeout=5) as conn:
        enqueued = enqueue_comment_sync_tick(conn)
    if enqueued:
        logger.info(
            "scheduler.enqueued",
            extra={"event": "scheduler_enqueued", "tick": "tick_comment_sync", "enqueued": len(enqueued)},
        )


_TICK_SPECS = (
    ("hot_snapshot", "tick_hot_snapshot", _run_hot_snapshot_tick, {"minute": "*/30"}),
    ("hot_backfill", "tick_hot_backfill", _run_hot_backfill_tick, {"minute": "5"}),
    ("account_sync", "tick_account_sync", _run_account_sync_tick, {"hour": "2,14", "minute": "5"}),
    ("account_snapshot", "tick_account_snapshot", _run_account_snapshot_tick, {"hour": "3", "minute": "10"}),
    ("work_discover", "tick_work_discover", _run_work_discover_tick, {"hour": "*/6", "minute": "15"}),
    ("work_snapshot", "tick_work_snapshot", _run_work_snapshot_tick, {"minute": "*/15"}),
    ("group_recompute", "tick_group_recompute", _run_group_recompute_tick, {"hour": "*/6", "minute": "25"}),
    ("metrics_recompute", "tick_metrics_recompute", _run_metrics_recompute_tick, {"hour": "3", "minute": "40"}),
    ("hot_words_compute", "tick_hot_words", _run_hot_words_tick, {"day_of_week": "mon", "hour": "1", "minute": "30"}),
    ("weekly_report", "tick_weekly_report", _run_weekly_report_tick, {"day_of_week": "mon", "hour": "8", "minute": "30"}),
    ("my_review_scan", "tick_my_review_scan", _run_my_review_scan_tick, {"hour": "4", "minute": "10"}),
    ("comment_sync", "tick_comment_sync", _run_comment_sync_tick, {"hour": "*/6", "minute": "45"}),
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
