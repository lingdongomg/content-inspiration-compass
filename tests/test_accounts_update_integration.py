"""T2-F2 角色、状态与备注集成测试（PostgreSQL tracklens_test + FastAPI TestClient）。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.accounts import service as accounts_service
from app.accounts.service import AccountNotFoundError, AccountStateError
from app.config import Settings
from app.jobs import queue
from app.jobs.handlers import PermanentJobError
from app.jobs.scheduler import (
    enqueue_account_sync_tick,
    enqueue_work_discover_tick,
    enqueue_work_snapshot_tick,
)
from app.main import create_app

T0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)


def _insert_account(
    conn,
    uid: str,
    *,
    role: str = "benchmark",
    status: str = "active",
    build_status: str = "ready",
) -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, role, status, build_status)
        VALUES ('douyin', %s, %s, %s, %s, %s) RETURNING id::text
        """,
        (uid, f"账号-{uid}", role, status, build_status),
    ).fetchone()
    return str(row[0])


def _insert_work(conn, account_id: str, platform_work_id: str, *, first_seen: datetime | None = None) -> str:
    row = conn.execute(
        "INSERT INTO works (platform, platform_work_id, account_id, first_seen_at) VALUES ('douyin', %s, %s, %s) RETURNING id::text",
        (platform_work_id, account_id, first_seen or (T0 - timedelta(hours=2))),
    ).fetchone()
    return str(row[0])


def _enqueue_account_job(conn, account_id: str, trigger: str = "onboarding") -> str | None:
    return queue.enqueue(
        conn,
        job_type="account_sync",
        target_type="account",
        target_id=account_id,
        dedupe_key=f"account_sync:{account_id}",
        priority=5,
        payload={"trigger": trigger},
        now=T0,
    )


def _enqueue_work_snapshot_job(conn, work_id: str) -> str | None:
    return queue.enqueue(
        conn,
        job_type="work_snapshot",
        target_type="work",
        target_id=work_id,
        dedupe_key=f"work_snapshot:{work_id}",
        priority=7,
        now=T0,
    )


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


# --------------------------------------------------------------------------- me 绑定


def test_me_binding_single_me_and_auto_demotion(conn):
    account_a = _insert_account(conn, "sec_me_a")
    account_b = _insert_account(conn, "sec_me_b")

    initial = accounts_service.me_binding(conn)
    assert initial["me_account_id"] is None and initial["hint"]

    first = accounts_service.update_account(conn, account_a, role="me", now=T0)
    assert first["account"]["role"] == "me"
    assert first["previous_me_account_id"] is None
    assert first["me_account_id"] == account_a and first["hint"] is None

    second = accounts_service.update_account(conn, account_b, role="me", now=T0)
    assert second["account"]["role"] == "me"
    assert second["previous_me_account_id"] == account_a
    assert second["me_account_id"] == account_b and second["hint"] is None
    assert accounts_service.get_account_detail(conn, account_a)["role"] == "benchmark"
    assert conn.execute("SELECT count(*) FROM accounts WHERE role = 'me'").fetchone()[0] == 1

    # 当前 me 改回普通角色 → 允许，无 me 时给出提示
    third = accounts_service.update_account(conn, account_b, role="benchmark", now=T0)
    assert third["me_account_id"] is None and third["hint"]
    assert conn.execute("SELECT count(*) FROM accounts WHERE role = 'me'").fetchone()[0] == 0


# --------------------------------------------------------------------------- dropped


def test_drop_role_cancels_queued_jobs_keeps_history_and_ticks_skip(conn):
    account_id = _insert_account(conn, "sec_drop")
    work_id = _insert_work(conn, account_id, "w_drop")
    job_a = _enqueue_account_job(conn, account_id)
    job_w = _enqueue_work_snapshot_job(conn, work_id)

    result = accounts_service.update_account(conn, account_id, role="dropped", now=T0)
    assert result["account"]["role"] == "dropped"
    assert result["previous_me_account_id"] is None

    for job_id, prefix in ((job_a, "account_dropped:"), (job_w, "account_dropped:")):
        job = queue.get_job(conn, job_id)
        assert job.status == "failed" and job.attempts == 0
        assert job.last_error is not None and job.last_error.startswith(prefix)
        assert job.finished_at == T0
        assert conn.execute("SELECT count(*) FROM collection_attempts WHERE job_id = %s", (job_id,)).fetchone()[0] == 0

    # 历史可查：账号详情与作品仍在
    detail = accounts_service.get_account_detail(conn, account_id)
    assert detail is not None and detail["role"] == "dropped"
    assert len(detail["recent_works"]) == 1 and detail["recent_works"][0]["work_id"] == "w_drop"

    # 调度层不再为该账号（及其作品）生成任务
    assert enqueue_account_sync_tick(conn, now=T0) == []
    assert enqueue_work_discover_tick(conn, now=T0) == []
    assert enqueue_work_snapshot_tick(conn, now=T0) == []

    # 改回其它角色 → 重新纳入调度（作品仍到期）
    restored = accounts_service.update_account(conn, account_id, role="benchmark", now=T0)
    assert restored["account"]["role"] == "benchmark"
    sync_jobs = enqueue_account_sync_tick(conn, now=T0)
    snapshot_jobs = enqueue_work_snapshot_tick(conn, now=T0)
    assert len(sync_jobs) == 1 and queue.get_job(conn, sync_jobs[0]).target_id == account_id
    assert len(snapshot_jobs) == 1 and queue.get_job(conn, snapshot_jobs[0]).target_id == work_id


# --------------------------------------------------------------------------- paused / active


def test_pause_cancels_queued_jobs_skips_ticks_and_resume_restores(conn):
    account_id = _insert_account(conn, "sec_pause")
    work_id = _insert_work(conn, account_id, "w_pause")
    job_a = _enqueue_account_job(conn, account_id)
    job_w = _enqueue_work_snapshot_job(conn, work_id)

    result = accounts_service.update_account(conn, account_id, status="paused", now=T0)
    assert result["account"]["status"] == "paused"

    for job_id in (job_a, job_w):
        job = queue.get_job(conn, job_id)
        assert job.status == "failed" and job.attempts == 0
        assert job.last_error is not None and job.last_error.startswith("account_paused:")

    assert enqueue_account_sync_tick(conn, now=T0) == []
    assert enqueue_work_discover_tick(conn, now=T0) == []
    assert enqueue_work_snapshot_tick(conn, now=T0) == []

    # 幂等暂停不报错、不再重复取消
    again = accounts_service.update_account(conn, account_id, status="paused", now=T0)
    assert again["account"]["status"] == "paused"

    # 恢复 active
    resumed = accounts_service.update_account(conn, account_id, status="active", now=T0)
    assert resumed["account"]["status"] == "active"
    assert len(enqueue_account_sync_tick(conn, now=T0)) == 1
    assert len(enqueue_work_discover_tick(conn, now=T0)) == 1
    assert len(enqueue_work_snapshot_tick(conn, now=T0)) == 1

    # 幂等 active
    again_active = accounts_service.update_account(conn, account_id, status="active", now=T0)
    assert again_active["account"]["status"] == "active"


def test_status_transition_rules_reject_abnormal_and_dropped(conn):
    login_acc = _insert_account(conn, "sec_login", status="login_required")
    error_acc = _insert_account(conn, "sec_error", status="error")
    dropped_acc = _insert_account(conn, "sec_dropped", role="dropped")
    active_acc = _insert_account(conn, "sec_active")

    for account_id in (login_acc, error_acc):
        with pytest.raises(AccountStateError):
            accounts_service.update_account(conn, account_id, status="paused")
        with pytest.raises(AccountStateError):
            accounts_service.update_account(conn, account_id, status="active")

    with pytest.raises(AccountStateError):
        accounts_service.update_account(conn, dropped_acc, status="paused")
    with pytest.raises(AccountStateError):
        accounts_service.update_account(conn, dropped_acc, status="active")

    # 组合：同时置 dropped + paused 被拒绝且事务回滚
    with pytest.raises(AccountStateError):
        accounts_service.update_account(conn, active_acc, role="dropped", status="paused")
    detail = accounts_service.get_account_detail(conn, active_acc)
    assert detail["role"] == "benchmark" and detail["status"] == "active"

    with pytest.raises(ValueError):
        accounts_service.update_account(conn, active_acc, status="login_required")
    with pytest.raises(ValueError):
        accounts_service.update_account(conn, active_acc, role="not-a-role")
    with pytest.raises(AccountNotFoundError):
        accounts_service.update_account(conn, str(uuid.uuid4()), note="x")


# --------------------------------------------------------------------------- note


def test_note_update_trim_clear_and_length(conn):
    account_id = _insert_account(conn, "sec_note")
    updated = accounts_service.update_account(conn, account_id, note="  备注内容  ", now=T0)
    assert updated["account"]["note"] == "备注内容"

    cleared_blank = accounts_service.update_account(conn, account_id, note="   ", now=T0)
    assert cleared_blank["account"]["note"] is None

    accounts_service.update_account(conn, account_id, note="再次填写", now=T0)
    cleared_null = accounts_service.update_account(conn, account_id, note=None, now=T0)
    assert cleared_null["account"]["note"] is None

    with pytest.raises(ValueError):
        accounts_service.update_account(conn, account_id, note="x" * 501)
    ok_long = accounts_service.update_account(conn, account_id, note="y" * 500, now=T0)
    assert ok_long["account"]["note"] == "y" * 500

    unchanged = accounts_service.update_account(conn, account_id, now=T0)  # 空更新：原样返回
    assert unchanged["account"]["note"] == "y" * 500


# --------------------------------------------------------------------------- 执行层防御


def test_run_account_sync_skips_paused_account(conn):
    class NoCallAdapter:
        name = "no-call"

        def __init__(self) -> None:
            self.called = False

        def fetch_profile(self, sec_uid: str):  # pragma: no cover - 不应被调用
            self.called = True
            raise AssertionError("paused account must not call collector")

        def fetch_works(self, sec_uid: str, *, cursor=None, count=20):  # pragma: no cover
            self.called = True
            raise AssertionError("paused account must not call collector")

    account_id = _insert_account(conn, "sec_paused_job", status="paused")
    _enqueue_account_job(conn, account_id)
    job = queue.claim_next(conn, now=T0)
    assert job is not None

    adapter = NoCallAdapter()
    with pytest.raises(PermanentJobError):
        accounts_service.run_account_sync(conn, job, adapter=adapter, now=T0)
    assert adapter.called is False


# --------------------------------------------------------------------------- API


def test_api_patch_account_me_binding_status_note_and_errors(conn, test_dsn):
    account_a = _insert_account(conn, "api_me_a")
    account_b = _insert_account(conn, "api_me_b", status="paused")
    account_c = _insert_account(conn, "api_me_c")
    account_login = _insert_account(conn, "api_login", status="login_required")
    account_sw = _insert_account(conn, "api_switch")
    work_c = _insert_work(conn, account_c, "api_w_c")
    client = _client(test_dsn)

    # me-binding：无 me 提示；路由顺序正确（不被 /{account_id} 吞掉）
    binding = client.get("/api/accounts/me-binding")
    assert binding.status_code == 200
    assert binding.json()["me_account_id"] is None and binding.json()["hint"]

    # 设 me → 返回 account 摘要与 me 信息
    res_a = client.patch(f"/api/accounts/{account_a}", json={"role": "me"})
    assert res_a.status_code == 200
    body_a = res_a.json()
    assert body_a["account"]["role"] == "me" and body_a["previous_me_account_id"] is None
    assert body_a["me_account_id"] == account_a and body_a["hint"] is None
    assert client.get("/api/accounts/me-binding").json() == {"me_account_id": account_a, "hint": None}

    # 给另一账号设 me → 旧 me 自动降为 benchmark
    res_b = client.patch(f"/api/accounts/{account_b}", json={"role": "me"})
    assert res_b.status_code == 200
    body_b = res_b.json()
    assert body_b["account"]["role"] == "me"
    assert body_b["previous_me_account_id"] == account_a and body_b["me_account_id"] == account_b
    assert client.get(f"/api/accounts/{account_a}").json()["role"] == "benchmark"

    # 备注：去空白、置 null 清空
    note_set = client.patch(f"/api/accounts/{account_b}", json={"note": "  头部但商单多  "})
    assert note_set.status_code == 200 and note_set.json()["account"]["note"] == "头部但商单多"
    note_clear = client.patch(f"/api/accounts/{account_b}", json={"note": None})
    assert note_clear.status_code == 200 and note_clear.json()["account"]["note"] is None

    # 空 body → 400；非法枚举 → 422；未知/非法 id → 404
    empty = client.patch(f"/api/accounts/{account_a}", json={})
    assert empty.status_code == 400 and empty.json()["error"]["code"] == "BAD_REQUEST"
    bad_role = client.patch(f"/api/accounts/{account_a}", json={"role": "boss"})
    assert bad_role.status_code == 422 and bad_role.json()["error"]["code"] == "VALIDATION_ERROR"
    bad_status = client.patch(f"/api/accounts/{account_a}", json={"status": "login_required"})
    assert bad_status.status_code == 422
    assert client.patch(f"/api/accounts/{uuid.uuid4()}", json={"role": "observe"}).status_code == 404
    assert client.patch("/api/accounts/not-a-uuid", json={"role": "observe"}).status_code == 404

    # 暂停/恢复
    pause = client.patch(f"/api/accounts/{account_sw}", json={"status": "paused"})
    assert pause.status_code == 200 and pause.json()["account"]["status"] == "paused"
    resume = client.patch(f"/api/accounts/{account_sw}", json={"status": "active"})
    assert resume.status_code == 200 and resume.json()["account"]["status"] == "active"

    # 异常态不能通过 PATCH 改状态（须走 /resume）
    for status_value in ("paused", "active"):
        resp = client.patch(f"/api/accounts/{account_login}", json={"status": status_value})
        assert resp.status_code == 409 and resp.json()["error"]["code"] == "CONFLICT"

    # dropped：取消排队任务、历史保留可查、不可 resume、不可改状态
    _enqueue_account_job(conn, account_c)
    work_job = _enqueue_work_snapshot_job(conn, work_c)
    drop = client.patch(f"/api/accounts/{account_c}", json={"role": "dropped"})
    assert drop.status_code == 200 and drop.json()["account"]["role"] == "dropped"
    assert queue.get_job(conn, work_job).status == "failed"
    detail_c = client.get(f"/api/accounts/{account_c}")
    assert detail_c.status_code == 200
    assert detail_c.json()["role"] == "dropped" and len(detail_c.json()["recent_works"]) == 1
    assert "已弃用" in client.get(f"/api/accounts/{account_c}/collect-status").json()["hint"]
    assert client.post(f"/api/accounts/{account_c}/resume").status_code == 409
    status_on_dropped = client.patch(f"/api/accounts/{account_c}", json={"status": "paused"})
    assert status_on_dropped.status_code == 409 and status_on_dropped.json()["error"]["code"] == "CONFLICT"
