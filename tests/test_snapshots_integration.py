"""T2-F5 粉丝快照、走势查询与快照任务集成测试（PostgreSQL tracklens_test + FastAPI TestClient）。"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.accounts import service as accounts_service
from app.accounts import snapshots as snapshots_service
from app.accounts.snapshots import (
    INSUFFICIENT_HISTORY_HINT,
    business_date,
    capture_account_snapshot,
    get_follower_trend,
    run_account_snapshot,
)
from app.accounts.service import AccountNotFoundError
from app.collectors.models import AccountProfile, Page, WorkBrief
from app.config import Settings
from app.jobs import queue
from app.jobs.handlers import HandlerRegistry, PermanentJobError
from app.jobs.scheduler import build_scheduler, enqueue_account_snapshot_tick
from app.jobs.worker import Worker
from app.main import create_app

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
SHANGHAI = timezone(timedelta(hours=8))


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _insert_account(
    conn,
    uid: str,
    *,
    followers: int | None = 1000,
    total_likes: int | None = 5000,
    works_count: int | None = 10,
    role: str = "benchmark",
    status: str = "active",
    build_status: str = "ready",
) -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, total_likes, works_count,
                              role, status, build_status)
        VALUES ('douyin', %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id::text
        """,
        (uid, f"账号-{uid}", followers, total_likes, works_count, role, status, build_status),
    ).fetchone()
    return str(row[0])


def _insert_snapshot(conn, account_id: str, stat_date: date, followers: int | None) -> None:
    conn.execute(
        """
        INSERT INTO account_snapshots (account_id, stat_date, followers, total_likes, works_count,
                                       delta_followers, captured_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (account_id, stat_date, followers, 5000, 10, None, NOW),
    )


# --------------------------------------------------------------------------- 快照写入与 delta


def test_capture_snapshot_upsert_delta_and_timezone_business_date(conn):
    account = _insert_account(conn, "snap_a", followers=1000, total_likes=5000, works_count=10)

    # 2026-12-27 12:00 UTC = 上海 20:00 → 业务日 2026-12-27
    first = capture_account_snapshot(conn, account, now=NOW)
    assert first["stat_date"] == date(2026, 12, 27)
    assert first["followers"] == 1000 and first["total_likes"] == 5000 and first["works_count"] == 10
    assert first["delta_followers"] is None  # 无上一快照

    # 同日再次抓取（如 14:05 同步后）→ 幂等更新同一行，delta 仍相对上一业务日（不存在 → NULL）
    conn.execute(
        "UPDATE accounts SET followers = 1100, total_likes = 5100, works_count = 11 WHERE id = %s",
        (account,),
    )
    same_day = capture_account_snapshot(conn, account, now=NOW + timedelta(hours=1))
    assert same_day["stat_date"] == date(2026, 12, 27)
    assert same_day["followers"] == 1100 and same_day["delta_followers"] is None
    assert conn.execute("SELECT count(*) FROM account_snapshots WHERE account_id = %s", (account,)).fetchone()[0] == 1

    # 跨业务日：2026-12-27 16:30 UTC = 上海 2026-12-28 00:30 → 新的一行，delta = 1250 - 1100 = 150
    conn.execute("UPDATE accounts SET followers = 1250, works_count = 12 WHERE id = %s", (account,))
    next_day = capture_account_snapshot(conn, account, now=NOW + timedelta(hours=4, minutes=30))
    assert next_day["stat_date"] == date(2026, 12, 28)
    assert next_day["followers"] == 1250 and next_day["delta_followers"] == 150
    assert next_day["works_count"] == 12

    # 同日再次抓取：更新当天行并重新按上一业务日计算 delta（1300 - 1100 = 200），前一日行不受影响
    conn.execute("UPDATE accounts SET followers = 1300 WHERE id = %s", (account,))
    recaptured = capture_account_snapshot(conn, account, now=NOW + timedelta(hours=5))
    assert recaptured["delta_followers"] == 200
    rows = conn.execute(
        "SELECT stat_date, followers, delta_followers FROM account_snapshots WHERE account_id = %s ORDER BY stat_date",
        (account,),
    ).fetchall()
    assert rows == [(date(2026, 12, 27), 1100, None), (date(2026, 12, 28), 1300, 200)]

    # 粉丝数缺失（NULL）的边界：当前 NULL → delta NULL；上一快照 NULL → 当前 delta 仍 NULL
    account_b = _insert_account(conn, "snap_b", followers=None)
    b1 = capture_account_snapshot(conn, account_b, now=NOW)
    assert b1["followers"] is None and b1["delta_followers"] is None
    conn.execute("UPDATE accounts SET followers = 500 WHERE id = %s", (account_b,))
    b2 = capture_account_snapshot(conn, account_b, now=NOW + timedelta(days=1))
    assert b2["followers"] == 500 and b2["delta_followers"] is None  # 上一快照为 NULL，不估算
    conn.execute("UPDATE accounts SET followers = 560 WHERE id = %s", (account_b,))
    b3 = capture_account_snapshot(conn, account_b, now=NOW + timedelta(days=2))
    assert b3["delta_followers"] == 60

    # 时间边界：UTC 15:59 仍属当天，16:00 UTC 起进入次日（Asia/Shanghai）
    assert business_date(datetime(2026, 12, 27, 15, 59, tzinfo=timezone.utc)) == date(2026, 12, 27)
    assert business_date(datetime(2026, 12, 27, 16, 0, tzinfo=timezone.utc)) == date(2026, 12, 28)

    with pytest.raises(AccountNotFoundError):
        capture_account_snapshot(conn, str(uuid.uuid4()), now=NOW)


# --------------------------------------------------------------------------- 走势查询


def test_follower_trend_windows_no_fill_and_insufficient_history(conn):
    account = _insert_account(conn, "trend_a")
    end = date(2026, 12, 27)  # NOW 对应的上海业务日

    # 只有当天 1 条快照 → 1 个点 + 空态提示
    _insert_snapshot(conn, account, end, 1000)
    trend = get_follower_trend(conn, account, days=7, now=NOW)
    assert trend["days"] == 7 and trend["start_date"] == date(2026, 12, 21) and trend["end_date"] == end
    assert trend["point_count"] == 1 and len(trend["points"]) == 1
    assert trend["points"][0]["stat_date"] == end and trend["points"][0]["followers"] == 1000
    assert trend["insufficient_history"] is True and trend["hint"] == INSUFFICIENT_HISTORY_HINT

    # 补齐稀疏快照：12-21/22/23（缺 24/25/26）、12-10、12-01、11-27（30 日窗口外）、10-15、09-29（90 日窗口边界）
    for day, followers in [
        (date(2026, 12, 23), 1020),
        (date(2026, 12, 22), 1010),
        (date(2026, 12, 21), 1005),
        (date(2026, 12, 10), 980),
        (date(2026, 12, 1), 950),
        (date(2026, 11, 27), 900),
        (date(2026, 10, 15), 800),
        (date(2026, 9, 29), 700),
    ]:
        _insert_snapshot(conn, account, day, followers)

    # 7 日窗口：start=12-21 → 仅 12-21/22/23/27 四个真实点，缺失的 24–26 不补造
    week = get_follower_trend(conn, account, days=7, now=NOW)
    assert week["start_date"] == date(2026, 12, 21)
    assert [p["stat_date"] for p in week["points"]] == [
        date(2026, 12, 21),
        date(2026, 12, 22),
        date(2026, 12, 23),
        date(2026, 12, 27),
    ]
    assert week["point_count"] == 4 and week["insufficient_history"] is False and week["hint"] is None
    db_rows = conn.execute(
        "SELECT count(*) FROM account_snapshots WHERE account_id = %s AND stat_date BETWEEN %s AND %s",
        (account, week["start_date"], week["end_date"]),
    ).fetchone()[0]
    assert week["point_count"] == db_rows  # 点数与窗口内快照行数一致

    # 30 日窗口：start=11-28 → 排除 11-27（窗口外），共 6 个真实点（缺失日期不补造）
    month = get_follower_trend(conn, account, days=30, now=NOW)
    assert month["start_date"] == date(2026, 11, 28)
    month_dates = [p["stat_date"] for p in month["points"]]
    assert date(2026, 11, 27) not in month_dates
    assert month_dates == [
        date(2026, 12, 1),
        date(2026, 12, 10),
        date(2026, 12, 21),
        date(2026, 12, 22),
        date(2026, 12, 23),
        date(2026, 12, 27),
    ]

    # 90 日窗口：start=09-29 → 包含 09-29 边界与 10-15
    quarter = get_follower_trend(conn, account, days=90, now=NOW)
    assert quarter["start_date"] == date(2026, 9, 29)
    quarter_dates = [p["stat_date"] for p in quarter["points"]]
    assert quarter_dates[0] == date(2026, 9, 29) and date(2026, 10, 15) in quarter_dates
    assert len(quarter_dates) == 9
    # 顺序升序 + 字段完整
    assert quarter_dates == sorted(quarter_dates)
    assert set(quarter["points"][0]) == {
        "stat_date",
        "followers",
        "total_likes",
        "works_count",
        "delta_followers",
        "captured_at",
    }

    # 无任何快照的账号：0 点、空态提示、不补造
    empty_account = _insert_account(conn, "trend_empty")
    empty = get_follower_trend(conn, empty_account, days=30, now=NOW)
    assert empty["points"] == [] and empty["point_count"] == 0
    assert empty["insufficient_history"] is True and empty["hint"] == INSUFFICIENT_HISTORY_HINT

    with pytest.raises(ValueError):
        get_follower_trend(conn, account, days=14, now=NOW)


# --------------------------------------------------------------------------- account_sync 写入快照


class _FakeAdapter:
    name = "fake-sync"

    def __init__(self, profile: AccountProfile) -> None:
        self.profile = profile

    def fetch_profile(self, sec_uid: str) -> AccountProfile:
        assert sec_uid == self.profile.sec_uid
        return self.profile

    def fetch_works(self, sec_uid: str, *, cursor: str | None = None, count: int = 20) -> Page[WorkBrief]:
        return Page(items=[])


def _make_sync_job(account_id: str) -> queue.JobRow:
    return queue.JobRow(
        id=str(uuid.uuid4()),
        job_type="account_sync",
        target_type="account",
        target_id=account_id,
        dedupe_key=None,
        priority=5,
        status="running",
        attempts=1,
        max_attempts=3,
        scheduled_for=None,
        started_at=NOW,
        finished_at=None,
        last_error=None,
        payload={},
        adapter=None,
    )


def test_account_sync_writes_daily_snapshot(conn):
    account = _insert_account(conn, "sync_snap", followers=100, total_likes=10, works_count=0)
    adapter1 = _FakeAdapter(
        AccountProfile(
            platform="douyin",
            sec_uid="sync_snap",
            nickname="同步账号",
            follower_count=70000,
            total_likes=3000,
            works_count=5,
        )
    )
    accounts_service.run_account_sync(conn, _make_sync_job(account), adapter=adapter1, now=NOW)
    row = conn.execute(
        "SELECT stat_date, followers, total_likes, works_count, delta_followers FROM account_snapshots WHERE account_id = %s",
        (account,),
    ).fetchone()
    assert row == (date(2026, 12, 27), 70000, 3000, 5, None)

    # 次日同步：写入新快照并计算 delta
    adapter2 = _FakeAdapter(
        AccountProfile(
            platform="douyin",
            sec_uid="sync_snap",
            nickname="同步账号",
            follower_count=70250,
            total_likes=3100,
            works_count=6,
        )
    )
    accounts_service.run_account_sync(conn, _make_sync_job(account), adapter=adapter2, now=NOW + timedelta(days=1))
    rows = conn.execute(
        "SELECT stat_date, followers, delta_followers FROM account_snapshots WHERE account_id = %s ORDER BY stat_date",
        (account,),
    ).fetchall()
    assert rows == [(date(2026, 12, 27), 70000, None), (date(2026, 12, 28), 70250, 250)]


# --------------------------------------------------------------------------- 快照任务、handler 与调度器


def test_account_snapshot_tick_handler_worker_and_scheduler(conn, test_dsn, monkeypatch):
    active_a = _insert_account(conn, "snap_job_a", followers=1000)
    active_b = _insert_account(conn, "snap_job_b", followers=2000)
    paused = _insert_account(conn, "snap_job_paused", status="paused")
    dropped = _insert_account(conn, "snap_job_dropped", role="dropped")
    pending = _insert_account(conn, "snap_job_pending", build_status="pending")

    job_ids = enqueue_account_snapshot_tick(conn, now=NOW)
    assert len(job_ids) == 2
    assert enqueue_account_snapshot_tick(conn, now=NOW) == []  # 活跃期去重
    jobs = conn.execute(
        "SELECT job_type, target_type, target_id, priority, dedupe_key FROM collection_jobs ORDER BY target_id"
    ).fetchall()
    assert {(row[2], row[0], row[1], row[3]) for row in jobs} == {
        (active_a, "account_snapshot", "account", 5),
        (active_b, "account_snapshot", "account", 5),
    }
    assert {row[4] for row in jobs} == {f"account_snapshot:{active_a}", f"account_snapshot:{active_b}"}

    # 不可执行账号的防御性拒绝（不调用采集器，仅本地写快照）
    def _job_for(target: str) -> queue.JobRow:
        return queue.JobRow(
            id=str(uuid.uuid4()), job_type="account_snapshot", target_type="account", target_id=target,
            dedupe_key=None, priority=5, status="running", attempts=1, max_attempts=3,
            scheduled_for=None, started_at=NOW, finished_at=None, last_error=None, payload={}, adapter=None,
        )

    for target in (paused, dropped, pending, str(uuid.uuid4()), "not-a-uuid"):
        with pytest.raises(PermanentJobError):
            run_account_snapshot(conn, _job_for(target), now=NOW)

    # Worker 端到端执行两条任务：成功记账 items_count=1，写入当天快照
    monkeypatch.setattr(
        "app.accounts.handler.get_settings",
        lambda: Settings(database_url=test_dsn, log_level="WARNING"),
    )
    registry = HandlerRegistry()
    from app.accounts.handler import account_snapshot_handler

    registry.register("account_snapshot", account_snapshot_handler)
    worker = Worker(database_url=test_dsn, handlers=registry)
    assert worker.run_once(now=NOW + timedelta(minutes=1)) is True
    assert worker.run_once(now=NOW + timedelta(minutes=1)) is True
    assert worker.run_once(now=NOW + timedelta(minutes=1)) is False
    rows = conn.execute(
        "SELECT account_id::text, followers FROM account_snapshots ORDER BY followers"
    ).fetchall()
    assert rows == [(active_a, 1000), (active_b, 2000)]
    attempts = conn.execute(
        "SELECT ok, items_count FROM collection_attempts ORDER BY items_count"
    ).fetchall()
    assert attempts == [(True, 1), (True, 1)]
    succeeded = conn.execute(
        "SELECT count(*) FROM collection_jobs WHERE job_type = 'account_snapshot' AND status = 'succeeded'"
    ).fetchone()[0]
    assert succeeded == 2

    # 调度器：仅注册 account_snapshot handler 时挂载 tick_account_snapshot（每日 03:10），未注册时不挂载
    scheduler = build_scheduler(test_dsn, registry)
    try:
        scheduler.start(paused=True)
        jobs_by_id = {job.id: job for job in scheduler.get_jobs()}
        assert set(jobs_by_id) == {"tick_account_snapshot"}
        trigger = str(jobs_by_id["tick_account_snapshot"].trigger)
        assert "hour='3'" in trigger and "minute='10'" in trigger
        job_obj = jobs_by_id["tick_account_snapshot"]
        job_obj.func(*job_obj.args)
        assert conn.execute(
            "SELECT count(*) FROM collection_jobs WHERE job_type = 'account_snapshot' AND status = 'queued'"
        ).fetchone()[0] == 2
    finally:
        scheduler.shutdown(wait=False)

    empty_scheduler = build_scheduler(test_dsn, HandlerRegistry())
    try:
        empty_scheduler.start(paused=True)
        assert empty_scheduler.get_jobs() == []
    finally:
        empty_scheduler.shutdown(wait=False)


# --------------------------------------------------------------------------- API


def test_profile_card_api_trend_windows_and_errors(conn, test_dsn):
    client = _client(test_dsn)
    account = _insert_account(conn, "snap_api", followers=1200, total_likes=8000, works_count=12)

    # 新账号：仅当天 1 条快照
    end = business_date(datetime.now(timezone.utc))
    for offset, followers in [(0, 1200), (1, 1180), (2, 1150), (4, 1100), (6, 1000)]:
        _insert_snapshot(conn, account, end - timedelta(days=offset), followers)

    resp = client.get(f"/api/accounts/{account}/profile-card")
    assert resp.status_code == 200
    body = resp.json()
    assert body["trend"]["days"] == 30  # 默认 30 日
    assert body["trend"]["point_count"] == 5  # 7 日内只有 5 条，缺失的 2 天不补造
    assert [p["stat_date"] for p in body["trend"]["points"]] == [
        str(end - timedelta(days=d)) for d in (6, 4, 2, 1, 0)
    ]
    assert body["trend"]["insufficient_history"] is False and body["trend"]["hint"] is None
    assert body["account"]["id"] == account and body["account"]["followers"] == 1200
    assert "recent_works" in body

    week = client.get(f"/api/accounts/{account}/profile-card?days=7").json()
    assert week["trend"]["days"] == 7 and week["trend"]["point_count"] == 5
    quarter = client.get(f"/api/accounts/{account}/profile-card?days=90").json()
    assert quarter["trend"]["days"] == 90 and quarter["trend"]["point_count"] == 5

    # 仅 1 条当天快照的新账号：1 个点 + 提示「历史快照不足，持续采集后显示走势」
    fresh = _insert_account(conn, "snap_api_fresh", followers=500)
    _insert_snapshot(conn, fresh, end, 500)
    fresh_card = client.get(f"/api/accounts/{fresh}/profile-card?days=7")
    assert fresh_card.status_code == 200
    fbody = fresh_card.json()
    assert fbody["trend"]["point_count"] == 1 and len(fbody["trend"]["points"]) == 1
    assert fbody["trend"]["insufficient_history"] is True
    assert fbody["trend"]["hint"] == "历史快照不足，持续采集后显示走势"

    # 无快照账号：0 个点同样给出提示
    empty = _insert_account(conn, "snap_api_empty")
    ebody = client.get(f"/api/accounts/{empty}/profile-card?days=7").json()
    assert ebody["trend"]["point_count"] == 0 and ebody["trend"]["hint"] == "历史快照不足，持续采集后显示走势"

    # 参数校验与 404
    assert client.get(f"/api/accounts/{account}/profile-card?days=14").status_code == 422
    assert client.get(f"/api/accounts/{uuid.uuid4()}/profile-card").status_code == 404
    assert client.get("/api/accounts/not-a-uuid/profile-card").status_code == 404
