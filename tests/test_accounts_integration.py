"""T2-F1 账号添加与自动建档集成测试（PostgreSQL tracklens_test + FastAPI TestClient）。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import db
from app.accounts import service as accounts_service
from app.accounts.parsing import AccountInputError
from app.collectors import (
    AccountProfile,
    CollectorConfigError,
    CollectorTimeoutError,
    Page,
    WorkBrief,
    WorkDetail,
    WorkStats,
)
from app.config import Settings
from app.jobs import queue
from app.jobs.handlers import HandlerRegistry, HandlerResult, PermanentJobError
from app.jobs.scheduler import enqueue_account_sync_tick
from app.jobs.worker import Worker
from app.main import create_app
from app.works.repository import upsert_work_brief

T0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)
SEC_A = "MS4wLjABAAAA" + "a" * 40
SEC_B = "MS4wLjABAAAA" + "b" * 40
SEC_API = "MS4wLjABAAAA" + "c" * 40


def _profile(sec_uid: str = SEC_A, **overrides) -> AccountProfile:
    data = {
        "platform": "douyin",
        "sec_uid": sec_uid,
        "nickname": "测试账号",
        "unique_id": "dy_001",
        "signature": "简介文案",
        "verified": True,
        "avatar_url": "https://cdn.example/avatar.jpg",
        "follower_count": 68000,
        "following_count": 5,
        "total_likes": 310000,
        "works_count": 8,
        "web_url": f"https://www.douyin.com/user/{sec_uid}",
    }
    data.update(overrides)
    return AccountProfile(**data)


def _works() -> list[WorkBrief]:
    return [
        WorkBrief(
            platform="douyin",
            work_id="w_old",
            author_uid=SEC_A,
            author_nickname="测试账号",
            title="旧作品",
            description="d1",
            tags=("标签A",),
            duration_ms=41234,
            cover_url="https://cdn.example/c1.jpg",
            web_url="https://www.douyin.com/video/w_old",
            created_at=datetime(2026, 12, 20, tzinfo=timezone.utc),
            kind="video",
            stats=WorkStats(digg=10, comment=2, collect=1, share=1, play=None),
        ),
        WorkBrief(
            platform="douyin",
            work_id="w_new",
            author_uid=SEC_A,
            author_nickname="测试账号",
            title="新作品",
            description="d2",
            tags=("标签B", "标签C"),
            duration_ms=None,
            cover_url="https://cdn.example/c2.jpg",
            web_url="https://www.douyin.com/video/w_new",
            created_at=datetime(2026, 12, 25, tzinfo=timezone.utc),
            kind="image_album",
            stats=WorkStats(digg=120, comment=30, collect=9, share=4, play=None),
        ),
    ]


class FakeAdapter:
    name = "fake-douyin"

    def __init__(
        self,
        *,
        profile: AccountProfile | None = None,
        works: list[WorkBrief] | None = None,
        error: Exception | None = None,
        resolve_result: str | None = None,
        resolve_error: Exception | None = None,
    ) -> None:
        self.profile = profile or _profile()
        self.works = works if works is not None else _works()
        self.error = error
        self.resolve_result = resolve_result
        self.resolve_error = resolve_error
        self.resolve_calls: list[str] = []

    def fetch_profile(self, sec_uid: str) -> AccountProfile:
        if self.error is not None:
            raise self.error
        return self.profile

    def fetch_works(self, sec_uid: str, *, cursor: str | None = None, count: int = 20) -> Page[WorkBrief]:
        if self.error is not None:
            raise self.error
        return Page(items=list(self.works)[:count])

    def resolve_account_sec_uid(self, raw_input: str) -> str | None:
        self.resolve_calls.append(raw_input)
        if self.resolve_error is not None:
            raise self.resolve_error
        return self.resolve_result


class ResolverOnlyAdapter:
    """只实现 resolve_account_sec_uid 的最小适配器（模拟采集器本地解析）。"""

    def __init__(self, sec_uid: str | None) -> None:
        self.sec_uid = sec_uid
        self.calls: list[str] = []

    def resolve_account_sec_uid(self, raw_input: str) -> str | None:
        self.calls.append(raw_input)
        return self.sec_uid


def _make_job(target_id: str, *, attempts: int = 1, max_attempts: int = 3) -> queue.JobRow:
    return queue.JobRow(
        id=str(uuid.uuid4()),
        job_type="account_sync",
        target_type="account",
        target_id=target_id,
        dedupe_key=None,
        priority=5,
        status="running",
        attempts=attempts,
        max_attempts=max_attempts,
        scheduled_for=None,
        started_at=T0,
        finished_at=None,
        last_error=None,
        payload={},
        adapter=None,
    )


def _worker_handler(test_dsn: str, adapter: FakeAdapter):
    def handler(job):
        with db.connect(test_dsn) as conn:
            return accounts_service.run_account_sync(conn, job, adapter=adapter)

    return handler


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


# --------------------------------------------------------------------------- add_account


def test_add_new_account_pending_enqueues_sync_and_is_idempotent(conn):
    result = accounts_service.add_account(conn, f"https://www.douyin.com/user/{SEC_A}", now=T0)
    assert result["created"] is True
    account = result["account"]
    assert account["sec_uid"] == SEC_A
    assert account["build_status"] == "pending"
    assert account["build_error"] is None
    assert account["nickname"] is None
    assert account["role"] == "benchmark" and account["status"] == "active"
    assert result["resolved_sec_uid"] == SEC_A

    job = queue.get_job(conn, result["job_id"])
    assert job is not None
    assert job.job_type == "account_sync" and job.target_type == "account"
    assert job.target_id == account["id"]
    assert job.dedupe_key == f"account_sync:{account['id']}"
    assert job.status == "queued" and job.priority == 5
    assert job.payload.get("trigger") == "onboarding"

    # 重复添加：不新增行、不重复入队、不修改已有 role/note
    again = accounts_service.add_account(conn, SEC_A, role="observe", note="不应覆盖", now=T0)
    assert again["created"] is False
    assert again["account"]["id"] == account["id"]
    assert again["job_id"] is None  # 活跃任务已存在（dedupe）
    assert again["account"]["role"] == "benchmark"
    assert again["account"]["note"] is None
    assert conn.execute("SELECT count(*) FROM accounts").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM collection_jobs").fetchone()[0] == 1


def test_add_existing_ready_account_returns_existing_without_job(conn):
    created = accounts_service.add_account(conn, SEC_A, now=T0)
    account_id = created["account"]["id"]
    job = queue.claim_next(conn, now=T0)
    queue.complete(conn, job, now=T0)
    conn.execute("UPDATE accounts SET build_status = 'ready', nickname = '已建档' WHERE id = %s", (account_id,))

    again = accounts_service.add_account(conn, SEC_A, now=T0 + timedelta(hours=1))
    assert again["created"] is False and again["job_id"] is None
    assert again["account"]["build_status"] == "ready" and again["account"]["nickname"] == "已建档"
    assert conn.execute("SELECT count(*) FROM accounts").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM collection_jobs").fetchone()[0] == 1


def test_add_failed_account_resets_to_pending_and_requeues(conn):
    created = accounts_service.add_account(conn, SEC_A, now=T0)
    account_id = created["account"]["id"]
    job = queue.claim_next(conn, now=T0)
    queue.complete(conn, job, now=T0)  # 释放 dedupe
    conn.execute("UPDATE accounts SET build_status = 'failed', build_error = 'boom' WHERE id = %s", (account_id,))

    again = accounts_service.add_account(conn, SEC_A, now=T0 + timedelta(minutes=1))
    assert again["created"] is False
    assert again["job_id"] is not None and again["job_id"] != created["job_id"]
    assert again["account"]["build_status"] == "pending" and again["account"]["build_error"] is None
    assert conn.execute("SELECT count(*) FROM accounts").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM collection_jobs").fetchone()[0] == 2


def test_add_short_link_via_resolver_adapter(conn):
    adapter = ResolverOnlyAdapter(SEC_A)
    share_text = "复制打开抖音，看看TA的作品 https://v.douyin.com/abc123/ 等你来看"
    result = accounts_service.add_account(conn, share_text, role="observe", note="备注", adapter=adapter, now=T0)
    assert result["created"] is True and result["account"]["sec_uid"] == SEC_A
    assert result["account"]["role"] == "observe" and result["account"]["note"] == "备注"
    assert adapter.calls and "v.douyin.com/abc123" in adapter.calls[0]

    with pytest.raises(AccountInputError, match="不支持自动解析"):
        accounts_service.add_account(conn, "https://v.douyin.com/abc123/", adapter=object(), now=T0)

    bad = ResolverOnlyAdapter(None)
    with pytest.raises(AccountInputError, match="无法从该链接解析"):
        accounts_service.add_account(conn, "https://v.douyin.com/abc123/", adapter=bad, now=T0)

    invalid = ResolverOnlyAdapter("not-a-sec-uid")
    with pytest.raises(AccountInputError):
        accounts_service.add_account(conn, "https://v.douyin.com/abc123/", adapter=invalid, now=T0)
    # 失败时不留脏账号
    assert conn.execute("SELECT count(*) FROM accounts").fetchone()[0] == 1


def test_add_account_validation_track_and_role(conn):
    with pytest.raises(accounts_service.TrackNotFoundError):
        accounts_service.add_account(conn, SEC_A, track_id=str(uuid.uuid4()), now=T0)
    assert conn.execute("SELECT count(*) FROM accounts").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM collection_jobs").fetchone()[0] == 0

    with pytest.raises(ValueError, match="invalid role"):
        accounts_service.add_account(conn, SEC_A, role="dropped", now=T0)

    track_id = str(conn.execute("INSERT INTO tracks (name) VALUES ('家装') RETURNING id").fetchone()[0])
    ok = accounts_service.add_account(conn, SEC_A, track_id=track_id, role="cross", now=T0)
    assert ok["account"]["track_id"] == track_id and ok["account"]["role"] == "cross"


# --------------------------------------------------------------------------- run_account_sync


def test_run_account_sync_success_writes_profile_works_and_is_idempotent(conn):
    created = accounts_service.add_account(conn, SEC_A, now=T0)
    account_id = created["account"]["id"]
    job = queue.claim_next(conn, now=T0)
    assert job is not None

    adapter = FakeAdapter()
    result = accounts_service.run_account_sync(conn, job, adapter=adapter, now=T0)
    assert isinstance(result, HandlerResult)
    assert result.items_count == 3  # 1 份资料 + 2 条作品
    assert result.adapter == "fake-douyin" and result.http_status == 200
    assert result.request_info == {"account_sync": {"sec_uid": SEC_A, "works": 2}}

    detail = accounts_service.get_account_detail(conn, account_id)
    assert detail["build_status"] == "ready" and detail["build_error"] is None
    assert detail["nickname"] == "测试账号" and detail["douyin_id"] == "dy_001"
    assert detail["bio"] == "简介文案" and detail["verified"] is True
    assert detail["avatar_url"] == "https://cdn.example/avatar.jpg"
    assert detail["followers"] == 68000 and detail["following_count"] == 5
    assert detail["total_likes"] == 310000 and detail["works_count"] == 8
    assert detail["last_synced_at"] == T0

    recent = detail["recent_works"]
    assert [w["work_id"] for w in recent] == ["w_new", "w_old"]  # 按发布时间倒序
    new_work, old_work = recent
    assert new_work["title"] == "新作品" and new_work["stats"] == {"digg": 120, "comment": 30, "collect": 9, "share": 4}
    assert old_work["title"] == "旧作品" and old_work["duration_sec"] == 41

    rows = conn.execute(
        "SELECT platform_work_id, work_type, duration_sec, hashtags, source FROM works ORDER BY platform_work_id"
    ).fetchall()
    assert rows[0][0] == "w_new" and rows[0][1] == "image" and rows[0][2] is None
    assert rows[1][0] == "w_old" and rows[1][1] == "video" and rows[1][2] == 41
    assert rows[1][3] == ["标签A"] and rows[0][4] == "collector"

    # 再次同步：作品幂等不增行；账号资料按最新值更新
    adapter2 = FakeAdapter(profile=_profile(follower_count=70001, nickname="测试账号-改名"))
    accounts_service.run_account_sync(conn, job, adapter=adapter2, now=T0 + timedelta(hours=1))
    assert conn.execute("SELECT count(*) FROM works").fetchone()[0] == 2
    detail2 = accounts_service.get_account_detail(conn, account_id)
    assert detail2["followers"] == 70001 and detail2["nickname"] == "测试账号-改名"
    assert detail2["last_synced_at"] == T0 + timedelta(hours=1)


def test_run_account_sync_failures_update_build_status(conn):
    # 1) 不可重试错误 → failed + build_error
    created = accounts_service.add_account(conn, SEC_A, now=T0)
    account_id = created["account"]["id"]
    job = queue.claim_next(conn, now=T0)
    adapter = FakeAdapter(error=CollectorConfigError("COLLECTOR_API_KEY missing"))
    with pytest.raises(CollectorConfigError):
        accounts_service.run_account_sync(conn, job, adapter=adapter, now=T0)
    detail = accounts_service.get_account_detail(conn, account_id)
    assert detail["build_status"] == "failed"
    assert detail["build_error"].startswith("COLLECTOR_CONFIG_ERROR:")
    assert conn.execute("SELECT count(*) FROM works").fetchone()[0] == 0

    # 2) 可重试错误、未达上限 → 保持 pending + build_error（供 UI 展示重试中原因）
    conn.execute("TRUNCATE TABLE collection_attempts, collection_jobs, works, accounts RESTART IDENTITY CASCADE")
    created_b = accounts_service.add_account(conn, SEC_B, now=T0)
    account_b = created_b["account"]["id"]
    job_b = queue.claim_next(conn, now=T0)
    with pytest.raises(CollectorTimeoutError):
        accounts_service.run_account_sync(conn, job_b, adapter=FakeAdapter(error=CollectorTimeoutError("async")), now=T0)
    detail_b = accounts_service.get_account_detail(conn, account_b)
    assert detail_b["build_status"] == "pending"
    assert detail_b["build_error"].startswith("COLLECTOR_TIMEOUT")

    # 3) 可重试错误、已达 attempts 上限 → failed
    conn.execute("UPDATE collection_jobs SET attempts = 3 WHERE id = %s", (job_b.id,))
    job_b3 = queue.get_job(conn, job_b.id)
    with pytest.raises(CollectorTimeoutError):
        accounts_service.run_account_sync(conn, job_b3, adapter=FakeAdapter(error=CollectorTimeoutError("async")), now=T0)
    assert accounts_service.get_account_detail(conn, account_b)["build_status"] == "failed"


def test_run_account_sync_permanent_errors(conn):
    # 目标账号不存在
    with pytest.raises(PermanentJobError):
        accounts_service.run_account_sync(conn, _make_job(str(uuid.uuid4())), adapter=FakeAdapter())

    created = accounts_service.add_account(conn, SEC_A, now=T0)
    account_id = created["account"]["id"]
    claimed = queue.claim_next(conn, now=T0)
    assert claimed is not None

    # 已弃用账号
    conn.execute("UPDATE accounts SET role = 'dropped' WHERE id = %s", (account_id,))
    with pytest.raises(PermanentJobError):
        accounts_service.run_account_sync(conn, claimed, adapter=FakeAdapter())

    # 需要重新登录的账号
    conn.execute("UPDATE accounts SET role = 'benchmark', status = 'login_required' WHERE id = %s", (account_id,))
    with pytest.raises(PermanentJobError):
        accounts_service.run_account_sync(conn, claimed, adapter=FakeAdapter())

    # 非法 target_id
    with pytest.raises(PermanentJobError):
        accounts_service.run_account_sync(conn, _make_job("not-a-uuid"), adapter=FakeAdapter())


def test_rebuild_account_resets_requeues_and_guards(conn):
    created = accounts_service.add_account(conn, SEC_A, now=T0)
    account_id = created["account"]["id"]

    # 活跃任务存在时 rebuild 返回 job_id=None（dedupe），状态置 pending
    first = accounts_service.rebuild_account(conn, account_id, now=T0)
    assert first == {"account_id": account_id, "job_id": None, "build_status": "pending"}

    job = queue.claim_next(conn, now=T0)
    queue.complete(conn, job, now=T0)
    conn.execute("UPDATE accounts SET build_status = 'failed', build_error = 'boom' WHERE id = %s", (account_id,))
    second = accounts_service.rebuild_account(conn, account_id, now=T0 + timedelta(seconds=10))
    assert second["job_id"] is not None
    detail = accounts_service.get_account_detail(conn, account_id)
    assert detail["build_status"] == "pending" and detail["build_error"] is None
    assert queue.get_job(conn, second["job_id"]).payload.get("trigger") == "rebuild"

    with pytest.raises(accounts_service.AccountNotFoundError):
        accounts_service.rebuild_account(conn, str(uuid.uuid4()))

    conn.execute("UPDATE accounts SET role = 'dropped' WHERE id = %s", (account_id,))
    with pytest.raises(accounts_service.AccountDroppedError):
        accounts_service.rebuild_account(conn, account_id)


def test_worker_executes_account_sync_handler_end_to_end(conn, test_dsn):
    created = accounts_service.add_account(conn, f"https://www.douyin.com/user/{SEC_A}", now=T0)
    account_id = created["account"]["id"]

    registry = HandlerRegistry()
    registry.register("account_sync", _worker_handler(test_dsn, FakeAdapter()))
    worker = Worker(database_url=test_dsn, handlers=registry)

    assert worker.run_once(now=T0) is True
    job = queue.get_job(conn, created["job_id"])
    assert job.status == "succeeded" and job.attempts == 1 and job.adapter == "fake-douyin"

    detail = accounts_service.get_account_detail(conn, account_id)
    assert detail["build_status"] == "ready" and detail["nickname"] == "测试账号"
    assert len(detail["recent_works"]) == 2

    attempts = conn.execute(
        "SELECT attempt_no, ok, items_count, adapter, request_info FROM collection_attempts WHERE job_id = %s",
        (created["job_id"],),
    ).fetchall()
    assert len(attempts) == 1
    assert attempts[0][0] == 1 and attempts[0][1] is True and attempts[0][2] == 3 and attempts[0][3] == "fake-douyin"
    assert attempts[0][4] == {"account_sync": {"sec_uid": SEC_A, "works": 2}}


def test_scheduler_tick_excludes_pending_build_accounts(conn):
    created = accounts_service.add_account(conn, SEC_A, now=T0)
    account_id = created["account"]["id"]

    # 先完成建档任务（释放 dedupe），但账号仍为 pending
    job = queue.claim_next(conn, now=T0)
    queue.complete(conn, job, now=T0)
    assert accounts_service.get_account_detail(conn, account_id)["build_status"] == "pending"

    assert enqueue_account_sync_tick(conn, now=T0 + timedelta(minutes=5)) == []

    conn.execute("UPDATE accounts SET build_status = 'ready' WHERE id = %s", (account_id,))
    enqueued = enqueue_account_sync_tick(conn, now=T0 + timedelta(minutes=5))
    assert len(enqueued) == 1
    tick_job = queue.get_job(conn, enqueued[0])
    assert tick_job.target_id == account_id and tick_job.dedupe_key == f"account_sync:{account_id}"


# --------------------------------------------------------------------------- API


def test_api_add_account_detail_rebuild_and_errors(conn, test_dsn):
    client = _client(test_dsn)

    # 新建 → 201
    resp = client.post("/api/accounts", json={"input": f"https://www.douyin.com/user/{SEC_API}", "note": "api 测试"})
    assert resp.status_code == 201
    data = resp.json()
    assert data["created"] is True and data["resolved_sec_uid"] == SEC_API
    account = data["account"]
    account_id = account["id"]
    assert account["build_status"] == "pending" and account["nickname"] is None
    assert account["note"] == "api 测试" and account["sec_uid"] == SEC_API
    assert data["job_id"]

    # 重复添加 → 200（幂等）
    again = client.post("/api/accounts", json={"input": SEC_API})
    assert again.status_code == 200
    assert again.json()["created"] is False and again.json()["account"]["id"] == account_id
    assert conn.execute("SELECT count(*) FROM accounts").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM collection_jobs").fetchone()[0] == 1

    # 非法输入 → 400 INVALID_ACCOUNT_INPUT
    bad = client.post("/api/accounts", json={"input": "随便一段无法识别的话"})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "INVALID_ACCOUNT_INPUT"

    # 非法 role → 422 VALIDATION_ERROR
    invalid_role = client.post("/api/accounts", json={"input": SEC_API, "role": "dropped"})
    assert invalid_role.status_code == 422
    assert invalid_role.json()["error"]["code"] == "VALIDATION_ERROR"

    # 不存在的赛道 → 400 BAD_REQUEST
    unknown_track = client.post("/api/accounts", json={"input": SEC_API, "track_id": str(uuid.uuid4())})
    assert unknown_track.status_code == 400
    assert unknown_track.json()["error"]["code"] == "BAD_REQUEST"

    # 详情（待建档）
    detail = client.get(f"/api/accounts/{account_id}")
    assert detail.status_code == 200
    assert detail.json()["build_status"] == "pending" and detail.json()["recent_works"] == []

    # 模拟建档完成：账号字段更新 + 一条作品
    conn.execute(
        "UPDATE accounts SET build_status = 'ready', nickname = 'API 账号', followers = 123, total_likes = 456, works_count = 1 WHERE id = %s",
        (account_id,),
    )
    upsert_work_brief(
        conn,
        account_id,
        WorkBrief(
            platform="douyin",
            work_id="api_w1",
            title="API 作品",
            cover_url="https://cdn.example/api.jpg",
            web_url="https://www.douyin.com/video/api_w1",
            created_at=T0,
            kind="video",
            stats=WorkStats(digg=7, comment=1),
        ),
        now=T0,
    )
    ready = client.get(f"/api/accounts/{account_id}").json()
    assert ready["build_status"] == "ready" and ready["nickname"] == "API 账号"
    assert len(ready["recent_works"]) == 1 and ready["recent_works"][0]["work_id"] == "api_w1"

    # 活跃建档任务仍存在 → rebuild 返回 job_id=None；完成后重建成功入队
    active_rebuild = client.post(f"/api/accounts/{account_id}/rebuild")
    assert active_rebuild.status_code == 200 and active_rebuild.json()["job_id"] is None
    job = queue.claim_next(conn, now=T0)
    queue.complete(conn, job, now=T0)
    rebuilt = client.post(f"/api/accounts/{account_id}/rebuild")
    assert rebuilt.status_code == 200
    assert rebuilt.json()["build_status"] == "pending" and rebuilt.json()["job_id"]

    # 未知/非法 UUID → 404 信封
    assert client.get(f"/api/accounts/{uuid.uuid4()}").status_code == 404
    assert client.get("/api/accounts/not-a-uuid").json()["error"]["code"] == "NOT_FOUND"
    assert client.post(f"/api/accounts/{uuid.uuid4()}/rebuild").status_code == 404

    # 已弃用账号 → 409 CONFLICT
    conn.execute("UPDATE accounts SET role = 'dropped' WHERE id = %s", (account_id,))
    dropped = client.post(f"/api/accounts/{account_id}/rebuild")
    assert dropped.status_code == 409 and dropped.json()["error"]["code"] == "CONFLICT"
