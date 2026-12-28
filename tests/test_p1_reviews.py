"""P1-F7 T+3/T+7 自动复盘回写测试（真实 PostgreSQL tracklens_test + TestClient）。"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.config import Settings
from app.jobs import queue, scheduler
from app.jobs.handlers import HandlerRegistry, register_default_handlers
from app.main import create_app
from app.me import reviews as review_service
from app.me import service as me_service

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)


def _client(test_dsn: str, **overrides) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING", **overrides)))


def _insert_account(conn, uid: str, *, role: str = "me", followers: int = 10000) -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, status, build_status)
        VALUES ('douyin', %s, %s, %s, %s, 'active', 'ready') RETURNING id::text
        """,
        (uid, f"账号-{uid}", followers, role),
    ).fetchone()
    return str(row[0])


def _csv_bytes(header: list[str], rows: list[list[object]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue().encode("utf-8")


def _seed_history(conn, account_id: str, count: int = 20, digg: int = 100) -> None:
    base = NOW - timedelta(days=60)
    for index in range(count):
        conn.execute(
            """
            INSERT INTO my_works (account_id, platform_work_id, title, publish_time,
                                  play_count, digg_count, comment_count, collect_count, share_count, source)
            VALUES (%s, %s, %s, %s, 1000, %s, 0, 0, 0, 'manual')
            """,
            (account_id, f"hist_{index}", f"历史作品 {index}", base - timedelta(days=index), digg),
        )


def _create_work(conn, *, title: str, publish_time: datetime, now: datetime, digg: int = 0, pid: str | None = None) -> dict:
    return me_service.create_my_work(
        conn,
        {
            "platform_work_id": pid or f"p_{uuid.uuid4().hex[:10]}",
            "title": title,
            "publish_time": publish_time.isoformat(),
            "digg_count": digg,
            "play_count": 1000,
        },
        now=now,
    )


def test_reviews_api_created_filled_filter_and_overview(conn, test_dsn):
    client = _client(test_dsn)
    account_id = _insert_account(conn, "rev_me")
    real_now = datetime.now(timezone.utc)
    # 发布于 4 天前：T+3 已到期，创建时即用当前互动量回填；T+7 仍 pending
    work = _create_work(conn, title="四天前的作品", publish_time=real_now - timedelta(days=4), now=real_now, digg=160)
    assert work["title"] == "四天前的作品"

    listing = client.get("/api/me/reviews")
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["summary"] == {"pending": 1, "due": 0, "filled": 1, "missed": 0}
    assert len(body["items"]) == 2
    by_stage = {item["stage"]: item for item in body["items"]}
    assert by_stage["3d"]["status"] == "filled" and by_stage["3d"]["filled_source"] == "current"
    assert by_stage["3d"]["engagement"] == 160
    assert by_stage["3d"]["verdict"] == "unknown" and by_stage["3d"]["verdict_label"] == "样本不足"
    assert by_stage["3d"]["baseline_sample_size"] == 0
    assert by_stage["7d"]["status"] == "pending" and by_stage["7d"]["stage_label"] == "T+7 复盘"

    only_filled = client.get("/api/me/reviews", params={"status": "filled", "stage": "3d"}).json()
    assert len(only_filled["items"]) == 1 and only_filled["items"][0]["id"] == by_stage["3d"]["id"]
    assert only_filled["summary"]["pending"] == 1 and only_filled["summary"]["filled"] == 1
    assert client.get("/api/me/reviews", params={"status": "bogus"}).status_code == 400
    assert client.get("/api/me/reviews", params={"stage": "14d"}).status_code == 400

    overview = client.get("/api/me/overview").json()
    assert overview["reviews_summary"] == {"pending": 1, "due": 0, "filled": 1, "missed": 0}
    scan = client.post("/api/me/reviews/scan")
    assert scan.status_code == 200, scan.text
    assert {"ensured", "marked_due", "marked_missed", "reviews_summary"} <= set(scan.json().keys())


def test_review_scan_transitions_idempotent_and_no_publish_time(conn):
    account_id = _insert_account(conn, "scan_me")
    target = _create_work(conn, title="当天作品", publish_time=NOW, now=NOW, digg=10)
    no_time = me_service.create_my_work(conn, {"platform_work_id": "no_time_1", "title": "无发布时间", "digg_count": 5}, now=NOW)

    first = review_service.scan_review_slots(conn, now=NOW + timedelta(hours=1))
    assert first["marked_due"] == 0 and first["marked_missed"] == 0
    assert conn.execute("SELECT count(*) FROM my_work_review_slots WHERE my_work_id = %s", (no_time["id"],)).fetchone()[0] == 0

    # 超过 T+3 due_at → 3d=due，7d 仍 pending
    due_scan = review_service.scan_review_slots(conn, now=NOW + timedelta(hours=73))
    assert due_scan["marked_due"] == 1 and due_scan["marked_missed"] == 0
    again = review_service.scan_review_slots(conn, now=NOW + timedelta(hours=74))
    assert again["marked_due"] == 0 and again["marked_missed"] == 0
    stages = dict(conn.execute("SELECT stage, status FROM my_work_review_slots WHERE my_work_id = %s", (target["id"],)).fetchall())
    assert stages == {"3d": "due", "7d": "pending"}

    # 超过 T+3 due_at 7 天仍未回填 → missed；T+7 到期 → due
    late = review_service.scan_review_slots(conn, now=NOW + timedelta(hours=72 + 24 * 7 + 1))
    assert late["marked_missed"] == 1 and late["marked_due"] == 1
    stages = dict(conn.execute("SELECT stage, status FROM my_work_review_slots WHERE my_work_id = %s", (target["id"],)).fetchall())
    assert stages == {"3d": "missed", "7d": "due"}
    # 幂等
    late_again = review_service.scan_review_slots(conn, now=NOW + timedelta(hours=72 + 24 * 7 + 2))
    assert late_again["marked_missed"] == 0 and late_again["marked_due"] == 0
    # 已 missed 的占位不会被 current 回填静默覆盖
    review_service.sync_work_slots(conn, target["id"], now=NOW + timedelta(hours=72 + 24 * 7 + 3))
    status_3d = conn.execute(
        "SELECT status FROM my_work_review_slots WHERE my_work_id = %s AND stage = '3d'", (target["id"],)
    ).fetchone()[0]
    assert status_3d == "missed"


def test_review_snapshot_backfill_overwrites_only_on_stage_snapshot(conn):
    account_id = _insert_account(conn, "snap_me")
    _seed_history(conn, account_id, count=20, digg=100)
    work = _create_work(conn, title="基准样本作品", publish_time=NOW, now=NOW, digg=50)
    work_id = work["id"]

    # 72h 快照 → T+3 回填，ratio=1.2 on_track
    at_3d = NOW + timedelta(hours=73)
    snap = me_service.add_snapshot(conn, work_id, {"stage": "72h", "digg_count": 120, "comment_count": 0}, now=at_3d)
    slot = conn.execute(
        "SELECT status, engagement, baseline_median, baseline_sample_size, ratio, verdict, filled_source, snapshot_id "
        "FROM my_work_review_slots WHERE my_work_id = %s AND stage = '3d'",
        (work_id,),
    ).fetchone()
    assert slot[0] == "filled" and int(slot[1]) == 120 and float(slot[2]) == 100.0 and int(slot[3]) == 20
    assert float(slot[4]) == 1.2 and slot[5] == "on_track" and slot[6] == "snapshot:72h" and int(slot[7]) == snap["snapshot"]["id"]
    assert conn.execute(
        "SELECT status FROM my_work_review_slots WHERE my_work_id = %s AND stage = '7d'", (work_id,)
    ).fetchone()[0] == "pending"

    # 重新录入 72h 快照（显式阶段快照）可覆盖 → ratio=1.6 above，且仍为同一条快照行
    at_3d_later = NOW + timedelta(hours=80)
    snap2 = me_service.add_snapshot(conn, work_id, {"stage": "72h", "digg_count": 160}, now=at_3d_later)
    slot = conn.execute(
        "SELECT engagement, ratio, verdict, snapshot_id FROM my_work_review_slots WHERE my_work_id = %s AND stage = '3d'",
        (work_id,),
    ).fetchone()
    assert int(slot[0]) == 160 and float(slot[1]) == 1.6 and slot[2] == "above" and int(slot[3]) == snap2["snapshot"]["id"]

    # manual 快照 captured_at ≥ T+7 due_at → 回填最早未回填的到期占位（7d），低于 0.7 → below
    at_7d = NOW + timedelta(hours=170)
    manual = me_service.add_snapshot(
        conn, work_id, {"stage": "manual", "captured_at": at_7d.isoformat(), "digg_count": 60}, now=at_7d
    )
    slot7 = conn.execute(
        "SELECT status, engagement, ratio, verdict, filled_source, snapshot_id FROM my_work_review_slots "
        "WHERE my_work_id = %s AND stage = '7d'",
        (work_id,),
    ).fetchone()
    assert slot7[0] == "filled" and int(slot7[1]) == 60 and float(slot7[2]) == 0.6 and slot7[3] == "below"
    assert slot7[4] == "snapshot:manual" and int(slot7[5]) == manual["snapshot"]["id"]

    # 已回填占位不被后续 manual/import 快照静默覆盖
    me_service.add_snapshot(
        conn, work_id, {"stage": "manual", "captured_at": (at_7d + timedelta(hours=1)).isoformat(), "digg_count": 999},
        now=at_7d + timedelta(hours=1),
    )
    unchanged = conn.execute(
        "SELECT engagement, filled_source FROM my_work_review_slots WHERE my_work_id = %s AND stage = '7d'", (work_id,)
    ).fetchone()
    assert int(unchanged[0]) == 60 and unchanged[1] == "snapshot:manual"


def test_review_import_fills_due_slot_and_does_not_overwrite(conn):
    account_id = _insert_account(conn, "imp_me")
    _seed_history(conn, account_id, count=20, digg=100)
    created_at = NOW - timedelta(days=4)
    _create_work(conn, title="导入前作品", publish_time=created_at, now=created_at, digg=10, pid="imp_work_1")

    header = ["作品ID", "标题", "发布时间", "点赞", "播放量"]
    pub_text = created_at.strftime("%Y-%m-%d %H:%M:%S")
    data = _csv_bytes(header, [["imp_work_1", "导入后作品", pub_text, "150", "2000"]])
    result = me_service.import_my_works(conn, filename="my.csv", data=data, now=NOW)
    assert result["updated"] == 1 and result["created"] == 0

    rows = dict(
        (stage, (status, engagement, filled_source))
        for stage, status, engagement, filled_source in conn.execute(
            "SELECT stage, status, engagement, filled_source FROM my_work_review_slots s "
            "JOIN my_works m ON m.id = s.my_work_id WHERE m.account_id = %s AND m.platform_work_id = 'imp_work_1'",
            (account_id,),
        ).fetchall()
    )
    assert rows["3d"][0] == "filled" and rows["3d"][1] == 150 and rows["3d"][2] == "current"
    assert rows["7d"][0] == "pending"

    # 再次导入更高互动量：3d 已回填不被静默覆盖；T+7 已到期后的导入回填 7d
    data2 = _csv_bytes(header, [["imp_work_1", "导入后作品", pub_text, "999", "5000"]])
    me_service.import_my_works(conn, filename="my.csv", data=data2, now=NOW + timedelta(days=4))
    rows = dict(
        (stage, (status, engagement, filled_source))
        for stage, status, engagement, filled_source in conn.execute(
            "SELECT stage, status, engagement, filled_source FROM my_work_review_slots s "
            "JOIN my_works m ON m.id = s.my_work_id WHERE m.account_id = %s AND m.platform_work_id = 'imp_work_1'",
            (account_id,),
        ).fetchall()
    )
    assert rows["3d"][1] == 150 and rows["3d"][2] == "current"
    assert rows["7d"][0] == "filled" and rows["7d"][1] == 999 and rows["7d"][2] == "current"

    # 编辑作品（互动量变化）也不覆盖已回填
    work_id = str(conn.execute("SELECT id::text FROM my_works WHERE platform_work_id = 'imp_work_1'").fetchone()[0])
    me_service.update_my_work(conn, work_id, {"digg_count": 1200}, now=NOW + timedelta(days=5))
    engagement_7d = conn.execute(
        "SELECT engagement FROM my_work_review_slots WHERE my_work_id = %s AND stage = '7d'", (work_id,)
    ).fetchone()[0]
    assert int(engagement_7d) == 999


def test_review_scan_job_and_scheduler_tick(conn):
    _insert_account(conn, "job_me")
    _create_work(conn, title="任务作品", publish_time=NOW - timedelta(days=4), now=NOW - timedelta(days=4), digg=20)

    registry = HandlerRegistry()
    register_default_handlers(registry)
    assert "my_review_scan" in registry.job_types()

    first = scheduler.enqueue_my_review_scan_tick(conn, now=NOW)
    second = scheduler.enqueue_my_review_scan_tick(conn, now=NOW + timedelta(hours=1))
    assert first is not None and second is None
    job = conn.execute(
        "SELECT job_type, target_type, target_id, payload FROM collection_jobs WHERE dedupe_key = %s",
        (f"my_review_scan:{NOW.date().isoformat()}",),
    ).fetchone()
    assert job is not None and job[0] == "my_review_scan" and job[1] == "all"

    from app.jobs.handlers import HandlerResult
    from app.jobs.queue import JobRow
    from app.me.handler import run_my_review_scan_job

    job_row = JobRow(
        id="1", job_type="my_review_scan", target_type="all", target_id="*", dedupe_key="k",
        priority=8, status="running", attempts=1, max_attempts=3, scheduled_for=NOW,
        started_at=NOW, finished_at=None, last_error=None, payload={}, adapter=None,
    )
    result = run_my_review_scan_job(conn, job_row)
    assert isinstance(result, HandlerResult) and result.adapter == "my_review_scan"
    assert queue.JOB_MY_REVIEW_SCAN in queue.JOB_TYPES