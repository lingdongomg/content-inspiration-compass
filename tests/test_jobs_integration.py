"""T1-F3 集成测试（本机 PostgreSQL，独立测试库 tracklens_test；夹具见 conftest.py）。

覆盖：重复入队只 1 条、优先级/到期顺序、连续失败 3 次转 dead、不可重试转 failed、
成功记账、worker 重启恢复（queued/running）、attempts 记录完整、调度 tick 与注册逻辑。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.collectors import CollectorConfigError, CollectorRequestError
from app.jobs import queue
from app.jobs.handlers import HandlerRegistry, HandlerResult
from app.jobs.scheduler import (
    build_scheduler,
    enqueue_account_sync_tick,
    enqueue_hot_snapshot_tick,
    enqueue_work_discover_tick,
    enqueue_work_snapshot_tick,
)
from app.jobs.worker import Worker

T0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)


def _enqueue_hot(conn, **overrides) -> str | None:
    kwargs = {
        "job_type": "hot_snapshot",
        "target_type": "hot_board",
        "target_id": "trending",
        "dedupe_key": "hot_snapshot:trending",
        "priority": 3,
        "max_attempts": 3,
    }
    kwargs.update(overrides)
    return queue.enqueue(conn, **kwargs)


def _attempts(conn, job_id: str):
    return conn.execute(
        """
        SELECT attempt_no, ok, error, adapter, http_status, items_count, request_info, duration_ms
        FROM collection_attempts WHERE job_id = %s ORDER BY attempt_no ASC, id ASC
        """,
        (job_id,),
    ).fetchall()


def _registry(job_type: str, handler) -> HandlerRegistry:
    registry = HandlerRegistry()
    registry.register(job_type, handler)
    return registry


# --------------------------------------------------------------------------- 入队与认领


def test_enqueue_dedupes_active_jobs_and_allows_after_completion(conn):
    first = _enqueue_hot(conn)
    second = _enqueue_hot(conn)
    assert first is not None
    assert second is None

    count = conn.execute("SELECT count(*) FROM collection_jobs").fetchone()[0]
    assert count == 1

    job = queue.claim_next(conn, now=T0)
    assert job is not None and job.id == first and job.status == "running"
    # 运行中仍是活跃态 → 仍不可重复入队
    assert _enqueue_hot(conn) is None
    queue.complete(conn, job, now=T0)
    # 终态后 dedupe 释放 → 可再次入队
    third = _enqueue_hot(conn)
    assert third is not None and third != first


def test_enqueue_without_dedupe_key_never_dedupes(conn):
    assert _enqueue_hot(conn, dedupe_key=None) is not None
    assert _enqueue_hot(conn, dedupe_key=None) is not None
    assert conn.execute("SELECT count(*) FROM collection_jobs").fetchone()[0] == 2


def test_claim_respects_priority_and_scheduled_for(conn):
    low_priority = _enqueue_hot(conn, target_id="b1", dedupe_key="k1", priority=5)
    high_priority = _enqueue_hot(conn, target_id="a1", dedupe_key="k2", priority=3)
    future = _enqueue_hot(conn, target_id="future", dedupe_key="k3", priority=1, scheduled_for=T0 + timedelta(seconds=60))

    first = queue.claim_next(conn, now=T0)
    second = queue.claim_next(conn, now=T0)
    third = queue.claim_next(conn, now=T0)
    assert first is not None and first.id == high_priority
    assert second is not None and second.id == low_priority
    assert third is None  # future 任务未到 scheduled_for，不可认领

    due = queue.claim_next(conn, now=T0 + timedelta(seconds=60))
    assert due is not None and due.id == future
    assert queue.claim_next(conn, now=T0 + timedelta(seconds=61)) is None


def test_claim_increments_attempts_and_sets_started_at(conn):
    job_id = _enqueue_hot(conn)
    job = queue.claim_next(conn, now=T0)
    assert job is not None and job.id == job_id
    assert job.attempts == 1
    assert job.started_at == T0
    assert job.finished_at is None and job.last_error is None


# --------------------------------------------------------------------------- 失败、退避与终态


def test_retryable_failures_backoff_then_dead_after_three_attempts(conn, test_dsn):
    job_id = _enqueue_hot(conn)
    calls = {"count": 0}

    def failing(job):
        calls["count"] += 1
        raise RuntimeError("boom")

    worker = Worker(database_url=test_dsn, handlers=_registry("hot_snapshot", failing))

    # 第 1 次：失败 → queued，scheduled_for = T0 + 10s
    assert worker.run_once(now=T0) is True
    job = queue.get_job(conn, job_id)
    assert job is not None
    assert job.status == "queued" and job.attempts == 1
    assert job.scheduled_for == T0 + timedelta(seconds=10)
    assert job.started_at is None and job.finished_at is None
    assert job.last_error == "RuntimeError: boom"

    # 未到退避时间不可认领
    assert worker.run_once(now=T0 + timedelta(seconds=9)) is False

    # 第 2 次（T0+10）：失败 → queued，scheduled_for = T0+10 + 20s = T0+30
    t1 = T0 + timedelta(seconds=10)
    assert worker.run_once(now=t1) is True
    job = queue.get_job(conn, job_id)
    assert job.status == "queued" and job.attempts == 2
    assert job.scheduled_for == t1 + timedelta(seconds=20)

    # 第 3 次（T0+30）：达到 max_attempts → dead
    t2 = T0 + timedelta(seconds=30)
    assert worker.run_once(now=t2) is True
    job = queue.get_job(conn, job_id)
    assert job.status == "dead" and job.attempts == 3
    assert job.finished_at == t2
    assert job.last_error == "RuntimeError: boom"

    # dead 不再被认领；同 dedupe_key 已释放
    assert worker.run_once(now=t2 + timedelta(days=1)) is False
    assert _enqueue_hot(conn) is not None

    rows = _attempts(conn, job_id)
    assert [row[0] for row in rows] == [1, 2, 3]
    assert [row[1] for row in rows] == [False, False, False]
    assert [row[2] for row in rows] == ["RuntimeError: boom"] * 3
    assert calls["count"] == 3


def test_risk_control_retry_after_overrides_backoff(conn, test_dsn):
    job_id = _enqueue_hot(conn)

    def failing(job):
        raise CollectorRequestError(
            "flagged as automated traffic",
            status=502,
            upstream_code="UPSTREAM_RISK_CONTROL",
            retryable=True,
            retry_after=60,
        )

    worker = Worker(database_url=test_dsn, handlers=_registry("hot_snapshot", failing))

    assert worker.run_once(now=T0) is True
    job = queue.get_job(conn, job_id)
    assert job.status == "queued" and job.attempts == 1
    assert job.scheduled_for == T0 + timedelta(seconds=60)  # max(10, retry_after=60)
    assert job.last_error.startswith("UPSTREAM_RISK_CONTROL: flagged")

    assert worker.run_once(now=T0 + timedelta(seconds=59)) is False
    t1 = T0 + timedelta(seconds=60)
    assert worker.run_once(now=t1) is True
    job = queue.get_job(conn, job_id)
    assert job.attempts == 2 and job.scheduled_for == t1 + timedelta(seconds=60)

    t2 = t1 + timedelta(seconds=60)
    assert worker.run_once(now=t2) is True
    job = queue.get_job(conn, job_id)
    assert job.status == "dead" and job.attempts == 3
    rows = _attempts(conn, job_id)
    assert [(r[0], r[1], r[4]) for r in rows] == [(1, False, 502), (2, False, 502), (3, False, 502)]


def test_non_retryable_failure_goes_directly_to_failed(conn, test_dsn):
    job_id = _enqueue_hot(conn)

    def failing(job):
        raise CollectorConfigError("COLLECTOR_API_KEY is missing")

    worker = Worker(database_url=test_dsn, handlers=_registry("hot_snapshot", failing))
    assert worker.run_once(now=T0) is True

    job = queue.get_job(conn, job_id)
    assert job.status == "failed" and job.attempts == 1
    assert job.finished_at == T0
    assert job.last_error.startswith("COLLECTOR_CONFIG_ERROR:")
    # failed 终态不可再认领，即使时间很久以后
    assert worker.run_once(now=T0 + timedelta(days=1)) is False
    rows = _attempts(conn, job_id)
    assert len(rows) == 1 and rows[0][1] is False and rows[0][2].startswith("COLLECTOR_CONFIG_ERROR:")


def test_missing_handler_is_terminal_failed(conn, test_dsn):
    job_id = _enqueue_hot(conn)
    worker = Worker(database_url=test_dsn, handlers=HandlerRegistry())
    assert worker.run_once(now=T0) is True
    job = queue.get_job(conn, job_id)
    assert job.status == "failed" and job.attempts == 1
    assert job.last_error == "no handler registered for job_type 'hot_snapshot'"
    rows = _attempts(conn, job_id)
    assert len(rows) == 1 and rows[0][1] is False


def test_success_records_job_and_attempt_metadata(conn, test_dsn):
    job_id = _enqueue_hot(conn)

    def ok(job):
        return HandlerResult(
            items_count=51,
            adapter="douyin_api",
            http_status=200,
            request_info={"path": "/api/v1/douyin/trending"},
        )

    worker = Worker(database_url=test_dsn, handlers=_registry("hot_snapshot", ok))
    assert worker.run_once(now=T0) is True

    job = queue.get_job(conn, job_id)
    assert job.status == "succeeded" and job.attempts == 1
    assert job.adapter == "douyin_api"
    assert job.started_at == T0 and job.finished_at == T0
    assert job.last_error is None

    rows = _attempts(conn, job_id)
    assert len(rows) == 1
    attempt_no, ok_flag, error, adapter, http_status, items_count, request_info, duration_ms = rows[0]
    assert attempt_no == 1 and ok_flag is True and error is None
    assert adapter == "douyin_api" and http_status == 200 and items_count == 51
    assert request_info == {"path": "/api/v1/douyin/trending"}
    assert isinstance(duration_ms, int) and duration_ms >= 0


# --------------------------------------------------------------------------- 重启恢复


def test_worker_restart_recovers_interrupted_running_job(conn, test_dsn):
    job_id = _enqueue_hot(conn)
    # 模拟：上次进程认领后崩溃（running，无 attempt 记录）
    claimed = queue.claim_next(conn, now=T0)
    assert claimed is not None and claimed.status == "running" and claimed.attempts == 1
    assert _attempts(conn, job_id) == []

    worker = Worker(
        database_url=test_dsn,
        handlers=_registry("hot_snapshot", lambda job: HandlerResult(items_count=1)),
    )
    t_recover = T0 + timedelta(seconds=5)
    assert worker.recover(now=t_recover) == 1

    job = queue.get_job(conn, job_id)
    assert job.status == "queued" and job.attempts == 1
    assert job.scheduled_for == t_recover
    assert job.started_at is None and job.finished_at is None
    assert job.last_error == "worker_interrupted"

    rows = _attempts(conn, job_id)
    assert len(rows) == 1
    assert rows[0][0] == 1 and rows[0][1] is False and rows[0][2] == "worker_interrupted"

    # 恢复后的任务可被新 worker 再次认领并成功（attempts=2）
    assert worker.run_once(now=t_recover) is True
    job = queue.get_job(conn, job_id)
    assert job.status == "succeeded" and job.attempts == 2
    rows = _attempts(conn, job_id)
    assert [(r[0], r[1]) for r in rows] == [(1, False), (2, True)]

    # 没有遗留任务时恢复返回 0
    assert worker.recover(now=t_recover) == 0


def test_worker_restart_marks_exhausted_running_job_dead(conn, test_dsn):
    job_id = _enqueue_hot(conn, max_attempts=1)
    claimed = queue.claim_next(conn, now=T0)
    assert claimed is not None and claimed.attempts == 1

    worker = Worker(database_url=test_dsn, handlers=HandlerRegistry())
    t_recover = T0 + timedelta(seconds=5)
    assert worker.recover(now=t_recover) == 1
    job = queue.get_job(conn, job_id)
    assert job.status == "dead" and job.attempts == 1
    assert job.finished_at == t_recover and job.last_error == "worker_interrupted"
    rows = _attempts(conn, job_id)
    assert len(rows) == 1 and rows[0][1] is False and rows[0][2] == "worker_interrupted"


# --------------------------------------------------------------------------- 调度 tick


def _insert_account(conn, uid: str, *, role: str = "benchmark", status: str = "active") -> str:
    row = conn.execute(
        "INSERT INTO accounts (platform, platform_uid, nickname, role, status) VALUES ('douyin', %s, %s, %s, %s) RETURNING id",
        (uid, f"账号-{uid}", role, status),
    ).fetchone()
    return str(row[0])


def test_demo_accounts_are_skipped_by_scheduled_collection_ticks(conn):
    """is_demo 演示账号（无真实平台对象）不进入账号同步 / 作品发现 / 作品快照的定时调度。"""
    real_id = _insert_account(conn, "MS4wLjABAAAA_real")
    demo_id = _insert_account(conn, "t8_peer_demo")
    conn.execute("UPDATE accounts SET is_demo = true WHERE id = %s", (demo_id,))
    now = T0
    for account_id, work_id in ((real_id, "w_real"), (demo_id, "w_demo")):
        conn.execute(
            "INSERT INTO works (platform, platform_work_id, account_id, first_seen_at) VALUES ('douyin', %s, %s, %s)",
            (work_id, account_id, now - timedelta(hours=1)),
        )

    sync_jobs = enqueue_account_sync_tick(conn, now=now)
    assert len(sync_jobs) == 1
    assert conn.execute("SELECT target_id::text FROM collection_jobs WHERE id = %s", (sync_jobs[0],)).fetchone()[0] == real_id

    discover_jobs = enqueue_work_discover_tick(conn, now=now)
    assert len(discover_jobs) == 1
    assert conn.execute("SELECT target_id::text FROM collection_jobs WHERE id = %s", (discover_jobs[0],)).fetchone()[0] == real_id

    snapshot_jobs = enqueue_work_snapshot_tick(conn, now=now)
    assert len(snapshot_jobs) == 1
    snap_target = conn.execute(
        "SELECT w.platform_work_id FROM collection_jobs j JOIN works w ON w.id::text = j.target_id WHERE j.id = %s",
        (snapshot_jobs[0],),
    ).fetchone()[0]
    assert snap_target == "w_real"


def test_hot_snapshot_tick_enqueues_once_while_active(conn):
    first = enqueue_hot_snapshot_tick(conn, now=T0)
    assert first is not None
    assert enqueue_hot_snapshot_tick(conn, now=T0) is None
    job = queue.get_job(conn, first)
    assert job.job_type == "hot_snapshot" and job.target_type == "hot_board"
    assert job.target_id == "trending" and job.priority == 3


def test_account_sync_and_work_discover_ticks_only_target_active_non_dropped_accounts(conn):
    active = _insert_account(conn, "sec_active")
    observe = _insert_account(conn, "sec_observe", role="observe")
    _insert_account(conn, "sec_dropped", role="dropped")
    _insert_account(conn, "sec_paused", status="paused")

    sync_ids = enqueue_account_sync_tick(conn, now=T0)
    assert len(sync_ids) == 2
    rows = conn.execute(
        "SELECT target_id::text, priority, dedupe_key FROM collection_jobs WHERE job_type = 'account_sync'"
    ).fetchall()
    assert {row[0] for row in rows} == {active, observe}
    assert all(row[1] == 5 for row in rows)
    assert {row[2] for row in rows} == {f"account_sync:{active}", f"account_sync:{observe}"}
    # 活跃期间重复 tick 不产生新任务
    assert enqueue_account_sync_tick(conn, now=T0) == []

    discover_ids = enqueue_work_discover_tick(conn, now=T0)
    assert len(discover_ids) == 2
    assert enqueue_work_discover_tick(conn, now=T0) == []
    rows = conn.execute(
        "SELECT target_id::text, priority FROM collection_jobs WHERE job_type = 'work_discover'"
    ).fetchall()
    assert {row[0] for row in rows} == {active, observe}
    assert all(row[1] == 5 for row in rows)

    # 发现（5）严格先于详情（6）与快照（7），避免新作品被自己的后续任务挤后
    from app.jobs import queue

    assert queue.JOB_PRIORITIES["work_discover"] < queue.JOB_PRIORITIES["work_detail"]
    assert queue.JOB_PRIORITIES["work_detail"] <= queue.JOB_PRIORITIES["work_snapshot"]


def test_work_snapshot_tick_selects_only_due_works(conn):
    account_id = _insert_account(conn, "sec_snap")
    now = T0

    def add_work(platform_work_id: str, first_seen: datetime) -> str:
        row = conn.execute(
            "INSERT INTO works (platform, platform_work_id, account_id, first_seen_at) VALUES ('douyin', %s, %s, %s) RETURNING id",
            (platform_work_id, account_id, first_seen),
        ).fetchone()
        return str(row[0])

    def add_snapshot(work_id: str, captured_at: datetime) -> None:
        conn.execute(
            "INSERT INTO work_snapshots (work_id, captured_at, digg) VALUES (%s, %s, 1)",
            (work_id, captured_at),
        )

    recent_ok = add_work("w_recent_ok", now - timedelta(hours=2))
    add_snapshot(recent_ok, now - timedelta(hours=1))          # 6h 内有快照 → 不到期
    recent_due = add_work("w_recent_due", now - timedelta(hours=2))  # 无快照 → 到期

    mid_ok = add_work("w_mid_ok", now - timedelta(days=4))
    add_snapshot(mid_ok, now - timedelta(hours=2))             # 3–7 天，24h 内有快照 → 不到期
    mid_due = add_work("w_mid_due", now - timedelta(days=4))
    add_snapshot(mid_due, now - timedelta(hours=25))           # 24h 无快照 → 到期

    add_work("w_old", now - timedelta(days=10))                # 超过 7 天窗口 → 不处理
    add_work("w_future", now + timedelta(hours=1))             # 首见时间晚于 now → 不处理

    enqueued = enqueue_work_snapshot_tick(conn, now=now)
    assert len(enqueued) == 2
    rows = conn.execute(
        "SELECT target_id::text, priority, target_type FROM collection_jobs WHERE job_type = 'work_snapshot'"
    ).fetchall()
    assert {row[0] for row in rows} == {recent_due, mid_due}
    assert all(row[1] == 7 and row[2] == "work" for row in rows)

    # 活跃期去重
    assert enqueue_work_snapshot_tick(conn, now=now) == []


def test_work_snapshot_tick_skips_works_with_terminal_not_found_failure(conn):
    account_id = _insert_account(conn, "sec_snap_404")
    now = T0
    gone = conn.execute(
        "INSERT INTO works (platform, platform_work_id, account_id, first_seen_at) VALUES ('douyin', 'w_gone', %s, %s) RETURNING id::text",
        (account_id, now - timedelta(hours=2)),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO collection_jobs (job_type, target_type, target_id, status, attempts, last_error, created_at, finished_at) "
        "VALUES ('work_snapshot', 'work', %s, 'failed', 1, 'NOT_FOUND: The requested resource does not exist.', %s, %s)",
        (gone, now - timedelta(minutes=30), now - timedelta(minutes=30)),
    )
    alive = conn.execute(
        "INSERT INTO works (platform, platform_work_id, account_id, first_seen_at) VALUES ('douyin', 'w_alive', %s, %s) RETURNING id::text",
        (account_id, now - timedelta(hours=2)),
    ).fetchone()[0]
    enqueued = enqueue_work_snapshot_tick(conn, now=now)
    assert len(enqueued) == 1
    target = conn.execute("SELECT target_id FROM collection_jobs WHERE id = %s", (enqueued[0],)).fetchone()[0]
    assert target == alive


def _registry_with_all_scheduled_handlers() -> HandlerRegistry:
    registry = HandlerRegistry()
    for job_type in ("hot_snapshot", "account_sync", "work_discover", "work_snapshot"):
        registry.register(job_type, lambda job: HandlerResult())
    return registry


def test_build_scheduler_registers_ticks_only_for_registered_handlers(conn, test_dsn):
    _insert_account(conn, "sec_sched")

    full = build_scheduler(test_dsn, _registry_with_all_scheduled_handlers())
    try:
        full.start(paused=True)
        assert {job.id for job in full.get_jobs()} == {
            "tick_hot_snapshot",
            "tick_account_sync",
            "tick_work_discover",
            "tick_work_snapshot",
        }
        # 手动触发 hot tick 的 job 函数 → 应写入一条 hot_snapshot 任务
        hot_job = full.get_job("tick_hot_snapshot")
        assert hot_job is not None
        hot_job.func(*hot_job.args)
        assert conn.execute("SELECT count(*) FROM collection_jobs WHERE job_type = 'hot_snapshot'").fetchone()[0] == 1
    finally:
        full.shutdown(wait=False)

    empty = build_scheduler(test_dsn, HandlerRegistry())
    try:
        empty.start(paused=True)
        assert empty.get_jobs() == []
    finally:
        empty.shutdown(wait=False)

    partial = HandlerRegistry()
    partial.register("hot_snapshot", lambda job: None)
    only_hot = build_scheduler(test_dsn, partial)
    try:
        only_hot.start(paused=True)
        assert {job.id for job in only_hot.get_jobs()} == {"tick_hot_snapshot"}
    finally:
        only_hot.shutdown(wait=False)


def test_comment_sync_tick_enqueues_high_value_uncollected_works_with_quota(conn):
    from app.config import Settings
    from app.jobs.scheduler import enqueue_comment_sync_tick

    account_id = _insert_account(conn, "sec_comment_auto")
    for pid, comment_count, viral in (("cw_hi", 50, 88.0), ("cw_mid", 30, 70.0), ("cw_zero", 0, 99.0), ("cw_done", 20, 99.0)):
        conn.execute(
            "INSERT INTO works (platform, platform_work_id, account_id, comment_count, viral_index, comment_sync_status, publish_time) "
            "VALUES ('douyin', %s, %s, %s, %s, %s, %s)",
            (pid, account_id, comment_count, viral, "done" if pid == "cw_done" else "none", T0),
        )
    enqueued = enqueue_comment_sync_tick(conn, now=T0, settings=Settings(comment_daily_quota=1))
    assert len(enqueued) == 1
    job = conn.execute("SELECT target_type, job_type FROM collection_jobs WHERE job_type = 'comment_sync'").fetchone()
    assert job == ("work", "comment_sync")
    work_pid = conn.execute(
        "SELECT w.platform_work_id FROM collection_jobs j JOIN works w ON w.id::text = j.target_id WHERE j.job_type = 'comment_sync'"
    ).fetchone()[0]
    assert work_pid == "cw_hi"  # 更高 BI 且评论数 >0、未采过；跳过 0 评论与已采作品
    # 配额已用尽（同一自然日）：不再入队
    assert enqueue_comment_sync_tick(conn, now=T0, settings=Settings(comment_daily_quota=1)) == []
