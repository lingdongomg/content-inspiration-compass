"""T3-F2 指标计算引擎集成测试（PostgreSQL tracklens_test + FastAPI TestClient）。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.collectors.models import WorkDetail, WorkStats
from app.config import Settings
from app.jobs import queue
from app.jobs.handlers import HandlerRegistry, register_default_handlers
from app.jobs.scheduler import build_scheduler, enqueue_metrics_recompute_tick
from app.main import create_app
from app.metrics.thresholds import MetricThresholds
from app.works.metrics import compute_work_metrics, recompute_all_metrics, reset_stale_metrics
from app.works.service import run_work_detail, run_work_snapshot

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
THRESHOLDS = MetricThresholds()


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _insert_account(conn, uid: str, *, followers: int | None = 30_000, track_id: str | None = None) -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, track_id, role, status, build_status)
        VALUES ('douyin', %s, %s, %s, %s, 'benchmark', 'active', 'ready')
        RETURNING id::text
        """,
        (uid, f"账号-{uid}", followers, track_id),
    ).fetchone()
    return str(row[0])


def _insert_track(conn, name: str) -> str:
    row = conn.execute("INSERT INTO tracks (name) VALUES (%s) RETURNING id::text", (name,)).fetchone()
    return str(row[0])


def _insert_work(
    conn,
    account_id: str,
    pid: str,
    *,
    digg: int = 0,
    comment: int = 0,
    collect: int = 0,
    share: int = 0,
    publish_time: datetime | None = None,
) -> str:
    row = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, digg, comment_count, collect_count,
                           share_count, publish_time)
        VALUES ('douyin', %s, %s, %s, %s, %s, %s, %s)
        RETURNING id::text
        """,
        (pid, account_id, digg, comment, collect, share, publish_time if publish_time is not None else NOW - timedelta(days=1)),
    ).fetchone()
    return str(row[0])


def _metrics_row(conn, work_id: str):
    return conn.execute(
        """
        SELECT engagement, interaction_rate, viral_index, is_viral, rising_score, is_rising,
               is_low_fan_viral, metric_version, metrics_computed_at
        FROM works WHERE id = %s
        """,
        (work_id,),
    ).fetchone()


def _snapshot(conn, work_id: str, captured_at: datetime, digg: int) -> None:
    conn.execute(
        "INSERT INTO work_snapshots (work_id, captured_at, digg) VALUES (%s, %s, %s)",
        (work_id, captured_at, digg),
    )


def _job(job_type: str, target_id: str, target_type: str = "work") -> queue.JobRow:
    return queue.JobRow(
        id=str(uuid.uuid4()),
        job_type=job_type,
        target_type=target_type,
        target_id=target_id,
        dedupe_key=None,
        priority=queue.JOB_PRIORITIES.get(job_type, 6),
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


class FakeAdapter:
    name = "fake-metrics"

    def __init__(self, stats: WorkStats, *, publish_time: datetime | None = None):
        self.stats = stats
        self.publish_time = publish_time

    def fetch_work(self, work_id: str) -> WorkDetail:
        return WorkDetail(
            platform="douyin",
            work_id=work_id,
            title="详情标题",
            description="详情文案",
            tags=("话题甲",),
            duration_ms=30_000,
            created_at=self.publish_time or (NOW - timedelta(hours=20)),
            kind="video",
            stats=self.stats,
        )


# --------------------------------------------------------------------------- BI / 爆款边界


def test_bi_percentile_boundaries_low_fan_viral_and_ir_floor(conn):
    account = _insert_account(conn, "m_acc_1", followers=30_000)  # < 5w
    # 26 条 E=1..26；两条 E=27（并列，BI=90.0）；两条 E=30（BI=96.67）
    for value in range(1, 27):
        _insert_work(conn, account, f"m_low_{value}", digg=value)
    tie_a = _insert_work(conn, account, "m_tie_a", digg=20, comment=4, collect=2, share=1)  # E=27
    _insert_work(conn, account, "m_tie_b", digg=27)
    top_any = _insert_work(conn, account, "m_top_a", digg=25, comment=3, collect=1, share=1)  # E=30
    _insert_work(conn, account, "m_top_b", digg=30)

    # BI=90.0 边界：is_viral=True，但尚未达到低粉爆款 95
    res_tie = compute_work_metrics(conn, tie_a, now=NOW, thresholds=THRESHOLDS)
    assert res_tie["engagement"] == 27
    assert res_tie["viral_index"] == 90.0 and res_tie["is_viral"] is True
    assert res_tie["is_low_fan_viral"] is False
    assert res_tie["pool_sample"] == 30
    assert res_tie["interaction_rate"] == round(27 / 30_000, 4)
    assert res_tie["metric_version"] == THRESHOLDS.metric_version
    row = _metrics_row(conn, tie_a)
    assert row[0] == 27 and float(row[1]) == round(27 / 30_000, 4)
    assert float(row[2]) == 90.0 and row[3] is True and row[6] is False and row[7] == 1
    assert row[8] == NOW

    # BI=85.0（E=26）：不爆款
    below_id = conn.execute("SELECT id::text FROM works WHERE platform_work_id = 'm_low_26'").fetchone()[0]
    res_below = compute_work_metrics(conn, below_id, now=NOW, thresholds=THRESHOLDS)
    assert res_below["viral_index"] == 85.0 and res_below["is_viral"] is False
    assert res_below["is_low_fan_viral"] is False

    # BI=96.67（E=30）且粉丝 3w：低粉爆款
    res_top = compute_work_metrics(conn, top_any, now=NOW, thresholds=THRESHOLDS)
    assert res_top["viral_index"] == 96.67 and res_top["is_viral"] is True
    assert res_top["is_low_fan_viral"] is True
    assert _metrics_row(conn, top_any)[6] is True

    # 高粉丝同分作品不低粉爆款；IR 分母下限 1000（粉丝 500 → max(500,1000)=1000）
    big = _insert_account(conn, "m_acc_big", followers=200_000)
    big_top = _insert_work(conn, big, "m_big_top", digg=30)
    res_big = compute_work_metrics(conn, big_top, now=NOW, thresholds=THRESHOLDS)
    # 全局池：30 条原账号作品（1..26,27,27,30,30）+ 这条 30 = 31 条
    # less=28, equal=3 → (28+1.5)/31*100 = 95.16
    assert res_big["pool_sample"] == 31
    assert res_big["viral_index"] == 95.16 and res_big["is_viral"] is True
    assert res_big["is_low_fan_viral"] is False

    tiny = _insert_account(conn, "m_acc_tiny", followers=500)
    tiny_work = _insert_work(conn, tiny, "m_tiny_work", digg=27)
    res_tiny = compute_work_metrics(conn, tiny_work, now=NOW, thresholds=THRESHOLDS)
    assert res_tiny["interaction_rate"] == 0.027  # 27 / max(500, 1000)
    # 池 32 条：less=26, equal=3（两条 27 + 本条）→ 85.94 → 不爆款
    assert res_tiny["viral_index"] == 85.94 and res_tiny["is_viral"] is False
    assert res_tiny["is_low_fan_viral"] is False

    missing_followers = _insert_account(conn, "m_acc_null", followers=None)
    null_work = _insert_work(conn, missing_followers, "m_null_work", digg=5)
    res_null = compute_work_metrics(conn, null_work, now=NOW, thresholds=THRESHOLDS)
    assert res_null["interaction_rate"] == 0.005
    assert res_null["is_low_fan_viral"] is False


def test_insufficient_sample_track_pool_and_window_protection(conn):
    # 29 条（全部有指标）：样本不足 → BI / rising 均为 NULL，不输出误导性数值
    acc_small = _insert_account(conn, "m_small", followers=10_000)
    small_ids = [_insert_work(conn, acc_small, f"m_small_{i}", digg=10 + i) for i in range(29)]
    first = small_ids[0]
    res = compute_work_metrics(conn, first, now=NOW, thresholds=THRESHOLDS)
    assert res["engagement"] == 10 and res["interaction_rate"] == 0.001
    assert res["viral_index"] is None and res["is_viral"] is False
    assert res["rising_score"] is None and res["is_rising"] is False
    assert res["pool_sample"] == 29
    row = _metrics_row(conn, first)
    assert row[2] is None and row[3] is False and row[4] is None and row[5] is False
    assert row[8] == NOW

    # 第 30 条加入后样本达标 → 有 BI
    _insert_work(conn, acc_small, "m_small_extra", digg=10)
    res2 = compute_work_metrics(conn, first, now=NOW, thresholds=THRESHOLDS)
    assert res2["pool_sample"] == 30 and res2["viral_index"] is not None

    # 赛道池：track_a 30 条 E=1..30，track_b 30 条 E=1000；track_a 的目标作品只在 track_a 内比较
    conn.execute("DELETE FROM works")
    track_a = _insert_track(conn, "赛道A")
    track_b = _insert_track(conn, "赛道B")
    acc_a = _insert_account(conn, "m_track_a", track_id=track_a)
    acc_b = _insert_account(conn, "m_track_b", track_id=track_b)
    for i in range(1, 31):
        _insert_work(conn, acc_a, f"m_a_{i}", digg=i)
    for i in range(1, 31):
        _insert_work(conn, acc_b, f"m_b_{i}", digg=1000)
    target_a = conn.execute("SELECT id::text FROM works WHERE platform_work_id = 'm_a_30'").fetchone()[0]
    res_a = compute_work_metrics(conn, target_a, now=NOW, thresholds=THRESHOLDS)
    assert res_a["pool_sample"] == 30
    assert res_a["viral_index"] == 98.33 and res_a["is_viral"] is True   # 29/30 → 98.33
    assert res_a["is_low_fan_viral"] is True
    # 未带赛道的账号使用全局池（两条赛道 60 条 + 自身 = 61 条）：E=999 低于 30 条 track_b（1000）→ 50.0
    acc_global = _insert_account(conn, "m_global", followers=300_000, track_id=None)
    g_work = _insert_work(conn, acc_global, "m_global_1", digg=999)
    res_g = compute_work_metrics(conn, g_work, now=NOW, thresholds=THRESHOLDS)
    assert res_g["pool_sample"] == 61
    assert res_g["viral_index"] == 50.0 and res_g["is_viral"] is False  # less=30, equal=1 → 30.5/61

    # 窗口外历史作品：全量重算不改动其 BI/rising（保留原版本结果）
    old = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, digg, publish_time,
                           viral_index, rising_score, is_viral, is_rising, metric_version)
        VALUES ('douyin', 'm_old', %s, 5, %s, 77.5, 60.0, false, false, 0)
        RETURNING id::text
        """,
        (acc_a, NOW - timedelta(days=120)),
    ).fetchone()[0]
    summary = recompute_all_metrics(conn, now=NOW, thresholds=THRESHOLDS)
    assert summary["total"] == 61  # 30 + 30 + 1（全局新作品）；不含 120 天前的旧作品
    old_row = _metrics_row(conn, old)
    assert float(old_row[2]) == 77.5 and float(old_row[4]) == 60.0 and old_row[7] == 0
    assert old_row[0] is None  # 未被本次重算触碰

    # publish_time 为空：只更新 E/IR，BI/rising 不参与池
    no_pub = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, digg, comment_count, publish_time)
        VALUES ('douyin', 'm_nopub', %s, 9, 1, NULL) RETURNING id::text
        """,
        (acc_a,),
    ).fetchone()[0]
    res_np = compute_work_metrics(conn, no_pub, now=NOW, thresholds=THRESHOLDS)
    assert res_np["outside_pool_window"] is True
    assert res_np["engagement"] == 10 and res_np["interaction_rate"] == round(10 / 30_000, 4)
    assert res_np["viral_index"] is None and res_np["is_viral"] is False
    np_row = _metrics_row(conn, no_pub)
    assert np_row[0] == 10 and np_row[2] is None and np_row[8] == NOW
    assert compute_work_metrics(conn, str(uuid.uuid4()), now=NOW) is None
    assert compute_work_metrics(conn, "not-a-uuid", now=NOW) is None

    # metric_version 升级：清理旧版本窗口内结果（窗口外仍保留）
    conn.execute("UPDATE works SET metric_version = 0 WHERE platform_work_id = 'm_a_1'")
    cleared = reset_stale_metrics(conn, now=NOW, thresholds=THRESHOLDS)
    assert cleared == 1
    cleared_row = _metrics_row(conn, conn.execute("SELECT id::text FROM works WHERE platform_work_id = 'm_a_1'").fetchone()[0])
    assert cleared_row[2] is None and cleared_row[3] is False and cleared_row[4] is None
    assert float(_metrics_row(conn, old)[2]) == 77.5


def test_rising_score_from_snapshots_and_is_rising(conn):
    account = _insert_account(conn, "m_rise", followers=50_000)
    publish_time = NOW - timedelta(hours=10)
    work_ids: list[str] = []
    for i in range(1, 31):
        work_id = _insert_work(conn, account, f"m_rise_{i}", digg=10 + i * 10, publish_time=publish_time)
        work_ids.append(work_id)
        # 基准快照（9 小时前，digg=10）→ 最新快照（NOW，digg=10 + i*10）
        _snapshot(conn, work_id, NOW - timedelta(hours=9), 10)
        _snapshot(conn, work_id, NOW, 10 + i * 10)
    top = work_ids[-1]      # delta=300 → 速度 30/h → 30 个速度中最大 → 98.33
    mid = work_ids[14]      # delta=150 → 速度 15/h → 第 15 名 → 48.33

    res_top = compute_work_metrics(conn, top, now=NOW, thresholds=THRESHOLDS)
    assert res_top["rising_score"] == 98.33 and res_top["is_rising"] is True
    assert res_top["rising_pool_sample"] == 30
    row_top = _metrics_row(conn, top)
    assert float(row_top[4]) == 98.33 and row_top[5] is True
    res_mid = compute_work_metrics(conn, mid, now=NOW, thresholds=THRESHOLDS)
    assert res_mid["rising_score"] == 48.33 and res_mid["is_rising"] is False

    # 负增量按 0；只有一条快照的作品 rising 为 NULL
    slow = _insert_work(conn, account, "m_rise_slow", digg=20, publish_time=publish_time)
    _snapshot(conn, slow, NOW - timedelta(hours=9), 100)
    _snapshot(conn, slow, NOW, 50)
    res_slow = compute_work_metrics(conn, slow, now=NOW, thresholds=THRESHOLDS)
    assert res_slow["rising_score"] is not None and res_slow["rising_score"] < 50
    assert res_slow["is_rising"] is False

    single = _insert_work(conn, account, "m_rise_single", digg=20, publish_time=publish_time)
    _snapshot(conn, single, NOW, 50)
    res_single = compute_work_metrics(conn, single, now=NOW, thresholds=THRESHOLDS)
    assert res_single["rising_score"] is None and res_single["is_rising"] is False

    # 阈值可由配置覆盖：把起飞阈值调低到 40，则 mid（48.33）也算起飞
    loose = MetricThresholds(rising_threshold=40.0)
    assert compute_work_metrics(conn, mid, now=NOW, thresholds=loose)["is_rising"] is True


# --------------------------------------------------------------------------- 任务 hooks / API


def test_detail_and_snapshot_hooks_and_batch_recompute(conn, test_dsn):
    account = _insert_account(conn, "m_hook", followers=20_000)
    work_ids = [_insert_work(conn, account, f"m_hook_{i}", digg=i + 1, publish_time=NOW - timedelta(hours=20)) for i in range(1, 31)]
    target = work_ids[-1]

    detail = FakeAdapter(WorkStats(digg=1000, comment=200, collect=100, share=50, play=5000), publish_time=NOW - timedelta(hours=20))
    run_work_detail(conn, _job("work_detail", target), adapter=detail, now=NOW, thresholds=THRESHOLDS)
    row = _metrics_row(conn, target)
    assert row[0] == 1350
    assert float(row[1]) == round(1350 / 20_000, 4)
    assert float(row[2]) == 98.33 and row[3] is True
    assert row[6] is True  # 粉丝 2w 且 BI ≥ 95 → 低粉爆款
    assert row[8] == NOW

    # 快照 hook：新快照更新 E/BI，并按快照速度计算 rising（池内仅 1 条有速度 → 样本不足为 NULL）
    later = NOW + timedelta(hours=6)
    snap = FakeAdapter(WorkStats(digg=1300, comment=220, collect=110, share=60, play=6000))
    run_work_snapshot(conn, _job("work_snapshot", target), adapter=snap, now=later, thresholds=THRESHOLDS)
    row2 = _metrics_row(conn, target)
    assert row2[0] == 1690 and float(row2[2]) == 98.33 and row2[8] == later
    assert row2[4] is None and row2[5] is False

    # 批量重算：摘要字段完整
    summary = recompute_all_metrics(conn, now=later, thresholds=THRESHOLDS)
    assert summary["total"] == 30
    assert summary["viral"] >= 1 and summary["low_fan_viral"] >= 1
    assert summary["metric_version"] == THRESHOLDS.metric_version
    assert len(summary["items"]) == 30

    # Handler 与调度注册
    registry = HandlerRegistry()
    register_default_handlers(registry)
    assert {"work_metrics", "metrics_recompute"} <= registry.job_types()
    scheduler = build_scheduler(test_dsn, registry)
    try:
        jobs = {job.id: job for job in scheduler.get_jobs()}
        assert "tick_metrics_recompute" in jobs
        trigger = str(jobs["tick_metrics_recompute"].trigger)
        assert "hour='3'" in trigger and "minute='40'" in trigger
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)

    # API：口径说明 / 全量重算入队（去重）/ 单作品重算 / 错误码
    client = _client(test_dsn)
    defs = client.get("/api/metrics/definitions")
    assert defs.status_code == 200
    body = defs.json()
    assert body["metric_version"] == 1 and body["thresholds"]["min_pool_sample"] == 30
    assert {item["key"] for item in body["definitions"]} >= {
        "engagement", "interaction_rate", "viral_index", "rising_score", "is_viral", "is_low_fan_viral", "is_rising",
    }

    enq = client.post("/api/metrics/recompute")
    assert enq.status_code == 202 and enq.json()["created"] is True
    job_id = enq.json()["job_id"]
    job = queue.get_job(conn, job_id)
    assert job is not None and job.job_type == "metrics_recompute" and job.target_type == "all" and job.target_id == "*"
    assert job.priority == queue.JOB_PRIORITIES["metrics_recompute"] and job.dedupe_key == "metrics_recompute:all"
    again = client.post("/api/metrics/recompute")
    assert again.status_code == 202 and again.json() == {"job_id": None, "created": False}
    assert enqueue_metrics_recompute_tick(conn, now=NOW) is None

    single = client.post(f"/api/works/{target}/metrics/recompute")
    assert single.status_code == 200
    payload = single.json()
    assert payload["work_id"] == target and payload["engagement"] == 1690
    assert payload["viral_index"] == 98.33 and payload["is_low_fan_viral"] is True
    assert isinstance(payload["metrics_computed_at"], str)
    assert client.post(f"/api/works/{uuid.uuid4()}/metrics/recompute").status_code == 404
    assert client.post("/api/works/not-a-uuid/metrics/recompute").status_code == 404
