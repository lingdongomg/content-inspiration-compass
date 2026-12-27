"""T1-F4 集成测试：登录失效/验证码熔断、账号隔离、恢复 API、凭据不泄漏（PostgreSQL tracklens_test）。"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.collectors import CollectorRequestError, DouyinAPIBackend
from app.collectors.http import UrllibJsonClient
from app.collectors.pacing import RateLimitedHttpClient, RateLimiter
from app.config import Settings
from app.jobs import queue
from app.jobs.handlers import HandlerRegistry, HandlerResult
from app.jobs.worker import Worker
from app.main import create_app
from tests.collector_fakes import FakeCollectorServer, douyin_envelope

T0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)


def _insert_account(conn, uid: str, *, role: str = "benchmark", status: str = "active") -> str:
    row = conn.execute(
        "INSERT INTO accounts (platform, platform_uid, nickname, role, status) VALUES ('douyin', %s, %s, %s, %s) RETURNING id::text",
        (uid, f"账号-{uid}", role, status),
    ).fetchone()
    return str(row[0])


def _insert_work(conn, account_id: str, platform_work_id: str = "w1") -> str:
    row = conn.execute(
        "INSERT INTO works (platform, platform_work_id, account_id, first_seen_at) VALUES ('douyin', %s, %s, %s) RETURNING id::text",
        (platform_work_id, account_id, T0),
    ).fetchone()
    return str(row[0])


def _account_status(conn, account_id: str) -> str:
    return str(conn.execute("SELECT status FROM accounts WHERE id = %s", (account_id,)).fetchone()[0])


def _attempts(conn, job_id: str):
    return conn.execute(
        "SELECT attempt_no, ok, error FROM collection_attempts WHERE job_id = %s ORDER BY attempt_no, id",
        (job_id,),
    ).fetchall()


def _client(test_dsn: str) -> TestClient:
    app = create_app(Settings(database_url=test_dsn, log_level="WARNING"))
    return TestClient(app)


def test_403_marks_account_login_required_isolates_other_accounts_and_resume(conn, test_dsn):
    account_a = _insert_account(conn, "sec_a")
    account_b = _insert_account(conn, "sec_b")
    work_a = _insert_work(conn, account_a)

    job_a = queue.enqueue(
        conn, job_type="account_sync", target_type="account", target_id=account_a,
        dedupe_key=f"account_sync:{account_a}", priority=1,
    )
    work_job_a = queue.enqueue(
        conn, job_type="work_snapshot", target_type="work", target_id=work_a,
        dedupe_key=f"work_snapshot:{work_a}", priority=7,
    )
    job_b = queue.enqueue(
        conn, job_type="account_sync", target_type="account", target_id=account_b,
        dedupe_key=f"account_sync:{account_b}", priority=2,
    )

    registry = HandlerRegistry()

    def account_sync(job):
        if job.target_id == account_a:
            raise CollectorRequestError("forbidden by platform", status=403, upstream_code=None, retryable=False)
        return HandlerResult(items_count=1)

    registry.register("account_sync", account_sync)
    registry.register("work_snapshot", lambda job: HandlerResult())

    worker = Worker(database_url=test_dsn, handlers=registry)

    # 第一次执行：命中账号 A 的 403
    assert worker.run_once(now=T0) is True
    assert _account_status(conn, account_a) == "login_required"
    assert _account_status(conn, account_b) == "active"

    a_job = queue.get_job(conn, job_a)
    assert a_job.status == "failed" and a_job.attempts == 1
    assert a_job.last_error.startswith("ACCOUNT_LOGIN_REQUIRED: ")
    rows_a = _attempts(conn, job_a)
    assert len(rows_a) == 1 and rows_a[0][1] is False
    assert rows_a[0][2].startswith("ACCOUNT_LOGIN_REQUIRED: ")

    # 账号 A 的其它排队任务被取消（未执行、无 attempt）
    cancelled_job = queue.get_job(conn, work_job_a)
    assert cancelled_job.status == "failed" and cancelled_job.attempts == 0
    assert cancelled_job.last_error.startswith("account_login_required: ")
    assert _attempts(conn, work_job_a) == []

    # 账号 B 的任务不受影响：仍排队，并在下一次执行成功
    b_job = queue.get_job(conn, job_b)
    assert b_job.status == "queued" and b_job.attempts == 0
    assert worker.run_once(now=T0.replace(second=1)) is True
    b_job = queue.get_job(conn, job_b)
    assert b_job.status == "succeeded" and _account_status(conn, account_b) == "active"

    # API：状态查询与恢复
    client = _client(test_dsn)
    status_resp = client.get(f"/api/accounts/{account_a}/collect-status")
    assert status_resp.status_code == 200
    body = status_resp.json()
    assert body["status"] == "login_required" and body["action_required"] is True
    assert "重新导入" in body["hint"]

    resumed = client.post(f"/api/accounts/{account_a}/resume")
    assert resumed.status_code == 200 and resumed.json() == {"account_id": account_a, "status": "active"}
    assert _account_status(conn, account_a) == "active"

    after = client.get(f"/api/accounts/{account_a}/collect-status").json()
    assert after["status"] == "active" and after["action_required"] is False and after["hint"] is None

    # 恢复后可以为 A 重新入队（此前失败的 dedupe_key 已释放）
    assert queue.enqueue(
        conn, job_type="account_sync", target_type="account", target_id=account_a,
        dedupe_key=f"account_sync:{account_a}", priority=1,
    ) is not None

    # 未知账号：404 错误信封（合法 uuid 与非法格式均 404）
    unknown = client.get(f"/api/accounts/{uuid.uuid4()}/collect-status")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "NOT_FOUND"
    malformed = client.post("/api/accounts/not-a-uuid/resume")
    assert malformed.status_code == 404 and malformed.json()["error"]["code"] == "NOT_FOUND"


def test_dropped_account_cannot_be_resumed_and_status_hint_explains(conn, test_dsn):
    dropped = _insert_account(conn, "sec_dropped", role="dropped")
    client = _client(test_dsn)

    status_resp = client.get(f"/api/accounts/{dropped}/collect-status")
    assert status_resp.status_code == 200
    data = status_resp.json()
    assert data["action_required"] is False
    assert "已弃用" in data["hint"]

    resp = client.post(f"/api/accounts/{dropped}/resume")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "CONFLICT"
    assert _account_status(conn, dropped) == "active"  # 未被修改


def test_captcha_message_also_triggers_login_required_with_terminal_failure(conn, test_dsn):
    account_a = _insert_account(conn, "sec_captcha")
    job_id = queue.enqueue(
        conn, job_type="account_sync", target_type="account", target_id=account_a,
        dedupe_key=f"account_sync:{account_a}", priority=5,
    )

    def failing(job):
        # 模拟采集器返回“验证码校验”类错误（即使上游标记可重试，也应触发登录态熔断）
        raise CollectorRequestError(
            "触发验证码校验，请稍后重试", status=400, upstream_code="INVALID_PARAM", retryable=True
        )

    registry = HandlerRegistry()
    registry.register("account_sync", failing)
    worker = Worker(database_url=test_dsn, handlers=registry)
    assert worker.run_once(now=T0) is True

    assert _account_status(conn, account_a) == "login_required"
    job = queue.get_job(conn, job_id)
    assert job.status == "failed" and job.attempts == 1
    assert job.last_error.startswith("ACCOUNT_LOGIN_REQUIRED: INVALID_PARAM: 触发验证码校验")
    rows = _attempts(conn, job_id)
    assert len(rows) == 1 and rows[0][1] is False and "触发验证码校验" in rows[0][2]


def test_collector_auth_error_fails_job_but_does_not_mark_account(conn, test_dsn):
    account_a = _insert_account(conn, "sec_collector_auth")
    job_id = queue.enqueue(
        conn, job_type="account_sync", target_type="account", target_id=account_a,
        dedupe_key=f"account_sync:{account_a}", priority=5,
    )

    def failing(job):
        raise CollectorRequestError("invalid api key", status=401, upstream_code="UNAUTHENTICATED", retryable=False)

    registry = HandlerRegistry()
    registry.register("account_sync", failing)
    worker = Worker(database_url=test_dsn, handlers=registry)
    assert worker.run_once(now=T0) is True

    assert _account_status(conn, account_a) == "active"  # 采集器 Key 问题不误伤账号
    job = queue.get_job(conn, job_id)
    assert job.status == "failed" and job.attempts == 1
    assert job.last_error.startswith("UNAUTHENTICATED: ")
    assert not job.last_error.startswith("ACCOUNT_LOGIN_REQUIRED")


def test_collector_api_key_never_appears_in_logs_or_database(conn, test_dsn, monkeypatch, caplog):
    secret = "dtk_test_secret_key_0123456789abcdef"
    monkeypatch.setenv("TEST_COLLECTOR_KEY", secret)

    responders = {
        "/api/v1/douyin/user": lambda req: (
            200,
            douyin_envelope(
                {
                    "uid": "sec_leak",
                    "sec_uid": "sec_leak",
                    "nickname": "账号-测试",
                    "unique_id": "m1",
                    "signature": None,
                    "verified": False,
                    "avatar": {"url": "https://cdn.example/a.jpg"},
                    "stats": {"follower_count": 1, "following_count": 0, "total_digg": 2, "content_count": 3},
                    "web_url": "https://www.douyin.com/user/sec_leak",
                }
            ),
        )
    }
    limiter = RateLimiter(min_interval_sec=0.01, max_interval_sec=0.02, capacity=10, refill_per_sec=100.0)
    paced_http = RateLimitedHttpClient(UrllibJsonClient(), limiter)

    with FakeCollectorServer(responders) as server:
        backend = DouyinAPIBackend(
            name="douyin_api", base_url=server.base_url, api_key_env="TEST_COLLECTOR_KEY", http=paced_http
        )

        def handler(job):
            profile = backend.fetch_profile("sec_leak")
            assert profile.sec_uid == "sec_leak"
            return HandlerResult(
                items_count=1,
                adapter=backend.name,
                http_status=200,
                request_info={"path": "/api/v1/douyin/user"},
            )

        account_a = _insert_account(conn, "sec_leak")
        job_id = queue.enqueue(
            conn, job_type="account_sync", target_type="account", target_id=account_a,
            dedupe_key=f"account_sync:{account_a}", priority=5,
        )
        registry = HandlerRegistry()
        registry.register("account_sync", handler)
        worker = Worker(database_url=test_dsn, handlers=registry)

        caplog.set_level(logging.DEBUG)
        assert worker.run_once(now=T0) is True
        assert server.requests[0].headers["authorization"] == f"Bearer {secret}"

    job = queue.get_job(conn, job_id)
    assert job.status == "succeeded" and job.adapter == "douyin_api"

    # 日志（含所有 logger 的原始记录属性）不含 API Key
    assert secret not in caplog.text
    for record in caplog.records:
        assert secret not in str(record.__dict__)

    # 数据库三张表（账户 / 任务 / 尝试记录）不含 API Key；request_info 只有路径
    for table in ("accounts", "collection_jobs", "collection_attempts"):
        rows = conn.execute(f"SELECT row_to_json(t)::text FROM {table} t").fetchall()
        assert all(secret not in row[0] for row in rows)
    request_info, error = conn.execute(
        "SELECT request_info::text, error FROM collection_attempts WHERE job_id = %s",
        (job_id,),
    ).fetchone()
    assert error is None and request_info == '{"path": "/api/v1/douyin/user"}'
