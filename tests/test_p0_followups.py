"""P0 遗留项测试：P0-4 账号链接解析异步化、1.1.6 二级回复专项补采、P1-9 无 Redis 健康检查。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.accounts import service as accounts_service
from app.collectors.errors import CollectorError, CollectorRequestError
from app.collectors.models import CommentItem, Page
from app.comments import service as comment_service
from app.config import Settings
from app.jobs import queue
from app.jobs.handlers import PermanentJobError
from app.main import create_app

NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)
SEC_A = "MS4wLjABAAAA" + "a" * 40
SHORT_INPUT = "复制打开抖音，看看【测试账号】的主页 https://v.douyin.com/abc123/ 快来看吧"


def _client(test_dsn: str, **overrides) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING", **overrides)))


def _job(job_type: str, target_id: str, *, payload: dict | None = None, attempts: int = 1, max_attempts: int = 3) -> queue.JobRow:
    return queue.JobRow(
        id=str(uuid.uuid4()),
        job_type=job_type,
        target_type="all" if job_type == queue.JOB_ACCOUNT_RESOLVE else "work",
        target_id=target_id,
        dedupe_key=None,
        priority=queue.JOB_PRIORITIES[job_type],
        status="running",
        attempts=attempts,
        max_attempts=max_attempts,
        scheduled_for=None,
        started_at=NOW,
        finished_at=None,
        last_error=None,
        payload=payload or {},
        adapter=None,
    )


class _FakeResolveAdapter:
    name = "fake-resolve"

    def __init__(self, result=SEC_A, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.calls: list[str] = []

    def resolve_account_sec_uid(self, raw_input: str):
        self.calls.append(raw_input)
        if self.error is not None:
            raise self.error
        return self.result


class _FakeCommentAdapter:
    name = "fake-comments"

    def __init__(self, replies: dict | None = None, *, error: Exception | None = None) -> None:
        self.replies = replies or {}
        self.error = error
        self.main_calls: list = []
        self.reply_calls: list[tuple[str, str]] = []

    def fetch_comments(self, work_id, *, cursor=None, count=50):
        self.main_calls.append((work_id, cursor, count))
        return Page(items=[], next_cursor=None, has_more=False)

    def fetch_comment_replies(self, work_id, comment_id, *, cursor=None, count=20):
        self.reply_calls.append((work_id, comment_id))
        if self.error is not None:
            raise self.error
        return Page(items=self.replies.get(comment_id, []), next_cursor=None, has_more=False)


def _reply_item(cid: str, work_pid: str, parent: str, text: str) -> CommentItem:
    return CommentItem(
        platform="douyin",
        comment_id=cid,
        work_id=work_pid,
        text=text,
        parent_id=parent,
        author_name="回复网友",
        digg_count=5,
        reply_count=0,
        created_at=NOW,
    )


def _insert_account(conn, uid: str = "p0_acc", sec_uid: str | None = None) -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, status, build_status)
        VALUES ('douyin', %s, %s, 30000, 'benchmark', 'active', 'ready') RETURNING id::text
        """,
        (sec_uid or uid, f"账号-{uid}"),
    ).fetchone()
    return str(row[0])


def _insert_work(conn, account_id: str, pid: str = "p0_work") -> str:
    row = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, title, description, digg, comment_count,
                           comment_sync_status, comment_replies_gap, comment_replies_sync_status)
        VALUES ('douyin', %s, %s, '测试作品', '测试作品', 10000, 10, 'done', true, 'none')
        RETURNING id::text
        """,
        (pid, account_id),
    ).fetchone()
    return str(row[0])


def _insert_comment(conn, work_id: str, cid: str, content: str, *, reply_count: int = 0) -> str:
    row = conn.execute(
        """
        INSERT INTO comments (platform, platform_comment_id, work_id, parent_id, author_name, content, digg_count,
                              reply_count, publish_time, is_author_reply, source)
        VALUES ('douyin', %s, %s, NULL, '网友', %s, 100, %s, %s, false, 'collector') RETURNING id::text
        """,
        (cid, work_id, content, reply_count, NOW),
    ).fetchone()
    return str(row[0])


# --------------------------------------------------------------------------- P0-4 异步链接解析


def test_short_link_submit_returns_202_and_poll_pending(conn, test_dsn):
    client = _client(test_dsn)
    first = client.post("/api/accounts", json={"input": SHORT_INPUT})
    assert first.status_code == 202, first.text
    body = first.json()
    assert body["status"] == "resolving"
    assert body["account"] is None
    assert body["resolve_id"]
    assert body["job_id"]
    resolve_id = body["resolve_id"]

    # 相同输入重复提交：复用同一解析请求与任务（幂等）
    second = client.post("/api/accounts", json={"input": SHORT_INPUT})
    assert second.status_code == 202
    again = second.json()
    assert again["resolve_id"] == resolve_id
    assert again["job_id"] == body["job_id"]
    count = conn.execute("SELECT count(*) FROM account_resolve_requests").fetchone()[0]
    assert count == 1
    jobs = conn.execute(
        "SELECT job_type, target_type, dedupe_key, payload->>'resolve_id' FROM collection_jobs WHERE job_type = 'account_resolve'"
    ).fetchall()
    assert len(jobs) == 1
    assert jobs[0] == ("account_resolve", "all", f"account_resolve:{resolve_id}", resolve_id)

    polled = client.get(f"/api/accounts/resolves/{resolve_id}")
    assert polled.status_code == 200
    p = polled.json()
    assert p["status"] == "pending"
    assert p["resolve_id"] == resolve_id
    assert p["account"] is None

    assert client.get("/api/accounts/resolves/not-a-uuid").status_code == 404
    assert client.get(f"/api/accounts/resolves/{uuid.uuid4()}").status_code == 404


def test_run_account_resolve_creates_account_and_is_idempotent(conn, test_dsn):
    client = _client(test_dsn)
    submitted = client.post("/api/accounts", json={"input": SHORT_INPUT, "note": "异步解析账号"}).json()
    resolve_id = submitted["resolve_id"]
    adapter = _FakeResolveAdapter()

    result = accounts_service.run_account_resolve(
        conn,
        _job(queue.JOB_ACCOUNT_RESOLVE, "*", payload={"resolve_id": resolve_id}),
        adapter=adapter,
        now=NOW,
    )
    assert adapter.calls and "v.douyin.com/abc123" in adapter.calls[0]
    info = result.request_info or {}
    assert info["resolve_id"] == resolve_id
    assert info["created"] is True
    assert info["job_id"]
    account_id = info["account_id"]

    row = conn.execute(
        "SELECT status, sec_uid, account_id::text, account_created, result_job_id::text, error_code, finished_at "
        "FROM account_resolve_requests WHERE id = %s",
        (resolve_id,),
    ).fetchone()
    assert row[0] == "succeeded"
    assert row[1] == SEC_A
    assert row[2] == account_id
    assert row[3] is True
    assert row[4] == info["job_id"]
    assert row[5] is None and row[6] is not None

    acc = conn.execute(
        "SELECT platform, platform_uid, role, build_status, note FROM accounts WHERE id = %s", (account_id,)
    ).fetchone()
    assert acc == ("douyin", SEC_A, "benchmark", "pending", "异步解析账号")
    sync_jobs = conn.execute(
        "SELECT id::text FROM collection_jobs WHERE job_type = 'account_sync' AND target_id = %s", (account_id,)
    ).fetchall()
    assert len(sync_jobs) == 1

    polled = client.get(f"/api/accounts/resolves/{resolve_id}").json()
    assert polled["status"] == "succeeded"
    assert polled["account"]["id"] == account_id
    assert polled["created"] is True

    # 重复执行同一任务：幂等返回，不重复建账号/任务
    again = accounts_service.run_account_resolve(
        conn,
        _job(queue.JOB_ACCOUNT_RESOLVE, "*", payload={"resolve_id": resolve_id}),
        adapter=adapter,
        now=NOW,
    )
    assert (again.request_info or {}).get("idempotent") is True
    assert conn.execute("SELECT count(*) FROM accounts").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM collection_jobs WHERE job_type = 'account_sync'").fetchone()[0] == 1


def test_resolve_retryable_failure_then_exhausted_marks_failed(conn):
    req = accounts_service.submit_account_input(conn, SHORT_INPUT, now=NOW)
    resolve_id = req["resolve_id"]
    err = CollectorRequestError("risk control", status=503, upstream_code="IDENTITY_POOL_EXHAUSTED", retryable=True)

    # 仍有重试次数：请求回到 pending，异常向上抛出交给 Worker 重试
    with pytest.raises(CollectorError):
        accounts_service.run_account_resolve(
            conn,
            _job(queue.JOB_ACCOUNT_RESOLVE, "*", payload={"resolve_id": resolve_id}, attempts=1, max_attempts=3),
            adapter=_FakeResolveAdapter(error=err),
            now=NOW,
        )
    row = conn.execute(
        "SELECT status, error_code, error_message FROM account_resolve_requests WHERE id = %s", (resolve_id,)
    ).fetchone()
    assert row[0] == "pending"
    assert "IDENTITY_POOL_EXHAUSTED" in row[2]

    # 重试耗尽：标记 failed，不会遗留无限 pending
    with pytest.raises(CollectorError):
        accounts_service.run_account_resolve(
            conn,
            _job(queue.JOB_ACCOUNT_RESOLVE, "*", payload={"resolve_id": resolve_id}, attempts=3, max_attempts=3),
            adapter=_FakeResolveAdapter(error=err),
            now=NOW,
        )
    row = conn.execute(
        "SELECT status, error_code, finished_at FROM account_resolve_requests WHERE id = %s", (resolve_id,)
    ).fetchone()
    assert row[0] == "failed"
    assert row[1] == "IDENTITY_POOL_EXHAUSTED"
    assert row[2] is not None


def test_resolve_invalid_result_and_unsupported_adapter_mark_failed(conn):
    submitted = accounts_service.submit_account_input(conn, SHORT_INPUT, now=NOW)
    rid = submitted["resolve_id"]
    with pytest.raises(PermanentJobError):
        accounts_service.run_account_resolve(
            conn,
            _job(queue.JOB_ACCOUNT_RESOLVE, "*", payload={"resolve_id": rid}),
            adapter=_FakeResolveAdapter(result="not-a-sec-uid"),
            now=NOW,
        )
    row = conn.execute(
        "SELECT status, error_code FROM account_resolve_requests WHERE id = %s", (rid,)
    ).fetchone()
    assert row == ("failed", "ACCOUNT_RESOLVE_FAILED")

    # 适配器不支持 resolve：失败原因为 UNSUPPORTED，不创建账号
    other = accounts_service.submit_account_input(conn, "https://v.douyin.com/zzz999/", now=NOW)
    class _NoResolver:
        name = "no-resolver"

    with pytest.raises(PermanentJobError):
        accounts_service.run_account_resolve(
            conn,
            _job(queue.JOB_ACCOUNT_RESOLVE, "*", payload={"resolve_id": other["resolve_id"]}),
            adapter=_NoResolver(),
            now=NOW,
        )
    row = conn.execute(
        "SELECT status, error_code FROM account_resolve_requests WHERE id = %s", (other["resolve_id"],)
    ).fetchone()
    assert row == ("failed", "ACCOUNT_RESOLVE_UNSUPPORTED")
    assert conn.execute("SELECT count(*) FROM accounts").fetchone()[0] == 0


def test_direct_profile_url_still_returns_201_synchronously(conn, test_dsn):
    client = _client(test_dsn)
    resp = client.post("/api/accounts", json={"input": f"https://www.douyin.com/user/{SEC_A}"})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "resolved"
    assert body["created"] is True
    assert body["account"]["sec_uid"] == SEC_A


# --------------------------------------------------------------------------- 1.1.6 二级回复专项


def test_comment_replies_sync_api_enqueues_and_dedupes(conn, test_dsn):
    account_id = _insert_account(conn, "p0_reply_acc")
    work_id = _insert_work(conn, account_id, "p0_reply_w")
    _insert_comment(conn, work_id, "c1", "求链接", reply_count=2)
    client = _client(test_dsn)

    first = client.post(f"/api/works/{work_id}/comments/replies/sync")
    assert first.status_code == 202, first.text
    body = first.json()
    assert body["already_running"] is False
    assert body["status"] == "pending"
    assert body["job_id"]
    row = conn.execute(
        "SELECT job_type, dedupe_key, priority FROM collection_jobs WHERE id = %s", (body["job_id"],)
    ).fetchone()
    assert row == ("comment_replies_sync", f"comment_replies_sync:{work_id}", 6)
    status = client.get(f"/api/works/{work_id}/comments/status").json()
    assert status["replies_gap"] is True
    assert status["replies_sync_status"] == "pending"

    second = client.post(f"/api/works/{work_id}/comments/replies/sync").json()
    assert second["already_running"] is True
    assert second["job_id"] is None
    assert conn.execute(
        "SELECT count(*) FROM collection_jobs WHERE job_type = 'comment_replies_sync'"
    ).fetchone()[0] == 1

    assert client.post(f"/api/works/{uuid.uuid4()}/comments/replies/sync").status_code == 404


def test_comment_replies_sync_collects_replies_without_refetching_main(conn, test_dsn):
    account_id = _insert_account(conn, "p0_reply_ok_acc", sec_uid=SEC_A)
    work_id = _insert_work(conn, account_id, "p0_reply_ok_w")
    c1 = _insert_comment(conn, work_id, "c1", "求链接", reply_count=2)
    c2 = _insert_comment(conn, work_id, "c2", "无回复的主评论", reply_count=0)
    adapter = _FakeCommentAdapter(
        replies={
            "c1": [
                _reply_item("r1", "p0_reply_ok_w", "c1", "同求链接"),
                _reply_item("r2", "p0_reply_ok_w", "c1", "作者置顶有"),
            ],
            "c2": [_reply_item("r3", "p0_reply_ok_w", "c2", "不该请求的回复")],
        }
    )
    result = comment_service.run_comment_replies_sync(
        conn,
        _job(queue.JOB_COMMENT_REPLIES_SYNC, work_id),
        adapter=adapter,
        settings=Settings(comment_replies_enabled=True, comment_reply_limit=20),
        now=NOW,
    )
    # 只针对 reply_count>0 且未采满的主评论请求回复；不重拉主评论
    assert adapter.main_calls == []
    assert adapter.reply_calls == [("p0_reply_ok_w", "c1")]
    assert result.items_count == 2
    assert (result.request_info or {})["comment_replies_sync"]["replies_collected"] == 2

    rows = conn.execute(
        "SELECT platform_comment_id, parent_id, is_author_reply FROM comments WHERE work_id = %s AND parent_id IS NOT NULL ORDER BY platform_comment_id",
        (work_id,),
    ).fetchall()
    assert [(r[0], r[1], r[2]) for r in rows] == [("r1", "c1", False), ("r2", "c1", False)]
    assert conn.execute("SELECT count(*) FROM comments WHERE work_id = %s AND parent_id IS NULL", (work_id,)).fetchone()[0] == 2
    status = comment_service.get_comment_status(conn, work_id)
    assert status["replies_sync_status"] == "done"
    assert status["replies_gap"] is False
    assert status["collected_replies"] == 2
    assert status["replies_synced_at"] == NOW
    assert status["replies_sync_error"] is None
    assert isinstance(c1, str) and isinstance(c2, str)


def test_comment_replies_sync_keeps_gap_and_failure_state_when_endpoint_unavailable(conn):
    account_id = _insert_account(conn, "p0_reply_fail_acc")
    work_id = _insert_work(conn, account_id, "p0_reply_fail_w")
    _insert_comment(conn, work_id, "c1", "求链接", reply_count=1)
    err = CollectorRequestError("IDENTITY_POOL_EXHAUSTED", status=503, upstream_code="IDENTITY_POOL_EXHAUSTED", retryable=False)
    comment_service.enqueue_comment_replies_sync(conn, work_id, now=NOW)

    with pytest.raises(CollectorRequestError):
        comment_service.run_comment_replies_sync(
            conn,
            _job(queue.JOB_COMMENT_REPLIES_SYNC, work_id),
            adapter=_FakeCommentAdapter(error=err),
            settings=Settings(comment_replies_enabled=True, comment_reply_limit=20),
            now=NOW,
        )
    status = comment_service.get_comment_status(conn, work_id)
    assert status["replies_sync_status"] == "failed"
    assert "IDENTITY_POOL_EXHAUSTED" in status["replies_sync_error"]
    assert status["replies_gap"] is True
    assert status["collected_replies"] == 0

    # 回复被配置关闭时也明确 failed，不伪造回复
    with pytest.raises(PermanentJobError):
        comment_service.run_comment_replies_sync(
            conn,
            _job(queue.JOB_COMMENT_REPLIES_SYNC, work_id),
            adapter=_FakeCommentAdapter(),
            settings=Settings(comment_replies_enabled=False, comment_reply_limit=20),
            now=NOW,
        )
    status = comment_service.get_comment_status(conn, work_id)
    assert status["replies_sync_status"] == "failed"
    assert "comment_replies_disabled" in status["replies_sync_error"]


def test_comment_replies_sync_retryable_error_returns_pending(conn):
    account_id = _insert_account(conn, "p0_reply_retry_acc")
    work_id = _insert_work(conn, account_id, "p0_reply_retry_w")
    _insert_comment(conn, work_id, "c1", "求链接", reply_count=1)
    err = CollectorRequestError("risk control", status=502, upstream_code="UPSTREAM_RISK_CONTROL", retryable=True)
    with pytest.raises(CollectorRequestError):
        comment_service.run_comment_replies_sync(
            conn,
            _job(queue.JOB_COMMENT_REPLIES_SYNC, work_id, attempts=1, max_attempts=3),
            adapter=_FakeCommentAdapter(error=err),
            settings=Settings(comment_replies_enabled=True, comment_reply_limit=20),
            now=NOW,
        )
    status = comment_service.get_comment_status(conn, work_id)
    assert status["replies_sync_status"] == "pending"
    assert status["replies_gap"] is True


def test_comment_replies_sync_empty_result_marks_gap(conn):
    account_id = _insert_account(conn, "p0_reply_empty_acc")
    work_id = _insert_work(conn, account_id, "p0_reply_empty_w")
    _insert_comment(conn, work_id, "c1", "求链接", reply_count=1)
    result = comment_service.run_comment_replies_sync(
        conn,
        _job(queue.JOB_COMMENT_REPLIES_SYNC, work_id),
        adapter=_FakeCommentAdapter(replies={}),
        settings=Settings(comment_replies_enabled=True, comment_reply_limit=20),
        now=NOW,
    )
    assert result.items_count == 0
    assert (result.request_info or {})["comment_replies_sync"]["reply_gap"] is True
    status = comment_service.get_comment_status(conn, work_id)
    assert status["replies_sync_status"] == "done"
    assert status["replies_gap"] is True


def test_worker_terminal_failure_reconciles_reply_sync_and_account_resolve(conn, test_dsn):
    """Worker 因账号熔断/不可重试直接结束任务时，业务表不能停留在 pending。"""
    from app.jobs.handlers import HandlerRegistry
    from app.jobs.worker import Worker

    account_id = _insert_account(conn, "p0_worker_acc")
    work_id = _insert_work(conn, account_id, "p0_worker_w")
    _insert_comment(conn, work_id, "c1", "求链接", reply_count=1)
    comment_service.enqueue_comment_replies_sync(conn, work_id, now=NOW)
    resolve = accounts_service.submit_account_input(conn, SHORT_INPUT, now=NOW)

    # 1) account_resolve（优先级 5，先被认领）：身份池熔断信号 → job failed + resolve failed
    def _raise_login_invalid(job):
        raise CollectorRequestError("pool exhausted", status=503, upstream_code="IDENTITY_POOL_EXHAUSTED", retryable=True)

    registry = HandlerRegistry()
    registry.register(queue.JOB_COMMENT_REPLIES_SYNC, _raise_login_invalid)
    registry.register(queue.JOB_ACCOUNT_RESOLVE, _raise_login_invalid)
    worker = Worker(database_url=test_dsn, handlers=registry, poll_interval=0.05)
    worker.run_once(now=NOW)
    row = conn.execute(
        "SELECT status, error_message FROM account_resolve_requests WHERE id = %s", (resolve["resolve_id"],)
    ).fetchone()
    assert row[0] == "failed"
    assert "IDENTITY_POOL_EXHAUSTED" in (row[1] or "")

    # 2) comment_replies_sync：同样事件下 job failed + work replies_sync failed + 账号熔断
    worker.run_once(now=NOW)
    status = comment_service.get_comment_status(conn, work_id)
    assert status["replies_sync_status"] == "failed"
    assert "IDENTITY_POOL_EXHAUSTED" in status["replies_sync_error"]
    assert status["replies_gap"] is True
    assert conn.execute("SELECT status FROM collection_jobs WHERE job_type = 'comment_replies_sync'").fetchone()[0] == "failed"
    assert conn.execute("SELECT status FROM accounts WHERE id = %s", (account_id,)).fetchone()[0] == "login_required"


# --------------------------------------------------------------------------- 注册/队列一致性


def test_new_job_types_registered_and_valid():
    from app.jobs.handlers import HandlerRegistry, register_default_handlers

    registry = HandlerRegistry()
    register_default_handlers(registry)
    assert "account_resolve" in registry
    assert "comment_replies_sync" in registry
    assert queue.JOB_TARGET_TYPES["account_resolve"] == "all"
    assert queue.JOB_TARGET_TYPES["comment_replies_sync"] == "work"
    assert queue.JOB_ACCOUNT_RESOLVE in queue.JOB_PRIORITIES
    assert queue.JOB_COMMENT_REPLIES_SYNC in queue.JOB_PRIORITIES