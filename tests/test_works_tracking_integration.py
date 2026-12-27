"""T3-F1 作品发现、详情补全与快照追踪集成测试（PostgreSQL tracklens_test）。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app import db
from app.collectors.errors import CollectorResponseError
from app.collectors.models import Page, WorkBrief, WorkDetail, WorkStats
from app.config import Settings
from app.jobs import queue
from app.jobs.handlers import HandlerRegistry, PermanentJobError, register_default_handlers
from app.jobs.scheduler import (
    build_scheduler,
    enqueue_work_discover_tick,
    enqueue_work_snapshot_tick,
)
from app.jobs.worker import Worker
from app.works import service as works_service
from app.works.repository import upsert_work_brief
from app.works.service import (
    DISCOVER_MAX_PAGES,
    DISCOVER_PAGE_SIZE,
    run_work_detail,
    run_work_discover,
    run_work_snapshot,
)

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)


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


def _insert_work(
    conn,
    account_id: str,
    work_id: str,
    *,
    digg: int = 10,
    first_seen_at: datetime | None = None,
    detail_synced_at: datetime | None = None,
    title: str = "旧标题",
) -> str:
    row = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, title, hashtags, digg,
                           first_seen_at, detail_synced_at)
        VALUES ('douyin', %s, %s, %s, ARRAY['旧标签'], %s, %s, %s) RETURNING id::text
        """,
        (work_id, account_id, title, digg, first_seen_at or NOW - timedelta(hours=1), detail_synced_at),
    ).fetchone()
    return str(row[0])


def _job(job_type: str, target_id: str) -> queue.JobRow:
    return queue.JobRow(
        id=str(uuid.uuid4()),
        job_type=job_type,
        target_type="work" if job_type in ("work_detail", "work_snapshot") else "account",
        target_id=target_id,
        dedupe_key=None,
        priority=6,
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


def _brief(work_id: str, **overrides) -> WorkBrief:
    data = {
        "platform": "douyin",
        "work_id": work_id,
        "title": f"标题-{work_id}",
        "description": f"文案-{work_id}",
        "tags": ("标签A", "标签B"),
        "duration_ms": 41234,
        "cover_url": f"https://cdn.example/{work_id}.jpg",
        "web_url": f"https://www.douyin.com/video/{work_id}",
        "created_at": datetime(2026, 12, 26, 9, 40, 34, tzinfo=timezone.utc),
        "kind": "video",
        "stats": WorkStats(digg=100, comment=5, collect=2, share=1, play=None),
    }
    data.update(overrides)
    return WorkBrief(**data)


def _detail(work_id: str, **overrides) -> WorkDetail:
    data = {
        "platform": "douyin",
        "work_id": work_id,
        "title": f"详情标题-{work_id}",
        "description": f"详情文案 #{work_id}",
        "tags": ("话题甲", "话题乙"),
        "duration_ms": 41234,
        "cover_url": f"https://cdn.example/{work_id}-detail.jpg",
        "web_url": f"https://www.douyin.com/video/{work_id}",
        "created_at": datetime(2026, 12, 26, 9, 40, 34, tzinfo=timezone.utc),
        "kind": "video",
        "stats": WorkStats(digg=123, comment=9, collect=5, share=2, play=None),
        "music_title": "测试音乐",
        "music_author": "音乐作者",
        "media_url": f"https://v.example/{work_id}.mp4",
    }
    data.update(overrides)
    return WorkDetail(**data)


class FakeWorkAdapter:
    """可编程的作品采集器替身：pages 按调用顺序返回；detail 可为值、可调用对象或异常。"""

    name = "fake-work"

    def __init__(self, pages=None, detail=None, works_error=None, detail_error=None):
        self.pages = list(pages or [])
        self.detail = detail
        self.works_error = works_error
        self.detail_error = detail_error
        self.works_calls: list[tuple[str, str | None, int]] = []
        self.detail_calls: list[str] = []

    def fetch_works(self, sec_uid: str, *, cursor: str | None = None, count: int = 20) -> Page[WorkBrief]:
        if self.works_error is not None:
            raise self.works_error
        self.works_calls.append((sec_uid, cursor, count))
        index = len(self.works_calls) - 1
        if index < len(self.pages):
            return self.pages[index]
        return Page(items=[], next_cursor=None, has_more=False)

    def fetch_work(self, work_id: str) -> WorkDetail:
        if self.detail_error is not None:
            raise self.detail_error
        self.detail_calls.append(work_id)
        if callable(self.detail):
            return self.detail(work_id)
        return self.detail


# --------------------------------------------------------------------------- work_discover


def test_work_discover_inserts_new_works_and_enqueues_followups_idempotently(conn):
    assert DISCOVER_PAGE_SIZE == 20 and DISCOVER_MAX_PAGES == 3
    account = _insert_account(conn, "wd_acc_1")
    old_work_id = _insert_work(conn, account, "w_old", digg=10, title="旧作品")
    adapter = FakeWorkAdapter(
        pages=[
            Page(
                items=[_brief("w_new_2", stats=WorkStats(digg=20)), _brief("w_old", title="旧作品-新标题", stats=WorkStats(digg=50)), _brief("w_new_1")],
                next_cursor="2",
                has_more=True,
            ),
            Page(items=[_brief("w_should_not_fetch")], has_more=False),
        ]
    )

    result = run_work_discover(conn, _job("work_discover", account), adapter=adapter, now=NOW)
    assert result.items_count == 2
    assert result.adapter == "fake-work" and result.http_status == 200
    info = result.request_info["work_discover"]
    assert info["pages"] == 1 and info["fetched"] == 3 and info["new"] == 2
    assert info["detail_enqueued"] == 3 and info["snapshot_enqueued"] == 2
    # 第一页遇到已知作品即截断，不再翻第二页
    assert len(adapter.works_calls) == 1
    assert adapter.works_calls[0] == ("wd_acc_1", None, 20)

    rows = conn.execute(
        """
        SELECT platform_work_id, title, hashtags, duration_sec, cover_url, digg, detail_synced_at,
               first_seen_at, last_synced_at
        FROM works WHERE account_id = %s ORDER BY platform_work_id
        """,
        (account,),
    ).fetchall()
    by_pid = {row[0]: row for row in rows}
    assert set(by_pid) == {"w_old", "w_new_1", "w_new_2"}
    assert by_pid["w_old"][1] == "旧作品-新标题" and by_pid["w_old"][5] == 50
    assert by_pid["w_old"][6] is None  # 已有作品未补详情 → 仍为 NULL
    assert by_pid["w_old"][8] == NOW
    new_row = by_pid["w_new_1"]
    assert new_row[1] == "标题-w_new_1" and list(new_row[2]) == ["标签A", "标签B"]
    assert new_row[3] == 41 and new_row[4] == "https://cdn.example/w_new_1.jpg" and new_row[5] == 100
    assert new_row[6] is None and new_row[7] == NOW and new_row[8] == NOW

    work_db_ids = {
        row[0]: row[1] for row in conn.execute("SELECT platform_work_id, id::text FROM works WHERE account_id = %s", (account,)).fetchall()
    }
    detail_jobs = conn.execute(
        "SELECT target_id, priority, status FROM collection_jobs WHERE job_type = 'work_detail' ORDER BY target_id"
    ).fetchall()
    snapshot_jobs = conn.execute(
        "SELECT target_id, priority, status FROM collection_jobs WHERE job_type = 'work_snapshot' ORDER BY target_id"
    ).fetchall()
    assert {row[0] for row in detail_jobs} == set(work_db_ids.values())  # 3 个作品都入队 detail
    assert all(row[1] == 6 and row[2] == "queued" for row in detail_jobs)
    assert {row[0] for row in snapshot_jobs} == {work_db_ids["w_new_1"], work_db_ids["w_new_2"]}
    assert all(row[1] == 7 and row[2] == "queued" for row in snapshot_jobs)
    dedupe = {
        row[0]
        for row in conn.execute("SELECT dedupe_key FROM collection_jobs WHERE target_id = ANY(%s::text[])", (list(work_db_ids.values()),)).fetchall()
    }
    for work_db_id in work_db_ids.values():
        assert f"work_detail:{work_db_id}" in dedupe
    assert f"work_snapshot:{work_db_ids['w_new_1']}" in dedupe

    # 同一批任务重跑：不新增作品、不重复入队（活跃去重）
    same_page_items = [
        _brief("w_new_2", stats=WorkStats(digg=20)),
        _brief("w_old", title="旧作品-新标题", stats=WorkStats(digg=50)),
        _brief("w_new_1"),
    ]

    def make_adapter() -> FakeWorkAdapter:
        return FakeWorkAdapter(pages=[Page(items=same_page_items, has_more=False)])

    rerun = run_work_discover(conn, _job("work_discover", account), adapter=make_adapter(), now=NOW + timedelta(minutes=5))
    assert rerun.items_count == 0
    assert rerun.request_info["work_discover"]["new"] == 0
    assert rerun.request_info["work_discover"]["detail_enqueued"] == 0
    assert rerun.request_info["work_discover"]["snapshot_enqueued"] == 0
    assert conn.execute("SELECT count(*) FROM works WHERE account_id = %s", (account,)).fetchone()[0] == 3
    assert conn.execute("SELECT count(*) FROM collection_jobs WHERE job_type = 'work_detail'").fetchone()[0] == 3
    assert conn.execute("SELECT count(*) FROM collection_jobs WHERE job_type = 'work_snapshot'").fetchone()[0] == 2

    # 旧作品的 detail 任务结束后仍缺详情（模拟上次失败/未执行）：标记旧任务 succeeded 后重跑 → 仅补入队旧作品
    conn.execute("UPDATE collection_jobs SET status = 'succeeded' WHERE job_type = 'work_detail'")
    retried = run_work_discover(conn, _job("work_discover", account), adapter=make_adapter(), now=NOW + timedelta(minutes=10))
    assert retried.items_count == 0
    assert retried.request_info["work_discover"]["detail_enqueued"] == 3  # 3 个作品 detail 均未补齐
    # 给新作品写入 detail_synced_at 后再重跑：只补旧作品
    conn.execute("UPDATE works SET detail_synced_at = %s WHERE platform_work_id IN ('w_new_1', 'w_new_2')", (NOW,))
    conn.execute("UPDATE collection_jobs SET status = 'succeeded' WHERE job_type = 'work_detail'")
    only_old = run_work_discover(conn, _job("work_discover", account), adapter=make_adapter(), now=NOW + timedelta(minutes=15))
    assert only_old.request_info["work_discover"]["detail_enqueued"] == 1
    queued_detail = conn.execute(
        "SELECT target_id FROM collection_jobs WHERE job_type = 'work_detail' AND status = 'queued'"
    ).fetchall()
    assert [row[0] for row in queued_detail] == [old_work_id]


def test_work_discover_pagination_stops_at_boundary_and_respects_max_pages(conn):
    # A) 第二页出现已知作品：处理完第二页后停止，不请求第三页
    account_a = _insert_account(conn, "wd_page_a")
    _insert_work(conn, account_a, "known_a")
    adapter_a = FakeWorkAdapter(
        pages=[
            Page(items=[_brief("page_a_1"), _brief("page_a_2")], next_cursor="1", has_more=True),
            Page(items=[_brief("known_a"), _brief("page_a_3")], next_cursor="2", has_more=True),
            Page(items=[_brief("page_a_should_not")], next_cursor="3", has_more=True),
        ]
    )
    result_a = run_work_discover(conn, _job("work_discover", account_a), adapter=adapter_a, now=NOW)
    assert [call[1] for call in adapter_a.works_calls] == [None, "1"]
    assert result_a.items_count == 3
    assert result_a.request_info["work_discover"]["pages"] == 2
    assert result_a.request_info["work_discover"]["fetched"] == 4
    assert conn.execute("SELECT count(*) FROM works WHERE account_id = %s", (account_a,)).fetchone()[0] == 4

    # B) 连续全部为新作品且 has_more：达到最大页数 3 页后停止
    account_b = _insert_account(conn, "wd_page_b")
    adapter_b = FakeWorkAdapter(
        pages=[
            Page(items=[_brief("page_b_1")], next_cursor="1", has_more=True),
            Page(items=[_brief("page_b_2")], next_cursor="2", has_more=True),
            Page(items=[_brief("page_b_3")], next_cursor="3", has_more=True),
            Page(items=[_brief("page_b_should_not")], next_cursor="4", has_more=True),
        ]
    )
    result_b = run_work_discover(conn, _job("work_discover", account_b), adapter=adapter_b, now=NOW)
    assert len(adapter_b.works_calls) == DISCOVER_MAX_PAGES
    assert [call[1] for call in adapter_b.works_calls] == [None, "1", "2"]
    assert result_b.items_count == 3
    assert result_b.request_info["work_discover"]["pages"] == 3
    assert conn.execute("SELECT count(*) FROM works WHERE account_id = %s", (account_b,)).fetchone()[0] == 3

    # C) 首页 has_more=False 或空页：只请求一次
    account_c = _insert_account(conn, "wd_page_c")
    adapter_c = FakeWorkAdapter(pages=[Page(items=[], has_more=False)])
    result_c = run_work_discover(conn, _job("work_discover", account_c), adapter=adapter_c, now=NOW)
    assert len(adapter_c.works_calls) == 1
    assert result_c.items_count == 0 and result_c.request_info["work_discover"]["pages"] == 1


def test_work_discover_eligibility_and_adapter_failure(conn):
    adapter = FakeWorkAdapter(detail=_detail("x"))
    with pytest.raises(PermanentJobError):
        run_work_discover(conn, _job("work_discover", "not-a-uuid"), adapter=adapter, now=NOW)
    with pytest.raises(PermanentJobError):
        run_work_discover(conn, _job("work_discover", str(uuid.uuid4())), adapter=adapter, now=NOW)

    for status, role, build_status in (
        ("paused", "benchmark", "ready"),
        ("active", "dropped", "ready"),
        ("active", "benchmark", "pending"),
    ):
        account = _insert_account(conn, f"wd_bad_{status}_{role}_{build_status}", role=role, status=status, build_status=build_status)
        with pytest.raises(PermanentJobError):
            run_work_discover(conn, _job("work_discover", account), adapter=adapter, now=NOW)
    assert adapter.works_calls == []

    # 采集器失败：异常向上抛给 Worker 处理重试，且本批不落库
    account_ok = _insert_account(conn, "wd_error")
    failing = FakeWorkAdapter(works_error=CollectorResponseError("upstream boom", retryable=True))
    with pytest.raises(CollectorResponseError):
        run_work_discover(conn, _job("work_discover", account_ok), adapter=failing, now=NOW)
    assert conn.execute("SELECT count(*) FROM works WHERE account_id = %s", (account_ok,)).fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM collection_jobs WHERE target_type = 'work'").fetchone()[0] == 0


# --------------------------------------------------------------------------- work_detail


def test_work_detail_writes_full_fields_and_is_idempotent(conn):
    account = _insert_account(conn, "wdet_acc")
    work_id = _insert_work(conn, account, "w_detail_1", digg=1, title="旧标题")

    adapter = FakeWorkAdapter(detail=_detail("w_detail_1"))
    result = run_work_detail(conn, _job("work_detail", work_id), adapter=adapter, now=NOW)
    assert result.items_count == 1 and result.adapter == "fake-work"
    assert result.request_info == {"work_detail": {"work_id": "w_detail_1", "music_title": "测试音乐"}}
    assert adapter.detail_calls == ["w_detail_1"]

    row = conn.execute(
        """
        SELECT work_type, title, description, hashtags, duration_sec, publish_time, cover_url, share_url,
               music_title, music_author, media_url, digg, comment_count, collect_count, share_count,
               play_count, detail_synced_at, last_synced_at
        FROM works WHERE id = %s
        """,
        (work_id,),
    ).fetchone()
    assert row[0] == "video"
    assert row[1] == "详情标题-w_detail_1" and row[2] == "详情文案 #w_detail_1"
    assert list(row[3]) == ["话题甲", "话题乙"]
    assert row[4] == 41 and row[5] == datetime(2026, 12, 26, 9, 40, 34, tzinfo=timezone.utc)
    assert row[6] == "https://cdn.example/w_detail_1-detail.jpg"
    assert row[7] == "https://www.douyin.com/video/w_detail_1"
    assert row[8] == "测试音乐" and row[9] == "音乐作者"
    assert row[10] is None  # media_url 不落库（媒体下载需显式开启）
    assert (row[11], row[12], row[13], row[14]) == (123, 9, 5, 2) and row[15] is None
    assert row[16] == NOW and row[17] == NOW

    # 重复执行 + 采集器局部字段缺失：不覆盖已有文案/话题/音乐/类型；统计与时间更新
    partial = _detail(
        "w_detail_1",
        title=None,
        description=None,
        tags=(),
        kind=None,
        cover_url=None,
        web_url=None,
        music_title=None,
        music_author=None,
        duration_ms=None,
        created_at=None,
        stats=WorkStats(digg=200, comment=12, collect=6, share=3, play=10),
    )
    adapter2 = FakeWorkAdapter(detail=partial)
    later = NOW + timedelta(hours=1)
    run_work_detail(conn, _job("work_detail", work_id), adapter=adapter2, now=later)
    row2 = conn.execute(
        """
        SELECT work_type, title, description, hashtags, duration_sec, music_title, music_author,
               digg, comment_count, collect_count, share_count, play_count, detail_synced_at
        FROM works WHERE id = %s
        """,
        (work_id,),
    ).fetchone()
    assert row2[0] == "video" and row2[1] == "详情标题-w_detail_1" and row2[2] == "详情文案 #w_detail_1"
    assert list(row2[3]) == ["话题甲", "话题乙"] and row2[4] == 41
    assert row2[5] == "测试音乐" and row2[6] == "音乐作者"
    assert (row2[7], row2[8], row2[9], row2[10], row2[11]) == (200, 12, 6, 3, 10)
    assert row2[12] == later
    assert conn.execute("SELECT count(*) FROM works WHERE id = %s", (work_id,)).fetchone()[0] == 1


def test_work_detail_eligibility_and_failures(conn):
    account = _insert_account(conn, "wdet_bad_acc")
    work_id = _insert_work(conn, account, "w_bad_1")
    adapter = FakeWorkAdapter(detail=_detail("w_bad_1"))

    with pytest.raises(PermanentJobError):
        run_work_detail(conn, _job("work_detail", "not-a-uuid"), adapter=adapter, now=NOW)
    with pytest.raises(PermanentJobError):
        run_work_detail(conn, _job("work_detail", str(uuid.uuid4())), adapter=adapter, now=NOW)
    for status, role, build_status in (
        ("paused", "benchmark", "ready"),
        ("active", "dropped", "ready"),
        ("active", "benchmark", "pending"),
    ):
        conn.execute(
            "UPDATE accounts SET role = %s, status = %s, build_status = %s WHERE id = %s",
            (role, status, build_status, account),
        )
        with pytest.raises(PermanentJobError):
            run_work_detail(conn, _job("work_detail", work_id), adapter=adapter, now=NOW)
    assert adapter.detail_calls == []

    # 采集器失败 → 抛给 Worker；detail_synced_at 保持 NULL
    conn.execute("UPDATE accounts SET role = 'benchmark', status = 'active', build_status = 'ready' WHERE id = %s", (account,))
    failing = FakeWorkAdapter(detail_error=CollectorResponseError("detail boom", retryable=True))
    with pytest.raises(CollectorResponseError):
        run_work_detail(conn, _job("work_detail", work_id), adapter=failing, now=NOW)
    assert conn.execute("SELECT detail_synced_at FROM works WHERE id = %s", (work_id,)).fetchone()[0] is None


# --------------------------------------------------------------------------- work_snapshot


def test_work_snapshot_upserts_by_captured_at_and_computes_delta(conn):
    account = _insert_account(conn, "wsnap_acc")
    work_id = _insert_work(conn, account, "w_snap_1", digg=10)

    first = FakeWorkAdapter(
        detail=_detail("w_snap_1", stats=WorkStats(digg=100, comment=10, collect=5, share=4, play=None))
    )
    result = run_work_snapshot(conn, _job("work_snapshot", work_id), adapter=first, now=NOW)
    assert result.items_count == 1 and result.adapter == "fake-work"
    assert result.request_info["work_snapshot"]["digg"] == 100
    assert result.request_info["work_snapshot"]["delta_digg"] is None
    assert result.request_info["work_snapshot"]["captured_at"] == NOW.isoformat()

    rows = conn.execute(
        "SELECT work_id::text, captured_at, digg, comment_count, collect_count, share_count, play_count, delta_digg FROM work_snapshots"
    ).fetchall()
    assert rows == [(work_id, NOW, 100, 10, 5, 4, None, None)]
    work_row = conn.execute(
        "SELECT digg, comment_count, collect_count, share_count, play_count, last_synced_at FROM works WHERE id = %s",
        (work_id,),
    ).fetchone()
    assert work_row == (100, 10, 5, 4, None, NOW)

    # 同一 captured_at 再次执行：仅一行、值不重复（幂等）
    run_work_snapshot(conn, _job("work_snapshot", work_id), adapter=first, now=NOW)
    assert conn.execute("SELECT count(*) FROM work_snapshots WHERE work_id = %s", (work_id,)).fetchone()[0] == 1

    # 6 小时后新快照：新增一行，delta_digg = 160 - 100 = 60；works 当前统计更新
    later = NOW + timedelta(hours=6)
    second = FakeWorkAdapter(
        detail=_detail("w_snap_1", stats=WorkStats(digg=160, comment=20, collect=8, share=5, play=1000))
    )
    res2 = run_work_snapshot(conn, _job("work_snapshot", work_id), adapter=second, now=later)
    assert res2.request_info["work_snapshot"]["delta_digg"] == 60
    rows = conn.execute(
        "SELECT captured_at, digg, delta_digg FROM work_snapshots WHERE work_id = %s ORDER BY captured_at",
        (work_id,),
    ).fetchall()
    assert rows == [(NOW, 100, None), (later, 160, 60)]
    work_row = conn.execute("SELECT digg, play_count, last_synced_at FROM works WHERE id = %s", (work_id,)).fetchone()
    assert work_row == (160, 1000, later)

    # 同一 captured_at 重跑但数据刷新：更新该行并重算 delta（170 - 100 = 70），不增行
    third = FakeWorkAdapter(
        detail=_detail("w_snap_1", stats=WorkStats(digg=170, comment=22, collect=9, share=6, play=1000))
    )
    res3 = run_work_snapshot(conn, _job("work_snapshot", work_id), adapter=third, now=later)
    assert res3.request_info["work_snapshot"]["delta_digg"] == 70
    rows = conn.execute(
        "SELECT captured_at, digg, delta_digg FROM work_snapshots WHERE work_id = %s ORDER BY captured_at",
        (work_id,),
    ).fetchall()
    assert rows == [(NOW, 100, None), (later, 170, 70)]
    assert conn.execute("SELECT digg FROM works WHERE id = %s", (work_id,)).fetchone()[0] == 170

    # 上一快照 digg 为 NULL 时 delta 为 NULL（不估算）
    work_null = _insert_work(conn, account, "w_snap_null", digg=5)
    conn.execute(
        "INSERT INTO work_snapshots (work_id, captured_at, digg) VALUES (%s, %s, NULL)", (work_null, NOW)
    )
    adapter_null = FakeWorkAdapter(detail=_detail("w_snap_null", stats=WorkStats(digg=50)))
    res_null = run_work_snapshot(conn, _job("work_snapshot", work_null), adapter=adapter_null, now=NOW + timedelta(hours=6))
    assert res_null.request_info["work_snapshot"]["delta_digg"] is None


def test_work_snapshot_eligibility(conn):
    account = _insert_account(conn, "wsnap_bad")
    work_id = _insert_work(conn, account, "w_snap_bad")
    adapter = FakeWorkAdapter(detail=_detail("w_snap_bad"))
    with pytest.raises(PermanentJobError):
        run_work_snapshot(conn, _job("work_snapshot", "nope"), adapter=adapter, now=NOW)
    with pytest.raises(PermanentJobError):
        run_work_snapshot(conn, _job("work_snapshot", str(uuid.uuid4())), adapter=adapter, now=NOW)
    conn.execute("UPDATE accounts SET status = 'paused' WHERE id = %s", (account,))
    with pytest.raises(PermanentJobError):
        run_work_snapshot(conn, _job("work_snapshot", work_id), adapter=adapter, now=NOW)
    assert adapter.detail_calls == []
    failing = FakeWorkAdapter(detail_error=CollectorResponseError("snap boom", retryable=True))
    conn.execute("UPDATE accounts SET status = 'active' WHERE id = %s", (account,))
    with pytest.raises(CollectorResponseError):
        run_work_snapshot(conn, _job("work_snapshot", work_id), adapter=failing, now=NOW)
    assert conn.execute("SELECT count(*) FROM work_snapshots").fetchone()[0] == 0


# --------------------------------------------------------------------------- 快照窗口调度


def test_work_snapshot_tick_window_boundaries_and_active_filter(conn):
    account = _insert_account(conn, "wsw_acc")

    def add(work_id: str, first_seen: datetime, snapshots: list[datetime] | None = None, *, acct: str = account) -> str:
        work_db_id = _insert_work(conn, acct, work_id, first_seen_at=first_seen)
        for captured_at in snapshots or []:
            conn.execute(
                "INSERT INTO work_snapshots (work_id, captured_at, digg) VALUES (%s, %s, 1)",
                (work_db_id, captured_at),
            )
        return work_db_id

    due: set[str] = set()
    # 0–72h：每 6h
    due.add(add("w_hot_new", NOW - timedelta(hours=1)))
    due.add(add("w_hot_6h_exact", NOW - timedelta(hours=2), [NOW - timedelta(hours=6)]))
    add("w_hot_6h_recent", NOW - timedelta(hours=2), [NOW - timedelta(hours=5)])
    due.add(add("w_at_72h_exact", NOW - timedelta(hours=72)))
    add("w_at_72h_snap_recent", NOW - timedelta(hours=72), [NOW - timedelta(hours=1)])
    # 3–7 天：每 24h（严格 72h 之后进入冷区）
    add("w_just_old_snap_recent", NOW - timedelta(hours=72, seconds=1), [NOW - timedelta(hours=23)])
    due.add(add("w_cold_24h_exact", NOW - timedelta(days=4), [NOW - timedelta(hours=24)]))
    due.add(add("w_cold_due", NOW - timedelta(days=4), [NOW - timedelta(hours=25)]))
    due.add(add("w_7d_exact", NOW - timedelta(days=7)))
    add("w_older_7d", NOW - timedelta(days=7, seconds=1))
    add("w_future", NOW + timedelta(hours=1))

    # 非活跃 / 已弃用 / 未建档账号的作品不参与
    paused = _insert_account(conn, "wsw_paused", status="paused")
    dropped = _insert_account(conn, "wsw_dropped", role="dropped")
    pending = _insert_account(conn, "wsw_pending", build_status="pending")
    add("w_paused", NOW - timedelta(hours=1), acct=paused)
    add("w_dropped", NOW - timedelta(hours=1), acct=dropped)
    add("w_pending", NOW - timedelta(hours=1), acct=pending)

    job_ids = enqueue_work_snapshot_tick(conn, now=NOW)
    assert len(job_ids) == len(due)
    rows = conn.execute(
        "SELECT target_id, priority, target_type, dedupe_key FROM collection_jobs WHERE job_type = 'work_snapshot'"
    ).fetchall()
    assert {row[0] for row in rows} == due
    assert all(row[1] == 7 and row[2] == "work" for row in rows)
    assert {row[3] for row in rows} == {f"work_snapshot:{wid}" for wid in due}

    # 活跃期去重：同一时刻再调用不重复入队
    assert enqueue_work_snapshot_tick(conn, now=NOW) == []


# --------------------------------------------------------------------------- Handler 注册与 Worker 端到端


def test_work_handlers_registered_scheduler_ticks_and_worker_discovers(conn, test_dsn):
    registry = HandlerRegistry()
    register_default_handlers(registry)
    assert {"work_discover", "work_detail", "work_snapshot"} <= registry.job_types()
    scheduler = build_scheduler(test_dsn, registry)
    try:
        jobs = {job.id: job for job in scheduler.get_jobs()}
        assert {"tick_work_discover", "tick_work_snapshot"} <= set(jobs)
        discover_trigger = str(jobs["tick_work_discover"].trigger)
        snapshot_trigger = str(jobs["tick_work_snapshot"].trigger)
        assert "hour='*/6'" in discover_trigger and "minute='15'" in discover_trigger
        assert "minute='*/15'" in snapshot_trigger
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)

    # Worker 端到端：enqueue work_discover tick → 认领执行（注入假采集器）→ 新作品入库 + 后续任务入队
    account = _insert_account(conn, "wd_worker_acc")
    enqueued = enqueue_work_discover_tick(conn, now=NOW)
    assert len(enqueued) == 1
    adapter = FakeWorkAdapter(pages=[Page(items=[_brief("w_worker_new")], has_more=False)])

    def handler(job: queue.JobRow):
        with db.connect(test_dsn) as work_conn:
            return run_work_discover(work_conn, job, adapter=adapter, now=NOW + timedelta(minutes=1))

    worker_registry = HandlerRegistry()
    worker_registry.register("work_discover", handler)
    worker = Worker(database_url=test_dsn, handlers=worker_registry)
    assert worker.run_once(now=NOW + timedelta(minutes=1)) is True

    job = queue.get_job(conn, enqueued[0])
    assert job is not None and job.status == "succeeded" and job.attempts == 1
    attempt = conn.execute(
        "SELECT ok, items_count FROM collection_attempts WHERE job_id = %s", (enqueued[0],)
    ).fetchone()
    assert attempt == (True, 1)
    work = conn.execute(
        "SELECT id::text, title, digg, detail_synced_at FROM works WHERE account_id = %s AND platform_work_id = 'w_worker_new'",
        (account,),
    ).fetchone()
    assert work is not None and work[1] == "标题-w_worker_new" and work[2] == 100 and work[3] is None
    followups = conn.execute(
        "SELECT job_type, target_id, dedupe_key FROM collection_jobs WHERE status = 'queued' AND target_type = 'work' ORDER BY job_type"
    ).fetchall()
    assert [(row[0], row[1], row[2]) for row in followups] == [
        ("work_detail", work[0], f"work_detail:{work[0]}"),
        ("work_snapshot", work[0], f"work_snapshot:{work[0]}"),
    ]

    # 通过旧 upsert_work_brief 写入的作品也保留 detail_synced_at 列（兼容性）
    legacy_id = upsert_work_brief(conn, account, _brief("w_legacy"), now=NOW)
    assert conn.execute("SELECT detail_synced_at FROM works WHERE id = %s", (legacy_id,)).fetchone()[0] is None
