"""collection_jobs / collection_attempts 任务队列数据访问层（T1-F3）。

职责：入队（活跃去重）、原子认领、完成、失败重试/终态、worker 重启恢复、attempt 记账。
所有函数接收 psycopg 连接（`app.db.connect()` 返回 autocommit 连接），多语句操作显式包事务。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

JOB_ACCOUNT_SYNC = "account_sync"
JOB_ACCOUNT_RESOLVE = "account_resolve"
JOB_WORK_DISCOVER = "work_discover"
JOB_WORK_DETAIL = "work_detail"
JOB_WORK_SNAPSHOT = "work_snapshot"
JOB_COMMENT_SYNC = "comment_sync"
JOB_COMMENT_REPLIES_SYNC = "comment_replies_sync"
JOB_COMMENT_CLUSTER = "comment_cluster"
JOB_HOT_SNAPSHOT = "hot_snapshot"
JOB_MY_ACCOUNT_SYNC = "my_account_sync"
JOB_GROUP_RECOMPUTE = "group_recompute"
JOB_ACCOUNT_SNAPSHOT = "account_snapshot"
JOB_WORK_METRICS = "work_metrics"
JOB_METRICS_RECOMPUTE = "metrics_recompute"
JOB_HOT_BACKFILL = "hot_backfill"
JOB_HOT_WORDS = "hot_words_compute"
JOB_WORK_TRANSCRIPT = "work_transcript"
JOB_WORK_ANALYSIS = "work_analysis"
JOB_WEEKLY_REPORT = "weekly_report"
JOB_MY_REVIEW_SCAN = "my_review_scan"

#: job_type -> 允许的 target_type（与 001_baseline.sql + 005–008 迁移的 CHECK 约束一致）
JOB_TARGET_TYPES: dict[str, str] = {
    JOB_ACCOUNT_SYNC: "account",
    JOB_ACCOUNT_RESOLVE: "all",
    JOB_WORK_DISCOVER: "account",
    JOB_WORK_DETAIL: "work",
    JOB_WORK_SNAPSHOT: "work",
    JOB_COMMENT_SYNC: "work",
    JOB_COMMENT_REPLIES_SYNC: "work",
    JOB_COMMENT_CLUSTER: "work",
    JOB_HOT_SNAPSHOT: "hot_board",
    JOB_MY_ACCOUNT_SYNC: "account",
    JOB_GROUP_RECOMPUTE: "all",
    JOB_ACCOUNT_SNAPSHOT: "account",
    JOB_WORK_METRICS: "work",
    JOB_METRICS_RECOMPUTE: "all",
    JOB_HOT_BACKFILL: "all",
    JOB_HOT_WORDS: "all",
    JOB_WORK_TRANSCRIPT: "work",
    JOB_WORK_ANALYSIS: "work",
    JOB_WEEKLY_REPORT: "all",
    JOB_MY_REVIEW_SCAN: "all",
}
JOB_TYPES = frozenset(JOB_TARGET_TYPES)

#: 各任务类型的默认优先级（越小越优先）——单一来源；调度器与业务服务必须引用这里，不得各自硬编码。
JOB_PRIORITIES: dict[str, int] = {
    JOB_HOT_SNAPSHOT: 3,
    JOB_HOT_BACKFILL: 4,
    JOB_ACCOUNT_SYNC: 5,
    JOB_ACCOUNT_RESOLVE: 5,
    JOB_ACCOUNT_SNAPSHOT: 5,
    JOB_WORK_DISCOVER: 5,     # 发现先于详情：新作品尽快进入后续链路
    JOB_WORK_DETAIL: 6,
    JOB_COMMENT_SYNC: 6,
    JOB_COMMENT_REPLIES_SYNC: 6,
    JOB_COMMENT_CLUSTER: 7,
    JOB_MY_ACCOUNT_SYNC: 5,
    JOB_WORK_SNAPSHOT: 7,
    JOB_WORK_METRICS: 7,
    JOB_GROUP_RECOMPUTE: 8,
    JOB_METRICS_RECOMPUTE: 8,
    JOB_HOT_WORDS: 8,
    JOB_WORK_TRANSCRIPT: 8,
    JOB_WORK_ANALYSIS: 8,
    JOB_WEEKLY_REPORT: 8,
    JOB_MY_REVIEW_SCAN: 8,
}

BACKOFF_BASE_SEC = 10.0
BACKOFF_CAP_SEC = 600.0

_JOB_COLUMNS = (
    "id, job_type, target_type, target_id, dedupe_key, priority, status, attempts, "
    "max_attempts, scheduled_for, started_at, finished_at, last_error, payload, adapter"
)


class JobStateError(RuntimeError):
    """任务处于非预期状态（例如完成一个已不在 running 的任务）。"""


@dataclass(frozen=True)
class JobRow:
    id: str
    job_type: str
    target_type: str
    target_id: str
    dedupe_key: str | None
    priority: int
    status: str
    attempts: int
    max_attempts: int
    scheduled_for: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    last_error: str | None
    payload: dict[str, Any]
    adapter: str | None


def ensure_utc(value: datetime | None = None) -> datetime:
    """None → 当前 UTC 时间；naive datetime 视为 UTC。"""
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def compute_backoff_sec(attempts: int, *, retry_after: int | float | None = None) -> float:
    """退避秒数：min(600, 10 × 2^(attempts-1))；若上游给出 retry_after 则取两者较大值。"""
    attempts = max(1, int(attempts))
    delay = min(BACKOFF_CAP_SEC, BACKOFF_BASE_SEC * (2 ** (attempts - 1)))
    if retry_after is not None:
        delay = max(delay, float(retry_after))
    return delay


def validate_enqueue_args(
    *,
    job_type: str,
    target_type: str,
    target_id: str,
    priority: int,
    max_attempts: int,
) -> None:
    if job_type not in JOB_TARGET_TYPES:
        raise ValueError(f"unknown job_type: {job_type!r}")
    expected_target = JOB_TARGET_TYPES[job_type]
    if target_type != expected_target:
        raise ValueError(
            f"job_type '{job_type}' requires target_type '{expected_target}', got {target_type!r}"
        )
    if not isinstance(target_id, str) or not target_id.strip():
        raise ValueError("target_id must be a non-empty string")
    if not isinstance(priority, int) or isinstance(priority, bool) or not (0 <= priority <= 100):
        raise ValueError("priority must be an integer in 0..100 (lower value = higher priority)")
    if not isinstance(max_attempts, int) or isinstance(max_attempts, bool) or not (1 <= max_attempts <= 20):
        raise ValueError("max_attempts must be an integer in 1..20")


def _job_from_row(row: tuple[Any, ...]) -> JobRow:
    return JobRow(
        id=str(row[0]),
        job_type=row[1],
        target_type=row[2],
        target_id=row[3],
        dedupe_key=row[4],
        priority=int(row[5]),
        status=row[6],
        attempts=int(row[7]),
        max_attempts=int(row[8]),
        scheduled_for=row[9],
        started_at=row[10],
        finished_at=row[11],
        last_error=row[12],
        payload=dict(row[13]) if isinstance(row[13], Mapping) else {},
        adapter=row[14],
    )


def enqueue(
    conn: Any,
    *,
    job_type: str,
    target_type: str,
    target_id: str,
    dedupe_key: str | None = None,
    priority: int = 5,
    max_attempts: int = 3,
    scheduled_for: datetime | None = None,
    payload: Mapping[str, Any] | None = None,
    now: datetime | None = None,
) -> str | None:
    """入队一个任务；若同 dedupe_key 的活跃任务（queued/running）已存在则返回 None。

    依赖部分唯一索引 uq_collection_jobs_active_dedupe：ON CONFLICT DO NOTHING 吞掉冲突。
    """
    validate_enqueue_args(
        job_type=job_type,
        target_type=target_type,
        target_id=target_id,
        priority=priority,
        max_attempts=max_attempts,
    )
    if dedupe_key is not None and (not isinstance(dedupe_key, str) or not dedupe_key.strip() or len(dedupe_key) > 300):
        raise ValueError("dedupe_key must be None or a non-empty string (<= 300 chars)")

    created_at = ensure_utc(now)
    row = conn.execute(
        """
        INSERT INTO collection_jobs
            (job_type, target_type, target_id, dedupe_key, priority, max_attempts,
             scheduled_for, payload, status, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, 'queued', %s)
        ON CONFLICT DO NOTHING
        RETURNING id
        """,
        (
            job_type,
            target_type,
            target_id,
            dedupe_key,
            priority,
            max_attempts,
            scheduled_for,
            json.dumps(dict(payload or {})),
            created_at,
        ),
    ).fetchone()
    return str(row[0]) if row else None


def get_job(conn: Any, job_id: str) -> JobRow | None:
    row = conn.execute(
        f"SELECT {_JOB_COLUMNS} FROM collection_jobs WHERE id = %s",
        (job_id,),
    ).fetchone()
    return _job_from_row(row) if row else None


def claim_next(conn: Any, *, now: datetime | None = None) -> JobRow | None:
    """原子认领一条到期任务：queued → running，attempts + 1。"""
    now = ensure_utc(now)
    row = conn.execute(
        f"""
        UPDATE collection_jobs AS j
        SET status = 'running', attempts = j.attempts + 1,
            started_at = %s, finished_at = NULL, last_error = NULL
        WHERE j.id = (
            SELECT id FROM collection_jobs
            WHERE status = 'queued' AND (scheduled_for IS NULL OR scheduled_for <= %s)
            ORDER BY priority ASC, COALESCE(scheduled_for, created_at) ASC, created_at ASC
            FOR UPDATE SKIP LOCKED
            LIMIT 1
        )
        RETURNING {_JOB_COLUMNS}
        """,
        (now, now),
    ).fetchone()
    return _job_from_row(row) if row else None


def complete(
    conn: Any,
    job: JobRow,
    *,
    now: datetime | None = None,
    items_count: int = 0,
    adapter: str | None = None,
    http_status: int | None = None,
    duration_ms: int | None = None,
    request_info: Mapping[str, Any] | None = None,
) -> None:
    """标记任务成功，并写入一条 ok=true 的尝试记录（单事务）。"""
    now = ensure_utc(now)
    with conn.transaction():
        row = conn.execute(
            """
            UPDATE collection_jobs
            SET status = 'succeeded', finished_at = %s, last_error = NULL,
                adapter = COALESCE(%s, adapter)
            WHERE id = %s AND status = 'running'
            RETURNING attempts
            """,
            (now, adapter, job.id),
        ).fetchone()
        if row is None:
            raise JobStateError(f"job {job.id} is not running; cannot complete")
        conn.execute(
            """
            INSERT INTO collection_attempts
                (job_id, attempt_no, adapter, ok, http_status, error, duration_ms,
                 items_count, request_info, created_at)
            VALUES (%s, %s, %s, true, %s, NULL, %s, %s, %s::jsonb, %s)
            """,
            (
                job.id,
                job.attempts,
                adapter,
                http_status,
                duration_ms,
                items_count,
                json.dumps(dict(request_info or {})),
                now,
            ),
        )


def fail(
    conn: Any,
    job: JobRow,
    *,
    error: str,
    retryable: bool,
    now: datetime | None = None,
    retry_after: int | float | None = None,
    adapter: str | None = None,
    http_status: int | None = None,
    duration_ms: int | None = None,
    request_info: Mapping[str, Any] | None = None,
) -> str:
    """记录一次失败尝试并更新任务状态；返回新状态 queued / dead / failed（单事务）。"""
    now = ensure_utc(now)
    error_text = (error or "unknown error")[:2000]

    with conn.transaction():
        conn.execute(
            """
            INSERT INTO collection_attempts
                (job_id, attempt_no, adapter, ok, http_status, error, duration_ms,
                 items_count, request_info, created_at)
            VALUES (%s, %s, %s, false, %s, %s, %s, NULL, %s::jsonb, %s)
            """,
            (
                job.id,
                job.attempts,
                adapter,
                http_status,
                error_text,
                duration_ms,
                json.dumps(dict(request_info or {})),
                now,
            ),
        )

        if retryable and job.attempts < job.max_attempts:
            delay_sec = compute_backoff_sec(job.attempts, retry_after=retry_after)
            next_at = now + timedelta(seconds=delay_sec)
            updated = conn.execute(
                """
                UPDATE collection_jobs
                SET status = 'queued', scheduled_for = %s, started_at = NULL, finished_at = NULL,
                    last_error = %s, adapter = COALESCE(%s, adapter)
                WHERE id = %s AND status = 'running'
                """,
                (next_at, error_text, adapter, job.id),
            )
            if updated.rowcount != 1:
                raise JobStateError(f"job {job.id} is not running; cannot schedule retry")
            return "queued"

        terminal = "dead" if retryable else "failed"
        updated = conn.execute(
            """
            UPDATE collection_jobs
            SET status = %s, finished_at = %s, last_error = %s, adapter = COALESCE(%s, adapter)
            WHERE id = %s AND status = 'running'
            """,
            (terminal, now, error_text, adapter, job.id),
        )
        if updated.rowcount != 1:
            raise JobStateError(f"job {job.id} is not running; cannot mark {terminal}")
        return terminal


def recover_interrupted(conn: Any, *, now: datetime | None = None, error: str = "worker_interrupted") -> int:
    """worker 启动恢复：把所有处于 running 的遗留任务记为中断尝试并重排（或 dead）。

    单 worker 部署假设：新进程启动时，旧进程已不在，遗留 running 一定是被中断的任务。
    """
    now = ensure_utc(now)
    error_text = error[:2000]
    recovered = 0

    with conn.transaction():
        rows = conn.execute(
            f"SELECT {_JOB_COLUMNS} FROM collection_jobs WHERE status = 'running' ORDER BY created_at FOR UPDATE"
        ).fetchall()
        for row in rows:
            job = _job_from_row(row)
            conn.execute(
                """
                INSERT INTO collection_attempts
                    (job_id, attempt_no, adapter, ok, http_status, error, duration_ms,
                     items_count, request_info, created_at)
                VALUES (%s, %s, NULL, false, NULL, %s, NULL, NULL, '{}'::jsonb, %s)
                """,
                (job.id, job.attempts, error_text, now),
            )
            if job.attempts < job.max_attempts:
                conn.execute(
                    """
                    UPDATE collection_jobs
                    SET status = 'queued', scheduled_for = %s, started_at = NULL,
                        finished_at = NULL, last_error = %s
                    WHERE id = %s
                    """,
                    (now, error_text, job.id),
                )
            else:
                conn.execute(
                    """
                    UPDATE collection_jobs
                    SET status = 'dead', finished_at = %s, last_error = %s
                    WHERE id = %s
                    """,
                    (now, error_text, job.id),
                )
            recovered += 1
    return recovered
