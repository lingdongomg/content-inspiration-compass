"""T1-F6 采集任务中心集成测试（真实 PostgreSQL tracklens_test + TestClient）。"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.config import Settings
from app.jobs import queue
from app.main import create_app
from app.trends.hot_words import current_week_start
from app.trends.service import floor_slot


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _insert_account(conn, uid: str, *, role: str = "benchmark", status: str = "active") -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, status, build_status)
        VALUES ('douyin', %s, %s, 30000, %s, %s, 'ready')
        RETURNING id::text
        """,
        (uid, f"账号-{uid}", role, status),
    ).fetchone()
    return str(row[0])


def _insert_work(conn, account_id: str, pid: str = "job_work") -> str:
    row = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, title)
        VALUES ('douyin', %s, %s, %s) RETURNING id::text
        """,
        (pid, account_id, f"作品-{pid}"),
    ).fetchone()
    return str(row[0])


def _insert_job(
    conn,
    job_type: str,
    target_type: str,
    target_id: str,
    *,
    status: str = "queued",
    dedupe_key: str | None = None,
    last_error: str | None = None,
    created_at: datetime | None = None,
    payload: dict | None = None,
) -> str:
    row = conn.execute(
        """
        INSERT INTO collection_jobs
            (job_type, target_type, target_id, dedupe_key, priority, status, attempts, max_attempts,
             last_error, payload, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, 0, 3, %s, %s::jsonb, %s)
        RETURNING id::text
        """,
        (
            job_type,
            target_type,
            target_id,
            dedupe_key,
            queue.JOB_PRIORITIES[job_type],
            status,
            last_error,
            json.dumps(payload or {}),
            created_at or datetime.now(timezone.utc),
        ),
    ).fetchone()
    return str(row[0])


# --------------------------------------------------------------------------- 列表、筛选与分页


def test_jobs_list_filters_pagination_summary_and_meta(conn, test_dsn):
    client = _client(test_dsn)
    account_id = _insert_account(conn, "jobs_acc")
    work_id = _insert_work(conn, account_id, "jobs_w1")
    now = datetime(2026, 12, 28, 10, 0, 0, tzinfo=timezone.utc)
    job_sync = _insert_job(conn, "account_sync", "account", account_id, dedupe_key=f"account_sync:{account_id}", created_at=now - timedelta(minutes=5))
    job_detail = _insert_job(conn, "work_detail", "work", work_id, status="succeeded", created_at=now - timedelta(minutes=4))
    job_snap_failed = _insert_job(
        conn, "work_snapshot", "work", work_id, status="failed", last_error="collector_error: UPSTREAM_RISK_CONTROL", created_at=now - timedelta(minutes=3)
    )
    job_snap_dead = _insert_job(conn, "work_snapshot", "work", work_id, status="dead", last_error="worker_interrupted", created_at=now - timedelta(minutes=2))
    job_hot = _insert_job(conn, "hot_snapshot", "hot_board", "trending", status="running", created_at=now - timedelta(minutes=1))

    resp = client.get("/api/jobs")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 5 and body["page"] == 1 and body["page_size"] == 20 and body["pages"] == 1
    assert body["summary"] == {"queued": 1, "running": 1, "succeeded": 1, "failed": 1, "dead": 1}
    # 默认按创建时间倒序
    assert [item["id"] for item in body["items"]] == [job_hot, job_snap_dead, job_snap_failed, job_detail, job_sync]
    by_id = {item["id"]: item for item in body["items"]}
    assert by_id[job_sync]["job_type_label"] == "账号同步 / 自动建档"
    assert by_id[job_sync]["target_label"] == "账号-jobs_acc"
    assert by_id[job_sync]["triggerable"] is True
    assert by_id[job_detail]["target_label"] == "作品-jobs_w1"
    assert by_id[job_hot]["target_label"] == "抖音热榜"
    assert by_id[job_snap_failed]["last_error"].startswith("collector_error")
    assert by_id[job_sync]["payload"] == {} and by_id[job_sync]["created_at"].startswith("2026-12-28T09:55:00")

    # 状态筛选：summary 仍按非 status 条件统计
    failed = client.get("/api/jobs", params={"status": "failed"}).json()
    assert failed["total"] == 1 and failed["items"][0]["id"] == job_snap_failed
    assert failed["summary"]["queued"] == 1 and failed["summary"]["failed"] == 1

    # 类型 + 状态组合筛选
    snap = client.get("/api/jobs", params={"job_type": "work_snapshot"}).json()
    assert snap["total"] == 2 and {i["id"] for i in snap["items"]} == {job_snap_failed, job_snap_dead}
    assert snap["summary"] == {"queued": 0, "running": 0, "succeeded": 0, "failed": 1, "dead": 1}
    dead = client.get("/api/jobs", params={"job_type": "work_snapshot", "status": "dead"}).json()
    assert dead["total"] == 1 and dead["items"][0]["id"] == job_snap_dead

    # 目标维度筛选
    by_target_type = client.get("/api/jobs", params={"target_type": "account"}).json()
    assert by_target_type["total"] == 1 and by_target_type["items"][0]["id"] == job_sync
    by_target_id = client.get("/api/jobs", params={"target_id": work_id}).json()
    assert by_target_id["total"] == 3 and by_target_id["summary"]["dead"] == 1

    # 分页不重不漏
    page1 = client.get("/api/jobs", params={"page": 1, "page_size": 2}).json()
    page2 = client.get("/api/jobs", params={"page": 2, "page_size": 2}).json()
    page3 = client.get("/api/jobs", params={"page": 3, "page_size": 2}).json()
    assert page1["pages"] == 3 and len(page1["items"]) == 2 and len(page2["items"]) == 2 and len(page3["items"]) == 1
    seen = [i["id"] for i in [*page1["items"], *page2["items"], *page3["items"]]]
    assert len(seen) == 5 and len(set(seen)) == 5
    empty_page = client.get("/api/jobs", params={"page": 9, "page_size": 2}).json()
    assert empty_page["items"] == [] and empty_page["total"] == 5

    # 单任务详情 / 404 / 参数校验
    detail = client.get(f"/api/jobs/{job_snap_failed}")
    assert detail.status_code == 200 and detail.json()["target_label"] == "作品-jobs_w1"
    assert client.get(f"/api/jobs/{uuid.uuid4()}").status_code == 404
    assert client.get("/api/jobs/not-a-uuid").status_code == 404
    assert client.get("/api/jobs", params={"status": "unknown"}).status_code == 400
    assert client.get("/api/jobs", params={"job_type": "nope"}).status_code == 400
    assert client.get("/api/jobs", params={"target_type": "nope"}).status_code == 400
    assert client.get("/api/jobs", params={"page": 0}).status_code == 422
    assert client.get("/api/jobs", params={"page_size": 101}).status_code == 422

    meta = client.get("/api/jobs/meta").json()
    assert meta["job_type_labels"]["account_sync"] == "账号同步 / 自动建档"
    assert len(meta["manual_triggers"]) == 13
    assert {"job_type": "work_detail", "target_type": "work", "note": "补全标题/文案/话题/时长/音乐/封面等详情"} in meta["manual_triggers"]
    assert meta["defaults"]["max_page_size"] == 100


# --------------------------------------------------------------------------- 尝试记录、重试与取消


def test_job_attempts_retry_and_cancel_flow(conn, test_dsn):
    client = _client(test_dsn)
    account_id = _insert_account(conn, "retry_acc")

    # 手动触发 → 201 入队；重复触发 → 200 去重返回同一任务
    created = client.post("/api/jobs", json={"job_type": "account_sync", "target_id": account_id})
    assert created.status_code == 201, created.text
    job_id = created.json()["job_id"]
    assert created.json()["created"] is True and created.json()["already_running"] is False
    assert created.json()["dedupe_key"] == f"account_sync:{account_id}"
    dup = client.post("/api/jobs", json={"job_type": "account_sync", "target_id": account_id})
    assert dup.status_code == 200
    assert dup.json()["job_id"] == job_id and dup.json()["already_running"] is True and dup.json()["created"] is False

    # 排队中任务不能重试；取消运行中/未知状态有明确错误
    assert client.post(f"/api/jobs/{job_id}/retry").status_code == 409
    assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 200

    # 取消后任务状态=failed/cancelled_by_user，worker 不会认领
    cancelled_row = conn.execute("SELECT status, last_error, finished_at FROM collection_jobs WHERE id = %s", (job_id,)).fetchone()
    assert cancelled_row[0] == "failed" and cancelled_row[1] == "cancelled_by_user" and cancelled_row[2] is not None
    assert queue.claim_next(conn) is None
    again_cancel = client.post(f"/api/jobs/{job_id}/cancel")
    assert again_cancel.status_code == 409 and again_cancel.json()["error"]["code"] == "JOB_NOT_CANCELLABLE"

    # 重试已取消（failed）任务 → 新任务行、原任务保留
    retried = client.post(f"/api/jobs/{job_id}/retry")
    assert retried.status_code == 201, retried.text
    new_id = retried.json()["job_id"]
    assert new_id != job_id and retried.json()["retried_from"] == job_id and retried.json()["status"] == "queued"
    original = conn.execute("SELECT status, last_error FROM collection_jobs WHERE id = %s", (job_id,)).fetchone()
    assert original == ("failed", "cancelled_by_user")
    copied = conn.execute(
        "SELECT job_type, target_type, target_id, dedupe_key, priority, max_attempts, status, payload FROM collection_jobs WHERE id = %s",
        (new_id,),
    ).fetchone()
    assert copied == ("account_sync", "account", account_id, f"account_sync:{account_id}", 5, 3, "queued", {})
    # 新任务活跃期间再次重试旧任务 → 409（同去重键活跃冲突）
    conflict = client.post(f"/api/jobs/{job_id}/retry")
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "CONFLICT"

    # worker 认领 → 记录成功尝试；再次重试已成功任务 → 409
    claimed = queue.claim_next(conn)
    assert claimed is not None and claimed.id == new_id and claimed.attempts == 1
    assert client.post(f"/api/jobs/{new_id}/cancel").status_code == 409  # running 不可取消
    assert client.post(f"/api/jobs/{new_id}/cancel").json()["error"]["code"] == "JOB_RUNNING"
    queue.complete(conn, claimed, items_count=9, adapter="fake-collector", http_status=200, duration_ms=123, request_info={"note": "ok"})
    attempts = client.get(f"/api/jobs/{new_id}/attempts").json()
    assert attempts["total"] == 1 and attempts["job_id"] == new_id
    ok_attempt = attempts["items"][0]
    assert ok_attempt["attempt_no"] == 1 and ok_attempt["ok"] is True and ok_attempt["items_count"] == 9
    assert ok_attempt["adapter"] == "fake-collector" and ok_attempt["http_status"] == 200 and ok_attempt["duration_ms"] == 123
    assert ok_attempt["request_info"] == {"note": "ok"} and ok_attempt["error"] is None and ok_attempt["created_at"]
    retry_success = client.post(f"/api/jobs/{new_id}/retry")
    assert retry_success.status_code == 409 and retry_success.json()["error"]["code"] == "CONFLICT"

    # 失败任务：记录失败尝试（可重试耗尽进入 dead），attempts 可见失败原因；重试生成新尝试
    fail_job = _insert_job(conn, "work_detail", "work", _insert_work(conn, account_id, "rw1"), dedupe_key=None)
    claimed2 = queue.claim_next(conn)
    assert claimed2 is not None and claimed2.id == fail_job
    final_status = queue.fail(conn, claimed2, error="UPSTREAM_RISK_CONTROL: risk", retryable=True, http_status=502, duration_ms=50)
    assert final_status == "queued"
    # 退避中不可立刻重试（active queued）→ 409
    assert client.post(f"/api/jobs/{fail_job}/retry").status_code == 409
    conn.execute("UPDATE collection_jobs SET status = 'dead', scheduled_for = NULL WHERE id = %s", (fail_job,))
    failed_attempts = client.get(f"/api/jobs/{fail_job}/attempts").json()
    assert failed_attempts["total"] == 1
    failed_attempt = failed_attempts["items"][0]
    assert failed_attempt["ok"] is False and "UPSTREAM_RISK_CONTROL" in failed_attempt["error"]
    assert failed_attempt["http_status"] == 502 and failed_attempt["items_count"] is None
    retry_dead = client.post(f"/api/jobs/{fail_job}/retry")
    assert retry_dead.status_code == 201 and retry_dead.json()["job_id"] != fail_job

    # 非法/不存在 ID
    assert client.post(f"/api/jobs/{uuid.uuid4()}/retry").status_code == 404
    assert client.post(f"/api/jobs/{uuid.uuid4()}/cancel").status_code == 404
    assert client.get(f"/api/jobs/{uuid.uuid4()}/attempts").status_code == 404
    assert client.get("/api/jobs/not-a-uuid/attempts").status_code == 404
    assert client.post("/api/jobs/not-a-uuid/retry").status_code == 404


# --------------------------------------------------------------------------- 手动触发：目标校验与各类能力


def test_manual_job_trigger_validation_and_all_target_types(conn, test_dsn):
    client = _client(test_dsn)
    active_id = _insert_account(conn, "trig_active")
    paused_id = _insert_account(conn, "trig_paused", status="paused")
    dropped_id = _insert_account(conn, "trig_dropped", role="dropped")
    work_id = _insert_work(conn, active_id, "trig_w1")
    now = datetime.now(timezone.utc)

    # 账号目标
    resp = client.post("/api/jobs", json={"job_type": "work_discover", "target_id": active_id})
    assert resp.status_code == 201, resp.text
    job = conn.execute("SELECT job_type, target_type, target_id, priority, status, payload FROM collection_jobs WHERE id = %s", (resp.json()["job_id"],)).fetchone()
    assert job == ("work_discover", "account", active_id, 5, "queued", {})
    # 作品目标
    detail = client.post("/api/jobs", json={"job_type": "work_detail", "target_id": work_id})
    assert detail.status_code == 201
    # 转写任务带 force 参数
    transcript = client.post("/api/jobs", json={"job_type": "work_transcript", "target_id": work_id, "payload": {"force": True}})
    assert transcript.status_code == 201
    assert conn.execute("SELECT payload FROM collection_jobs WHERE id = %s", (transcript.json()["job_id"],)).fetchone()[0] == {"force": True}

    # 热榜快照：当前槽位固化进 payload；重复触发同槽位去重 200
    hot = client.post("/api/jobs", json={"job_type": "hot_snapshot", "target_id": "trending"})
    assert hot.status_code == 201, hot.text
    hot_row = conn.execute("SELECT target_type, target_id, payload, priority FROM collection_jobs WHERE id = %s", (hot.json()["job_id"],)).fetchone()
    slot = floor_slot(now)
    assert hot_row[0] == "hot_board" and hot_row[1] == "trending" and hot_row[2]["snapshot_at"] == slot.isoformat() and hot_row[3] == 3
    hot_dup = client.post("/api/jobs", json={"job_type": "hot_snapshot", "target_id": "trending"})
    assert hot_dup.status_code == 200 and hot_dup.json()["job_id"] == hot.json()["job_id"]
    assert client.post("/api/jobs", json={"job_type": "hot_snapshot", "target_id": "not-a-board"}).status_code == 400

    # all 目标能力
    backfill = client.post("/api/jobs", json={"job_type": "hot_backfill"})
    assert backfill.status_code == 201
    # 若同时段已有 hot_backfill:trending:recent 活跃任务，去重返回 200；两种都允许，只要 payload 正确
    backfill_row = conn.execute(
        "SELECT target_type, target_id, payload FROM collection_jobs WHERE job_type = 'hot_backfill' ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    assert backfill_row == ("all", "*", {"board_type": "trending"})
    metrics = client.post("/api/jobs", json={"job_type": "metrics_recompute"})
    assert metrics.status_code in (201, 200)
    if metrics.status_code == 200:
        # 200 仅在已有同键活跃任务时出现：清理后重试确认新任务 payload/target
        conn.execute("DELETE FROM collection_jobs WHERE job_type IN ('metrics_recompute', 'group_recompute', 'hot_words_compute')")
        metrics = client.post("/api/jobs", json={"job_type": "metrics_recompute"})
    assert metrics.status_code == 201
    assert conn.execute("SELECT target_type, target_id, payload FROM collection_jobs WHERE id = %s", (metrics.json()["job_id"],)).fetchone() == ("all", "*", {})
    group = client.post("/api/jobs", json={"job_type": "group_recompute"})
    assert group.status_code == 201

    # 热词计算：缺省上一完整周；可指定周；未来周/非法周 400
    words = client.post("/api/jobs", json={"job_type": "hot_words_compute"})
    assert words.status_code in (201, 200)
    expected_week = (current_week_start(now) - timedelta(days=7)).isoformat()
    if words.status_code == 200:
        words_payload = conn.execute("SELECT payload FROM collection_jobs WHERE id = %s", (words.json()["job_id"],)).fetchone()[0]
        assert words_payload["stat_week"] == expected_week
    else:
        row = conn.execute("SELECT payload, dedupe_key FROM collection_jobs WHERE id = %s", (words.json()["job_id"],)).fetchone()
        assert row[0]["stat_week"] == expected_week and row[1] == f"hot_words:all:{expected_week}"
    future = (current_week_start(now) + timedelta(days=7)).isoformat()
    assert client.post("/api/jobs", json={"job_type": "hot_words_compute", "payload": {"stat_week": future}}).status_code == 400
    assert client.post("/api/jobs", json={"job_type": "hot_words_compute", "payload": {"stat_week": "2026-13-99"}}).status_code == 400
    specified = client.post("/api/jobs", json={"job_type": "hot_words_compute", "payload": {"stat_week": "2026-12-07"}})
    assert specified.status_code == 201
    assert conn.execute("SELECT payload FROM collection_jobs WHERE id = %s", (specified.json()["job_id"],)).fetchone()[0] == {"stat_week": "2026-12-07"}

    # 校验错误
    not_allowed = client.post("/api/jobs", json={"job_type": "comment_sync", "target_id": work_id})
    assert not_allowed.status_code == 400 and not_allowed.json()["error"]["code"] == "JOB_TYPE_NOT_ALLOWED"
    assert not_allowed.json()["error"]["details"]["allowed"]
    missing_target = client.post("/api/jobs", json={"job_type": "account_sync"})
    assert missing_target.status_code == 400
    assert client.post("/api/jobs", json={"job_type": "account_sync", "target_id": "bad-uuid"}).status_code == 400
    assert client.post("/api/jobs", json={"job_type": "work_snapshot", "target_id": "bad-uuid"}).status_code == 400
    assert client.post("/api/jobs", json={"job_type": "account_sync", "target_id": str(uuid.uuid4())}).status_code == 404
    assert client.post("/api/jobs", json={"job_type": "work_metrics", "target_id": str(uuid.uuid4())}).status_code == 404
    paused = client.post("/api/jobs", json={"job_type": "account_sync", "target_id": paused_id})
    assert paused.status_code == 409 and paused.json()["error"]["code"] == "ACCOUNT_NOT_ACTIVE"
    dropped = client.post("/api/jobs", json={"job_type": "account_sync", "target_id": dropped_id})
    assert dropped.status_code == 409 and dropped.json()["error"]["code"] == "CONFLICT"
    assert client.post("/api/jobs", json={}).status_code == 422
    assert client.post("/api/jobs", json={"job_type": ""}).status_code == 422
