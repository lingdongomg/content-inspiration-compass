"""T4-F1 热榜快照、补采与看板 API 集成测试（PostgreSQL tracklens_test + FastAPI TestClient）。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.collectors.errors import CollectorResponseError
from app.collectors.models import HotBoard, HotItem
from app.config import Settings
from app.jobs import queue
from app.jobs.handlers import HandlerRegistry, PermanentJobError, register_default_handlers
from app.jobs.scheduler import (
    build_scheduler,
    enqueue_hot_backfill_tick,
    enqueue_hot_snapshot_tick,
)
from app.main import create_app
from app.trends import service as trends_service
from app.trends.service import (
    floor_slot,
    get_hot_board_items,
    get_hot_board_overview,
    local_day_bounds,
    run_hot_backfill,
    run_hot_snapshot,
    shanghai_today,
)

NOW = datetime(2026, 12, 27, 12, 7, 0, tzinfo=timezone.utc)


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _job(
    job_type: str,
    *,
    target_id: str = "trending",
    target_type: str = "hot_board",
    payload: dict | None = None,
) -> queue.JobRow:
    return queue.JobRow(
        id=str(uuid.uuid4()),
        job_type=job_type,
        target_type=target_type,
        target_id=target_id,
        dedupe_key=None,
        priority=queue.JOB_PRIORITIES.get(job_type, 5),
        status="running",
        attempts=1,
        max_attempts=3,
        scheduled_for=None,
        started_at=NOW,
        finished_at=None,
        last_error=None,
        payload=dict(payload or {}),
        adapter=None,
    )


class FakeHotAdapter:
    name = "fake-hot"

    def __init__(self, items=None, *, board: str = "trending", error: Exception | None = None):
        self.items = list(
            items
            if items is not None
            else [
                HotItem(word="热榜第一条", web_url="https://www.douyin.com/hot/1", rank=None, hot_value=9_000_001, content_count=123, cover_url="https://cdn.example/hot1.jpg"),
                HotItem(word="热榜第二条", web_url="https://www.douyin.com/hot/2", rank=2, hot_value=8_000_002),
                HotItem(word="热榜第三条", web_url="https://www.douyin.com/hot/3", rank=2, hot_value=None),  # 上游 rank 重复
            ]
        )
        self.board = board
        self.error = error
        self.calls = 0

    def fetch_hot_board(self) -> HotBoard:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return HotBoard(platform="douyin", board=self.board, items=self.items)


def _hot_rows(conn, snapshot_at: datetime):
    return conn.execute(
        "SELECT rank, title, heat, item_url, matched_keyword, raw FROM hot_items WHERE board_type = 'trending' AND snapshot_at = %s ORDER BY rank",
        (snapshot_at,),
    ).fetchall()


# --------------------------------------------------------------------------- run_hot_snapshot


def test_hot_snapshot_writes_ranked_items_idempotently_and_validates(conn):
    adapter = FakeHotAdapter()
    job = _job("hot_snapshot", payload={"snapshot_at": "2026-12-27T12:00:00+00:00"})
    result = run_hot_snapshot(conn, job, adapter=adapter, now=NOW)
    assert result.items_count == 3 and result.adapter == "fake-hot" and result.http_status == 200
    assert result.request_info == {
        "hot_snapshot": {
            "board_type": "trending",
            "snapshot_at": "2026-12-27T12:00:00+00:00",
            "items": 3,
            "replaced": 0,
            "matched": 0,
        }
    }
    slot = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    rows = _hot_rows(conn, slot)
    assert [(r[0], r[1], r[2], r[3]) for r in rows] == [
        (1, "热榜第一条", 9_000_001, "https://www.douyin.com/hot/1"),
        (2, "热榜第二条", 8_000_002, "https://www.douyin.com/hot/2"),
        (3, "热榜第三条", None, "https://www.douyin.com/hot/3"),
    ]
    assert rows[0][4] is None  # matched_keyword 留给 T4-F4
    assert rows[0][5] == {"content_count": 123, "cover_url": "https://cdn.example/hot1.jpg"}
    assert rows[2][5] == {}

    # 同一槽位重跑（上游名次变化/条目更少）：先删后插，不残留旧名次、不产生重复
    smaller = FakeHotAdapter(items=[HotItem(word="新榜首", web_url="https://www.douyin.com/hot/9", hot_value=1)])
    replaced = run_hot_snapshot(conn, job, adapter=smaller, now=NOW + timedelta(minutes=2))
    assert replaced.items_count == 1 and replaced.request_info["hot_snapshot"]["replaced"] == 3
    rows2 = _hot_rows(conn, slot)
    assert [(r[0], r[1]) for r in rows2] == [(1, "新榜首")]
    assert conn.execute("SELECT count(*) FROM hot_items WHERE board_type = 'trending'").fetchone()[0] == 1

    # 无 payload 时按执行时刻所在槽位（12:47 → 12:30）
    result3 = run_hot_snapshot(conn, _job("hot_snapshot"), adapter=adapter, now=NOW + timedelta(minutes=40))
    assert result3.request_info["hot_snapshot"]["snapshot_at"] == "2026-12-27T12:30:00+00:00"
    assert conn.execute("SELECT count(DISTINCT snapshot_at) FROM hot_items").fetchone()[0] == 2

    # 校验：非法 target / 非法 snapshot_at / 榜单不匹配 / 空榜单
    with pytest.raises(PermanentJobError):
        run_hot_snapshot(conn, _job("hot_snapshot", target_id="*"), adapter=adapter, now=NOW)
    with pytest.raises(PermanentJobError):
        run_hot_snapshot(conn, _job("hot_snapshot", payload={"snapshot_at": "not-a-time"}), adapter=adapter, now=NOW)
    with pytest.raises(PermanentJobError):
        run_hot_snapshot(conn, _job("hot_snapshot"), adapter=FakeHotAdapter(board="hot_search"), now=NOW)
    with pytest.raises(CollectorResponseError):
        run_hot_snapshot(conn, _job("hot_snapshot"), adapter=FakeHotAdapter(items=[]), now=NOW)
    # 采集器异常向上抛给 Worker 处理重试，不落库
    before = conn.execute("SELECT count(*) FROM hot_items").fetchone()[0]
    try:
        run_hot_snapshot(conn, _job("hot_snapshot"), adapter=FakeHotAdapter(error=CollectorResponseError("boom", retryable=True)), now=NOW)
    except CollectorResponseError:
        pass
    else:  # pragma: no cover
        raise AssertionError("expected CollectorResponseError")
    assert conn.execute("SELECT count(*) FROM hot_items").fetchone()[0] == before


# --------------------------------------------------------------------------- 槽位 tick 与补采


def test_hot_snapshot_tick_is_slot_scoped(conn):
    t0 = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    first = enqueue_hot_snapshot_tick(conn, now=t0 + timedelta(minutes=7))
    assert first is not None
    job = queue.get_job(conn, first)
    assert job is not None and job.job_type == "hot_snapshot" and job.target_id == "trending"
    assert job.priority == 3 and job.payload == {"snapshot_at": "2026-12-27T12:00:00+00:00"}
    assert job.dedupe_key == "hot_snapshot:trending:2026-12-27T12:00:00+00:00"
    # 同一槽位重复 tick → 去重
    assert enqueue_hot_snapshot_tick(conn, now=t0 + timedelta(minutes=29)) is None
    # 下一个槽位 → 新任务
    second = enqueue_hot_snapshot_tick(conn, now=t0 + timedelta(minutes=30))
    assert second is not None and second != first
    assert queue.get_job(conn, second).payload == {"snapshot_at": "2026-12-27T12:30:00+00:00"}

    # 补采 tick：活跃期去重
    b1 = enqueue_hot_backfill_tick(conn, now=t0)
    assert b1 is not None
    b_job = queue.get_job(conn, b1)
    assert b_job.job_type == "hot_backfill" and b_job.target_type == "all" and b_job.target_id == "*"
    assert b_job.priority == 4 and b_job.payload == {"board_type": "trending"}
    assert enqueue_hot_backfill_tick(conn, now=t0 + timedelta(hours=1)) is None


def _seed_recent_slots(conn, now: datetime, *, count: int = 48) -> list[datetime]:
    """为最近 24h 的每个槽位写一条热榜记录（共 48 个槽位：当前槽位及之前 23.5h）。"""
    current = floor_slot(now)
    slots = [current - timedelta(minutes=30 * i) for i in range(count)][::-1]
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO hot_items (platform, board_type, snapshot_at, rank, title, heat) VALUES ('douyin', 'trending', %s, 1, %s, 100)",
            [(slot, f"占位-{slot.isoformat()}") for slot in slots],
        )
    return slots


def test_hot_backfill_enqueues_missing_slot_and_restores_deleted_batch_idempotently(conn):
    current = floor_slot(NOW)
    slots = _seed_recent_slots(conn, NOW)
    assert len(slots) == 48 and slots[-1] == current
    deleted_slot = slots[-2]  # 最近一个完整槽位（当前槽位的前一个）
    conn.execute("DELETE FROM hot_items WHERE snapshot_at = %s", (deleted_slot,))
    assert conn.execute("SELECT count(DISTINCT snapshot_at) FROM hot_items").fetchone()[0] == 47

    backfill_job = _job("hot_backfill", target_id="*", target_type="all", payload={"board_type": "trending"})
    result = run_hot_backfill(conn, backfill_job, now=NOW)
    assert result.items_count == 1
    info = result.request_info["hot_backfill"]
    assert info["expected"] == 48 and info["filled"] == 47 and info["missing_total"] == 1 and info["enqueued"] == 1
    assert info["window_end"] == current.isoformat()

    jobs = conn.execute(
        "SELECT id, target_type, target_id, priority, payload, dedupe_key FROM collection_jobs WHERE job_type = 'hot_snapshot'"
    ).fetchall()
    assert len(jobs) == 1
    job_id, target_type, target_id, priority, payload, dedupe_key = jobs[0]
    assert target_type == "hot_board" and target_id == "trending" and priority == 3
    assert payload == {"snapshot_at": deleted_slot.isoformat()}
    assert dedupe_key == f"hot_snapshot:trending:{deleted_slot.isoformat()}"

    # 再跑一次补采：该槽位的 hot_snapshot 仍处 queued（活跃去重），不会重复入队
    again = run_hot_backfill(conn, backfill_job, now=NOW + timedelta(minutes=1))
    assert again.request_info["hot_backfill"]["enqueued"] == 0
    assert conn.execute("SELECT count(*) FROM collection_jobs WHERE job_type = 'hot_snapshot'").fetchone()[0] == 1

    # Worker 执行补采任务（注入假采集器）→ 被删批次恢复，且重跑不重复
    adapter = FakeHotAdapter()
    snapshot_job = queue.get_job(conn, job_id)
    run_hot_snapshot(conn, snapshot_job, adapter=adapter, now=NOW)
    assert conn.execute("SELECT count(DISTINCT snapshot_at) FROM hot_items").fetchone()[0] == 48
    restored = _hot_rows(conn, deleted_slot)
    assert [r[1] for r in restored] == ["热榜第一条", "热榜第二条", "热榜第三条"]
    total_after_first = conn.execute("SELECT count(*) FROM hot_items").fetchone()[0]
    assert total_after_first == 47 + 3
    # 同一任务重试（模拟 worker 重复投递）：先删后插，行数不变、无重复
    run_hot_snapshot(conn, snapshot_job, adapter=adapter, now=NOW + timedelta(minutes=2))
    assert conn.execute("SELECT count(*) FROM hot_items").fetchone()[0] == total_after_first
    assert conn.execute("SELECT count(*) FROM hot_items WHERE snapshot_at = %s", (deleted_slot,)).fetchone()[0] == 3

    # 按指定历史日期补采：payload.date 决定窗口（该本地日 48 个槽位）
    past_day = shanghai_today(NOW) - timedelta(days=2)
    start_utc, _ = local_day_bounds(past_day)
    conn.execute(
        "INSERT INTO hot_items (platform, board_type, snapshot_at, rank, title) VALUES ('douyin', 'trending', %s, 1, '唯一已采')",
        (start_utc,),
    )
    day_job = _job("hot_backfill", target_id="*", target_type="all", payload={"board_type": "trending", "date": past_day.isoformat()})
    day_result = run_hot_backfill(conn, day_job, now=NOW, max_slots=5)
    day_info = day_result.request_info["hot_backfill"]
    assert day_info["date"] == past_day.isoformat() and day_info["expected"] == 48
    # 该日只有 00:00 有数据 → 缺 47 个，单次最多入队 5 个（最近的缺口优先）
    assert day_info["missing_total"] == 47 and day_info["enqueued"] == 5
    day_jobs = conn.execute(
        "SELECT payload, dedupe_key FROM collection_jobs WHERE job_type = 'hot_snapshot' AND dedupe_key LIKE %s ORDER BY dedupe_key",
        (f"hot_snapshot:trending:{past_day.isoformat()}%",),
    ).fetchall()
    assert len(day_jobs) == 5
    assert all(row[1].startswith("hot_snapshot:trending:") for row in day_jobs)
    # 未来日期 / 非法日期 → PermanentJobError
    for bad in ({"board_type": "trending", "date": (shanghai_today(NOW) + timedelta(days=1)).isoformat()}, {"board_type": "trending", "date": "2026-13-40"}):
        with pytest.raises(PermanentJobError):
            run_hot_backfill(conn, _job("hot_backfill", target_id="*", target_type="all", payload=bad), now=NOW)


def test_hot_board_overview_and_items_api(conn, test_dsn):
    client = _client(test_dsn)
    today = shanghai_today()
    past_day = today - timedelta(days=1)
    start_utc, end_utc = local_day_bounds(past_day)

    # 历史日：只采了前 2 个槽位（第 1 个 2 条、第 2 个 1 条）
    conn.execute(
        """
        INSERT INTO hot_items (platform, board_type, snapshot_at, rank, title, heat, category, item_url, matched_keyword, raw)
        VALUES
          ('douyin', 'trending', %s, 1, '早间热点一', 50000, '社会', 'https://www.douyin.com/hot/11', NULL, '{"content_count": 10}'::jsonb),
          ('douyin', 'trending', %s, 2, '早间热点二', 40000, NULL, NULL, '家装', '{}'::jsonb),
          ('douyin', 'trending', %s, 1, '早间热点三', NULL, NULL, NULL, NULL, '{}'::jsonb)
        """,
        (start_utc, start_utc, start_utc + timedelta(minutes=30)),
    )

    resp = client.get("/api/hot-boards", params={"board_type": "trending", "date": past_day.isoformat()})
    assert resp.status_code == 200
    body = resp.json()
    assert body["board_type"] == "trending" and body["label"] == "抖音热榜"
    assert body["date"] == past_day.isoformat() and body["interval_minutes"] == 30
    assert body["expected_slots"] == 48 and body["filled_slots"] == 2 and len(body["slots"]) == 48
    assert len(body["missing_slots"]) == 46
    # 种子数据第 2 条（早间热点二）的 matched_keyword='家装' → 第一个槽位 2 条中命中 1 条
    assert body["matched_count"] == 1
    assert body["slots"][0] == {"snapshot_at": start_utc.isoformat(), "filled": True, "count": 2, "matched": 1}
    assert body["slots"][1]["filled"] is True and body["slots"][1]["count"] == 1
    assert body["slots"][2]["filled"] is False and body["slots"][2]["count"] == 0
    assert body["latest_snapshot_at"] == (start_utc + timedelta(minutes=30)).isoformat()
    assert body["latest_in_day"] == (start_utc + timedelta(minutes=30)).isoformat()
    assert {b["value"] for b in body["board_types"]} >= {"trending"}
    assert body["missing_slots"][0] == (start_utc + timedelta(hours=1)).isoformat()

    # 批次条目：按 rank 升序，字段与库一致
    items = client.get(
        "/api/hot-boards/items",
        params={"board_type": "trending", "snapshot_at": start_utc.isoformat().replace("+00:00", "Z")},
    )
    assert items.status_code == 200
    payload = items.json()
    assert payload["total"] == 2 and payload["snapshot_at"] == start_utc.isoformat()
    first, second = payload["items"]
    assert first["rank"] == 1 and first["title"] == "早间热点一" and first["heat"] == 50000
    assert first["category"] == "社会" and first["item_url"] == "https://www.douyin.com/hot/11"
    assert first["matched_keyword"] is None and first["content_count"] == 10
    assert second["rank"] == 2 and second["title"] == "早间热点二" and second["matched_keyword"] == "家装"
    # 缺失批次 → 404；非法参数 → 400 / 422
    missing_slot = start_utc + timedelta(hours=1)
    assert client.get("/api/hot-boards/items", params={"snapshot_at": missing_slot.isoformat()}).status_code == 404
    assert client.get("/api/hot-boards/items", params={"snapshot_at": "bad-time"}).status_code == 400
    assert client.get("/api/hot-boards", params={"date": "2026-13-40"}).status_code == 400
    assert client.get("/api/hot-boards", params={"date": (today + timedelta(days=1)).isoformat()}).status_code == 400
    assert client.get("/api/hot-boards", params={"board_type": "bad type!"}).status_code == 400

    # 默认日期 = 今天：只统计已到期槽位（1..48 个）；库中无今日数据 → 全部缺采
    today_resp = client.get("/api/hot-boards")
    assert today_resp.status_code == 200
    today_body = today_resp.json()
    assert today_body["date"] == today.isoformat()
    assert 1 <= today_body["expected_slots"] <= 48
    assert today_body["filled_slots"] == 0 and len(today_body["missing_slots"]) == today_body["expected_slots"]
    assert today_body["latest_snapshot_at"] == (start_utc + timedelta(minutes=30)).isoformat()  # 跨天仍显示最近快照

    # 直接调用服务层与 API 一致（同一 now）
    service_body = get_hot_board_overview(conn, board_type="trending", date=past_day.isoformat(), now=datetime.now(timezone.utc))
    assert service_body["expected_slots"] == 48 and service_body["filled_slots"] == 2
    assert get_hot_board_items(conn, board_type="trending", snapshot_at=missing_slot) is None


def test_hot_board_backfill_api_enqueues_jobs_with_validation(conn, test_dsn):
    client = _client(test_dsn)
    today = shanghai_today()

    resp = client.post("/api/hot-boards/backfill", json={"board_type": "trending"})
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["created"] is True and body["job_id"]
    job = queue.get_job(conn, body["job_id"])
    assert job.job_type == "hot_backfill" and job.target_type == "all" and job.target_id == "*"
    assert job.payload == {"board_type": "trending"} and job.priority == 4
    # 活跃期重复请求 → 去重（同 dedupe_key）
    dup = client.post("/api/hot-boards/backfill", json={"board_type": "trending"})
    assert dup.status_code == 202 and dup.json() == {"job_id": None, "created": False, "dedupe_key": "hot_backfill:trending:recent"}

    # 指定历史日期：独立 dedupe_key + payload 带上 date
    past = (today - timedelta(days=1)).isoformat()
    day = client.post("/api/hot-boards/backfill", json={"board_type": "trending", "date": past})
    assert day.status_code == 202 and day.json()["created"] is True
    day_job = queue.get_job(conn, day.json()["job_id"])
    assert day_job.payload == {"board_type": "trending", "date": past}
    assert day_job.dedupe_key == f"hot_backfill:trending:{past}"

    assert client.post("/api/hot-boards/backfill", json={"date": "2026-13-40"}).status_code == 400
    assert client.post("/api/hot-boards/backfill", json={"date": (today + timedelta(days=1)).isoformat()}).status_code == 400
    assert client.post("/api/hot-boards/backfill", json={"board_type": "bad type!"}).status_code == 400


def test_hot_handlers_registered_and_scheduler_ticks(conn, test_dsn):
    registry = HandlerRegistry()
    register_default_handlers(registry)
    assert {"hot_snapshot", "hot_backfill"} <= registry.job_types()
    scheduler = build_scheduler(test_dsn, registry)
    try:
        jobs = {job.id: job for job in scheduler.get_jobs()}
        assert {"tick_hot_snapshot", "tick_hot_backfill"} <= set(jobs)
        snap_trigger = str(jobs["tick_hot_snapshot"].trigger)
        backfill_trigger = str(jobs["tick_hot_backfill"].trigger)
        assert "minute='*/30'" in snap_trigger
        assert "minute='5'" in backfill_trigger
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)
