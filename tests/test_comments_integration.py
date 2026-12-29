"""T6 评论区挖掘集成测试（真实 PostgreSQL tracklens_test + TestClient）。"""

from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app import llm as llm_module
from app.analysis import budget
from app.collectors.errors import CollectorError
from app.collectors.models import CommentItem, Page
from app.comments import clustering, qa
from app.comments import service as comment_service
from app.config import Settings
from app.jobs import queue
from app.jobs.handlers import HandlerRegistry, PermanentJobError, register_default_handlers
from app.main import create_app

NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)


def _client(test_dsn: str, **overrides) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING", **overrides)))


def _insert_account(conn, uid: str = "t6_acc", sec_uid: str | None = None) -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, status, build_status)
        VALUES ('douyin', %s, %s, 30000, 'benchmark', 'active', 'ready') RETURNING id::text
        """,
        (sec_uid or uid, f"账号-{uid}"),
    ).fetchone()
    return str(row[0])


def _insert_work(conn, account_id: str, pid: str = "t6_work", *, digg: int = 10000, title: str = "小户型收纳改造") -> str:
    row = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, title, description, digg, comment_count,
                           viral_index, is_viral, rising_score, is_rising, metrics_computed_at)
        VALUES ('douyin', %s, %s, %s, %s, %s, 100, 92.5, true, NULL, false, now())
        RETURNING id::text
        """,
        (pid, account_id, title, title, digg),
    ).fetchone()
    return str(row[0])


def _insert_comment(
    conn,
    work_id: str,
    cid: str,
    content: str,
    *,
    digg: int = 0,
    parent: str | None = None,
    author: str = "网友",
    platform_id: str | None = None,
    publish_time: datetime | None = None,
    is_author_reply: bool = False,
    reply_count: int = 0,
) -> str:
    row = conn.execute(
        """
        INSERT INTO comments (platform, platform_comment_id, work_id, parent_id, author_name, content, digg_count,
                              reply_count, publish_time, is_author_reply, source)
        VALUES ('douyin', %s, %s, %s, %s, %s, %s, %s, %s, %s, 'collector') RETURNING id::text
        """,
        (cid, work_id, parent, author, content, digg, reply_count, publish_time or NOW, is_author_reply),
    ).fetchone()
    return str(row[0])


def _job(job_type: str, target_id: str) -> queue.JobRow:
    return queue.JobRow(
        id=str(uuid.uuid4()),
        job_type=job_type,
        target_type="work",
        target_id=target_id,
        dedupe_key=None,
        priority=queue.JOB_PRIORITIES[job_type],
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


class _FakeCommentAdapter:
    name = "fake-comment-collector"

    def __init__(self, main_items, replies=None, *, fail_main=None, fail_replies=None):
        self.main_items = list(main_items)
        self.replies = replies or {}
        self.fail_main = fail_main
        self.fail_replies = fail_replies
        self.main_calls: list[tuple[str, str | None, int]] = []
        self.reply_calls: list[tuple[str, str]] = []

    def fetch_comments(self, work_id, *, cursor=None, count=50):
        self.main_calls.append((work_id, cursor, count))
        if self.fail_main is not None:
            raise self.fail_main
        return Page(items=self.main_items, next_cursor=None, has_more=False)

    def fetch_comment_replies(self, work_id, comment_id, *, cursor=None, count=20):
        self.reply_calls.append((work_id, comment_id))
        if self.fail_replies is not None:
            raise self.fail_replies
        return Page(items=self.replies.get(comment_id, []), next_cursor=None, has_more=False)


def _item(cid: str, work_pid: str, text: str, *, digg: int = 0, parent=None, author="网友A", author_uid=None, reply_count=0, created=None):
    return CommentItem(
        platform="douyin",
        comment_id=cid,
        work_id=work_pid,
        text=text,
        parent_id=parent,
        author_name=author,
        author_sec_uid=author_uid,
        digg_count=digg,
        reply_count=reply_count,
        created_at=created or NOW,
    )


# --------------------------------------------------------------------------- T6-F1 采集 / 状态 / 触发 / 配额


def test_comment_sync_job_collects_replies_marks_top_and_degrades_on_reply_gap(conn, test_dsn):
    account_id = _insert_account(conn, "t6_sync", sec_uid="author_sec_uid")
    work_id = _insert_work(conn, account_id, "t6_sync_w1", digg=10000)
    work_pid = "t6_sync_w1"

    adapter = _FakeCommentAdapter(
        main_items=[
            _item("c1", work_pid, "求小户型收纳清单链接", digg=600, reply_count=2, author="网友A"),
            _item("c2", work_pid, "求同款收纳盒链接", digg=400, reply_count=0, author="网友B"),
            _item("c3", work_pid, "作者回复：清单在置顶", digg=520, author="作者", author_uid="author_sec_uid"),
        ],
        replies={
            "c1": [
                _item("r1", work_pid, "同求清单", digg=30, parent="c1", author="网友C"),
                _item("r2", work_pid, "作者补充：置顶有链接", digg=80, parent="c1", author="作者", author_uid="author_sec_uid"),
            ]
        },
    )
    result = comment_service.run_comment_sync(conn, _job(queue.JOB_COMMENT_SYNC, work_id), adapter=adapter, now=NOW)
    info = result.request_info["comment_sync"]
    assert result.items_count == 5
    assert info["main_collected"] == 3 and info["replies_collected"] == 2 and info["reply_gap"] is False
    job = conn.execute("SELECT comment_sync_status, comment_sync_error, comment_replies_gap, comments_collected_at FROM works WHERE id = %s", (work_id,)).fetchone()
    assert job[0] == "done" and job[1] is None and job[2] is False and job[3] is not None

    # 幂等：重复采集不增行，更新字段
    replay = _FakeCommentAdapter(main_items=[_item("c1", work_pid, "求小户型收纳清单链接（已更新）", digg=650)], replies={"c1": []})
    comment_service.run_comment_sync(conn, _job(queue.JOB_COMMENT_SYNC, work_id), adapter=replay, now=NOW)
    assert conn.execute("SELECT count(*) FROM comments WHERE work_id = %s", (work_id,)).fetchone()[0] == 5
    c1 = conn.execute("SELECT content, digg_count, parent_id, is_author_reply FROM comments WHERE work_id = %s AND platform_comment_id = 'c1'", (work_id,)).fetchone()
    assert c1[0].endswith("（已更新）") and c1[1] == 650 and c1[2] is None and c1[3] is False
    # 作者回复识别（author_sec_uid == 账号 platform_uid）与父评论挂载
    replies_rows = conn.execute(
        "SELECT platform_comment_id, parent_id, is_author_reply FROM comments WHERE work_id = %s AND parent_id IS NOT NULL ORDER BY platform_comment_id",
        (work_id,),
    ).fetchall()
    assert replies_rows == [("r1", "c1", False), ("r2", "c1", True)]
    # 神评标记：作品赞 10000 → 阈值 500；主评论且非作者回复：仅 c1(650) 命中；c3(520) 是作者回复、c2(400) 未达阈值、r2 是回复
    top = conn.execute(
        "SELECT platform_comment_id FROM comments WHERE work_id = %s AND is_top_comment ORDER BY platform_comment_id", (work_id,)
    ).fetchall()
    assert [row[0] for row in top] == ["c1"]

    # 二级回复端点风控（CollectorError 502）→ 降级：主评论照常入库、reply_gap=true、任务不算失败
    work_gap = _insert_work(conn, account_id, "t6_gap_w", digg=10000)
    gap_adapter = _FakeCommentAdapter(
        main_items=[_item("g1", "t6_gap_w", "求教程", digg=100, reply_count=3)],
        fail_replies=CollectorError(code="UPSTREAM_RISK_CONTROL", message="risk control", retryable=True),
    )
    result_gap = comment_service.run_comment_sync(conn, _job(queue.JOB_COMMENT_SYNC, work_gap), adapter=gap_adapter, now=NOW)
    assert result_gap.request_info["comment_sync"]["reply_gap"] is True
    assert result_gap.request_info["comment_sync"]["main_collected"] == 1
    row = conn.execute("SELECT comment_sync_status, comment_replies_gap FROM works WHERE id = %s", (work_gap,)).fetchone()
    assert row == ("done", True)
    assert conn.execute("SELECT count(*) FROM comments WHERE work_id = %s", (work_gap,)).fetchone()[0] == 1

    # 主评论接口失败 → 状态 failed + 原因，并抛出 CollectorError（交由 worker 按可重试/退避处理）
    work_fail = _insert_work(conn, account_id, "t6_fail_w", digg=5000)
    fail_adapter = _FakeCommentAdapter(main_items=[], fail_main=CollectorError(code="UPSTREAM_RISK_CONTROL", message="risk", retryable=True))
    with pytest.raises(CollectorError):
        comment_service.run_comment_sync(conn, _job(queue.JOB_COMMENT_SYNC, work_fail), adapter=fail_adapter, now=NOW)
    fail_row = conn.execute("SELECT comment_sync_status, comment_sync_error FROM works WHERE id = %s", (work_fail,)).fetchone()
    assert fail_row[0] == "failed" and "UPSTREAM_RISK_CONTROL" in fail_row[1]

    # 非法/不存在 target
    with pytest.raises(PermanentJobError):
        comment_service.run_comment_sync(conn, _job(queue.JOB_COMMENT_SYNC, "bad"), adapter=adapter, now=NOW)
    with pytest.raises(PermanentJobError):
        comment_service.run_comment_sync(conn, _job(queue.JOB_COMMENT_SYNC, str(uuid.uuid4())), adapter=adapter, now=NOW)

    registry = HandlerRegistry()
    register_default_handlers(registry)
    assert "comment_sync" in registry.job_types() and "comment_cluster" in registry.job_types()
    assert queue.JOB_TARGET_TYPES[queue.JOB_COMMENT_CLUSTER] == "work"


def test_comment_sync_api_manual_trigger_batch_and_auto_quota_hook(conn, test_dsn):
    client = _client(test_dsn)
    account_id = _insert_account(conn)
    work_a = _insert_work(conn, account_id, "t6_trig_a")
    work_b = _insert_work(conn, account_id, "t6_trig_b")

    # 手动指定不限 BI：即使 BI 低也能入队（work_b 的 viral_index 置空）
    conn.execute("UPDATE works SET viral_index = NULL, is_viral = false WHERE id = %s", (work_b,))
    status_before = client.get(f"/api/works/{work_b}/comments/status").json()
    assert status_before["status"] == "none" and status_before["collected_total"] == 0

    first = client.post(f"/api/works/{work_b}/comments/sync")
    assert first.status_code == 202, first.text
    body = first.json()
    assert body["status"] == "pending" and body["job_id"] and body["already_running"] is False
    job = conn.execute("SELECT job_type, target_type, target_id, dedupe_key, priority, status FROM collection_jobs WHERE id = %s", (body["job_id"],)).fetchone()
    assert job == ("comment_sync", "work", work_b, f"comment_sync:{work_b}", 6, "queued")
    assert conn.execute("SELECT comment_sync_status FROM works WHERE id = %s", (work_b,)).fetchone()[0] == "pending"
    again = client.post(f"/api/works/{work_b}/comments/sync")
    assert again.status_code == 202 and again.json()["already_running"] is True and again.json()["job_id"] is None
    assert conn.execute("SELECT count(*) FROM collection_jobs WHERE job_type = 'comment_sync'").fetchone()[0] == 1
    after = client.get(f"/api/works/{work_b}/comments/status").json()
    assert after["status"] == "pending" and client.get(f"/api/works/{work_b}/comments/status").status_code == 200

    # 批量入队：含已入队 work_b、新 work_a、不存在 id
    missing = str(uuid.uuid4())
    batch = client.post("/api/comments/sync-batch", json={"work_ids": [work_b, work_a, missing]})
    assert batch.status_code == 200, batch.text
    batch_body = batch.json()
    assert batch_body["enqueued"] == 1 and batch_body["already_running"] == 1 and batch_body["not_found"] == 1
    by_id = {item["work_id"]: item for item in batch_body["items"]}
    assert by_id[work_a]["job_id"] and by_id[work_a]["status"] == "pending"
    assert client.post("/api/comments/sync-batch", json={"work_ids": []}).status_code == 422
    assert client.post("/api/comments/sync-batch", json={"work_ids": ["bad-uuid"]}).status_code == 400

    # 错误路径
    assert client.get(f"/api/works/{uuid.uuid4()}/comments/status").status_code == 404
    assert client.post("/api/works/not-a-uuid/comments/sync").status_code == 404
    assert client.get("/api/works/not-a-uuid/comments/status").status_code == 404

    # 指标后置自动入队：BI ≥ 90 或起飞 → comment_sync；仅 status=none；每日配额生效
    conn.execute("DELETE FROM collection_jobs WHERE job_type = 'comment_sync'")
    conn.execute("UPDATE works SET comment_sync_status = 'none' WHERE id = ANY(%s::uuid[])", ([work_a, work_b],))
    work_c = _insert_work(conn, account_id, "t6_trig_c")
    work_d = _insert_work(conn, account_id, "t6_trig_d")
    conn.execute("UPDATE works SET viral_index = 80, is_viral = false WHERE id = %s", (work_d,))
    conn.execute("UPDATE works SET viral_index = NULL, is_viral = false, is_rising = true WHERE id = %s", (work_c,))

    settings = Settings(database_url=test_dsn, comment_daily_quota=2)
    results = [
        {"work_id": work_a, "viral_index": 92.0, "is_rising": False},
        {"work_id": work_b, "viral_index": 89.9, "is_rising": False},
        {"work_id": work_c, "viral_index": None, "is_rising": True},
        {"work_id": work_d, "viral_index": 80.0, "is_rising": False},
    ]
    enqueued = comment_service.maybe_auto_enqueue_comment_sync(conn, results, settings=settings, now=NOW)
    assert enqueued == [work_a, work_c]  # 配额 2：A、C 入队；B 不达标、D 不达标
    assert conn.execute("SELECT comment_sync_status FROM works WHERE id = %s", (work_a,)).fetchone()[0] == "pending"
    dedupe_keys = {
        row[0]
        for row in conn.execute("SELECT dedupe_key FROM collection_jobs WHERE job_type = 'comment_sync'").fetchall()
    }
    assert dedupe_keys == {f"comment_sync:{work_a}", f"comment_sync:{work_c}"}
    # 再次调用：A/C 已是 pending 跳过；B 仍不达标
    assert comment_service.maybe_auto_enqueue_comment_sync(conn, results, settings=settings, now=NOW) == []
    # 配额耗尽后新的达标作品不再自动入队
    conn.execute("UPDATE works SET comment_sync_status = 'none' WHERE id = %s", (work_d,))
    conn.execute("UPDATE works SET viral_index = 95, is_viral = true WHERE id = %s", (work_d,))
    assert comment_service.maybe_auto_enqueue_comment_sync(
        conn, [{"work_id": work_d, "viral_index": 95.0, "is_rising": False}], settings=settings, now=NOW
    ) == []
    # 提高配额后 D 入队
    comment_service.maybe_auto_enqueue_comment_sync(
        conn,
        [{"work_id": work_d, "viral_index": 95.0, "is_rising": False}],
        settings=Settings(database_url=test_dsn, comment_daily_quota=10),
        now=NOW,
    )
    assert conn.execute("SELECT comment_sync_status FROM works WHERE id = %s", (work_d,)).fetchone()[0] == "pending"


# --------------------------------------------------------------------------- T6-F2 列表 / 层级 / 导出


def test_comment_list_tree_filters_and_export(conn, test_dsn):
    client = _client(test_dsn)
    account_id = _insert_account(conn)
    work_id = _insert_work(conn, account_id, "t6_list_w", digg=10000)
    c1 = _insert_comment(conn, work_id, "lc1", "求小户型收纳清单链接", digg=600, author="用户甲", platform_id="u1")
    c2 = _insert_comment(conn, work_id, "lc2", "这条讲得很清楚", digg=300, author="用户乙")
    c3 = _insert_comment(conn, work_id, "lc3", "求教程，怎么做的", digg=200, author="用户丙")
    r1 = _insert_comment(conn, work_id, "lr1", "同求清单", digg=20, parent="lc1", author="用户丁")
    r2 = _insert_comment(conn, work_id, "lr2", "求链接同款", digg=80, parent="lc1", author="用户戊")
    conn.execute("UPDATE comments SET intent_label = 'link_request', is_demand = true, is_top_comment = true WHERE id = %s", (c1,))
    conn.execute("UPDATE comments SET intent_label = 'other', is_demand = false WHERE id = %s", (c2,))
    conn.execute("UPDATE comments SET intent_label = 'demand', is_demand = true WHERE id = %s", (c3,))
    conn.execute("UPDATE comments SET intent_label = 'demand', is_demand = true, intent_label_method = 'rule' WHERE id = %s", (r1,))
    conn.execute("UPDATE comments SET intent_label = 'link_request', is_demand = true, intent_label_method = 'rule' WHERE id = %s", (r2,))

    # 默认树：主评论按点赞降序，回复挂载到主评论且不重复作为主评论出现
    tree = client.get(f"/api/works/{work_id}/comments").json()
    assert tree["view"] == "tree" and [item["platform_comment_id"] for item in tree["items"]] == ["lc1", "lc2", "lc3"]
    assert tree["total"] == 3 and tree["matched_total"] == 5
    first = tree["items"][0]
    assert [r["platform_comment_id"] for r in first["replies"]] == ["lr2", "lr1"]
    assert all(r["parent_id"] == "lc1" for r in first["replies"])
    assert first["is_top_comment"] is True and first["intent_label_label"] == "求链接"

    # 仅看二级回复（扁平）
    flat = client.get(f"/api/works/{work_id}/comments", params={"only_replies": True, "sort": "digg_desc"}).json()
    assert flat["view"] == "replies" and flat["total"] == 2 and flat["matched_total"] == 2
    assert [item["platform_comment_id"] for item in flat["items"]] == ["lr2", "lr1"]
    assert flat["items"][0]["parent_preview"]["content"] == "求小户型收纳清单链接"

    # 关键词搜索 / 高赞阈值 / 意图筛选 / 神评 / 排序 / 分页
    searched = client.get(f"/api/works/{work_id}/comments", params={"q": "清单"}).json()
    assert [item["platform_comment_id"] for item in searched["items"]] == ["lc1"]
    assert [r["platform_comment_id"] for r in searched["items"][0]["replies"]] == ["lr1"]
    assert searched["matched_total"] == 2
    high = client.get(f"/api/works/{work_id}/comments", params={"min_digg": 250}).json()
    assert [item["platform_comment_id"] for item in high["items"]] == ["lc1", "lc2"]
    demand = client.get(f"/api/works/{work_id}/comments", params={"intent_label": "demand"}).json()
    assert [item["platform_comment_id"] for item in demand["items"]] == ["lc3"]
    assert demand["matched_total"] == 2  # lc3 + lr1（筛选一致作用于回复）
    top_only = client.get(f"/api/works/{work_id}/comments", params={"top_only": True}).json()
    assert [item["platform_comment_id"] for item in top_only["items"]] == ["lc1"]
    assert top_only["items"][0]["replies"] == []
    time_asc = client.get(f"/api/works/{work_id}/comments", params={"sort": "time_asc"}).json()
    assert [item["platform_comment_id"] for item in time_asc["items"]] == ["lc1", "lc2", "lc3"]
    page2 = client.get(f"/api/works/{work_id}/comments", params={"page": 2, "page_size": 2}).json()
    assert page2["pages"] == 2 and [item["platform_comment_id"] for item in page2["items"]] == ["lc3"]

    # 错误：非法 sort / intent / cluster_id / 分页 400；不存在作品 404
    assert client.get(f"/api/works/{work_id}/comments", params={"sort": "bad"}).status_code == 400
    assert client.get(f"/api/works/{work_id}/comments", params={"intent_label": "bad"}).status_code == 400
    assert client.get(f"/api/works/{work_id}/comments", params={"cluster_id": "bad"}).status_code == 400
    assert client.get(f"/api/works/{work_id}/comments", params={"page_size": 101}).status_code == 422
    assert client.get(f"/api/works/{uuid.uuid4()}/comments").status_code == 404

    # 导出 CSV：筛选意图 demand → 行数与 matched_total 一致，含意图标签/点赞数/正文列
    export = client.get(f"/api/works/{work_id}/comments/export", params={"intent_label": "demand", "format": "csv"})
    assert export.status_code == 200, export.text
    assert export.headers["x-export-rows"] == "2"
    assert export.headers["content-type"].startswith("text/csv")
    text = export.content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    header, data_rows = rows[0], rows[1:]
    assert header[:6] == ["评论ID", "父评论ID", "层级", "评论者", "正文", "点赞数"]
    for column in ("意图标签", "标注方式", "是否需求"):
        assert column in header
    assert len(data_rows) == 2
    idx = {name: header.index(name) for name in header}
    assert {row[idx["正文"]] for row in data_rows} == {"求教程，怎么做的", "同求清单"}
    assert all(row[idx["意图标签"]] == "需求" for row in data_rows)
    assert {row[idx["评论者"]] for row in data_rows} == {"用户丙", "用户丁"}

    # 无筛选导出 CSV：5 行；脱敏导出：无昵称与平台评论 ID
    full_export = client.get(f"/api/works/{work_id}/comments/export").content.decode("utf-8-sig")
    full_rows = list(csv.reader(io.StringIO(full_export)))[1:]
    assert len(full_rows) == 5
    masked = client.get(f"/api/works/{work_id}/comments/export", params={"mask": "true"}).content.decode("utf-8-sig")
    masked_rows = list(csv.reader(io.StringIO(masked)))[1:]
    assert len(masked_rows) == 5
    for nickname in ("用户甲", "用户乙", "用户丙", "用户丁", "用户戊"):
        assert nickname not in masked
    for pid in ("lc1", "lc2", "lc3", "lr1", "lr2"):
        assert pid not in masked
    assert masked_rows[0][3] == "匿名用户"

    # 导出 XLSX：行数 = 表头 + 5
    from openpyxl import load_workbook

    xlsx = client.get(f"/api/works/{work_id}/comments/export", params={"format": "xlsx"})
    assert xlsx.status_code == 200
    workbook = load_workbook(io.BytesIO(xlsx.content), read_only=True)
    sheet = workbook.active
    assert sheet.max_row == 6
    workbook.close()

    # 导出错误
    assert client.get(f"/api/works/{work_id}/comments/export", params={"format": "pdf"}).status_code == 400
    assert client.get(f"/api/works/{uuid.uuid4()}/comments/export").status_code == 404


# --------------------------------------------------------------------------- T6-F3/F4/F5 聚类、洞察、需求、神评标记


def _seed_cluster_work(conn, account_id: str, pid: str = "t6_cluster_w") -> tuple[str, dict[str, str]]:
    work_id = _insert_work(conn, account_id, pid, digg=10000)
    ids = {
        "c1": _insert_comment(conn, work_id, "c1", "求小户型收纳清单链接", digg=600),
        "c2": _insert_comment(conn, work_id, "c2", "求同款收纳盒链接", digg=520),
        "c3": _insert_comment(conn, work_id, "c3", "求 10 平米卧室改造教程", digg=300),
        "c4": _insert_comment(conn, work_id, "c4", "求教程！怎么做的", digg=200),
        "c5": _insert_comment(conn, work_id, "c5", "这个设计太实用了，我家也是小户型", digg=80),
        "c6": _insert_comment(conn, work_id, "c6", "哈哈哈笑死", digg=5),
        "c7": _insert_comment(conn, work_id, "c7", "这是什么？", digg=2),
        "c8": _insert_comment(conn, work_id, "c8", "求链接", digg=1),
        "c9": _insert_comment(conn, work_id, "c9", "。", digg=0),
        "r1": _insert_comment(conn, work_id, "r1", "同问求教程", digg=30, parent="c3"),
    }
    return work_id, ids


def test_comment_cluster_pipeline_llm_and_rule_labels_demands_and_insights(conn, test_dsn):
    client = _client(test_dsn)
    account_id = _insert_account(conn)
    work_id, ids = _seed_cluster_work(conn, account_id)
    llm_calls: list[list[dict]] = []

    def fake_llm(messages):
        llm_calls.append(messages)
        return json.dumps(
            {"label": "链接与需求簇", "intent": "demand", "summary": "用户在求链接和教程", "is_demand": True},
            ensure_ascii=False,
        )

    result = clustering.run_comment_cluster(
        conn,
        _job(queue.JOB_COMMENT_CLUSTER, work_id),
        settings=Settings(database_url=test_dsn, llm_api_key="sk-test", comment_high_like_threshold=50),
        llm_call=fake_llm,
        now=NOW,
    )
    info = result.request_info["comment_cluster"]
    assert info["effective_comments"] == 9  # c1..c8 + r1；c9「。」不计入
    assert info["clusters"] >= 1 and info["llm_clusters"] == info["clusters"] and info["rule_clusters"] == 0
    assert len(llm_calls) == info["clusters"]
    # 簇内样本最多 8 条且包含代表评论内容
    user_msg = llm_calls[0][1]["content"]
    assert "代表评论" in user_msg and "条评论" in user_msg

    clusters = conn.execute(
        "SELECT id::text, label, intent, comment_count, ratio, sample_comment_ids, label_source, model FROM comment_clusters WHERE work_id = %s",
        (work_id,),
    ).fetchall()
    assert len(clusters) == info["clusters"]
    assert sum(int(row[3]) for row in clusters) == 9
    assert abs(sum(float(row[4]) for row in clusters) - 1.0) <= 0.0001
    assert all(row[6] == "llm" and row[7] == "deepseek-chat" for row in clusters)
    # 每个簇样本 ≤3 且有代表评论
    for row in clusters:
        sample_ids = list(row[5] or [])
        assert 1 <= len(sample_ids) <= 3

    # 标注方式：高赞（≥50）且簇为 LLM 标注 → llm；中低赞（<50）→ 仅规则
    high_like = {ids["c1"], ids["c2"], ids["c3"], ids["c4"], ids["c5"]}
    for cid in high_like:
        row = conn.execute("SELECT intent_label, intent_label_method, is_demand, cluster_id FROM comments WHERE id = %s", (cid,)).fetchone()
        assert row == ("demand", "llm", True, row[3]) and row[3] is not None
    low_expectations = {
        "c6": ("meme", "rule", False),
        "c7": ("question", "rule", False),
        "c8": ("link_request", "rule", True),
        "r1": ("demand", "rule", True),
    }
    for key, expected in low_expectations.items():
        row = conn.execute("SELECT intent_label, intent_label_method, is_demand, cluster_id FROM comments WHERE id = %s", (ids[key],)).fetchone()
        assert (row[0], row[1], row[2]) == expected and row[3] is not None
    # 无效评论回退规则且不归簇
    c9 = conn.execute("SELECT intent_label, intent_label_method, cluster_id FROM comments WHERE id = %s", (ids["c9"],)).fetchone()
    assert c9[0] == "other" and c9[1] == "rule" and c9[2] is None
    assert conn.execute("SELECT count(*) FROM comments WHERE work_id = %s AND cluster_id IS NOT NULL", (work_id,)).fetchone()[0] == 9

    # 神评：作品赞 10000 → 阈值 500；c1(600)、c2(520) 命中，c3(300) 否
    top = conn.execute(
        "SELECT platform_comment_id FROM comments WHERE work_id = %s AND is_top_comment ORDER BY digg_count DESC", (work_id,)
    ).fetchall()
    assert [row[0] for row in top] == ["c1", "c2"]

    # 需求清单：is_demand 评论全部分组（mention_count 之和 = is_demand 评论数）
    demand_comment_count = conn.execute("SELECT count(*) FROM comments WHERE work_id = %s AND is_demand", (work_id,)).fetchone()[0]
    demand_rows = conn.execute(
        "SELECT id::text, demand_text, demand_type, mention_count, representative_comment_id::text, comment_ids FROM comment_demands WHERE work_id = %s ORDER BY mention_count DESC, created_at",
        (work_id,),
    ).fetchall()
    assert len(demand_rows) >= 1 and sum(int(row[3]) for row in demand_rows) == demand_comment_count == 7
    for row in demand_rows:
        assert row[1] and row[2] in comment_service.DEMAND_TYPE_LABELS
        assert row[4] and row[4] in list(ids.values())
        assert len(row[5]) == row[3]

    # 洞察 API
    insights = client.get(f"/api/works/{work_id}/comments/insights")
    assert insights.status_code == 200, insights.text
    body = insights.json()
    assert body["cluster_status"] == "done" and body["cluster_error"] is None
    assert body["counts"] == {
        "total": 10, "main": 9, "replies": 1, "effective_total": 9, "effective_main": 8, "high_like_threshold": 50
    }
    assert body["metrics"]["label_methods"] == {"rule": 4, "llm": 5}
    # 主评论 9 条中神评 2 条 → 神评率 2/9
    assert body["metrics"]["top_comment_count"] == 2 and body["metrics"]["top_comment_rate"] == round(2 / 9, 4)
    # 需求密度：有效主评论 8 条，is_demand 主评论 = c1,c2,c3,c4,c5,c8 = 6 → 0.75
    assert body["metrics"]["demand_main_count"] == 6 and body["metrics"]["demand_density"] == 0.75
    assert len(body["clusters"]) == len(clusters)
    assert abs(sum(c["ratio"] for c in body["clusters"]) - 1.0) <= 0.0001
    assert sum(c["comment_count"] for c in body["clusters"]) == 9
    assert all(c["samples"] and c["representative"] for c in body["clusters"])
    assert sum(item["count"] for item in body["intent_distribution"]) == 9
    assert [c["platform_comment_id"] for c in body["top_comments"]] == ["c1", "c2"]
    assert len(body["demands"]) == len(demand_rows)
    assert body["demands"][0]["representative_comment_id"] and body["demands"][0]["sample_comments"]

    # 按聚类筛选评论
    cluster_id = body["clusters"][0]["id"]
    filtered = client.get(f"/api/works/{work_id}/comments", params={"cluster_id": cluster_id}).json()
    assert filtered["total"] >= 1 and all(item["cluster_id"] == cluster_id for item in filtered["items"])
    # 需求 API
    demands_api = client.get(f"/api/works/{work_id}/demands").json()
    assert demands_api["total"] == len(demand_rows) and demands_api["cluster_status"] == "done"
    assert all(item["mention_count"] >= 1 and item["sample_comments"] for item in demands_api["items"])

    # 嵌入缓存：第二次运行（无变化）不重复调用 embedder，簇结果被替换不翻倍
    class CountingEmbedder:
        def __init__(self):
            self.inner = clustering.embedding_service.HashingEmbedder()
            self.calls = 0

        def embed(self, texts):
            self.calls += len(texts)
            return self.inner.embed(texts)

    counter = CountingEmbedder()
    clustering.run_comment_cluster(
        conn,
        _job(queue.JOB_COMMENT_CLUSTER, work_id),
        settings=Settings(database_url=test_dsn, llm_api_key="sk-test", comment_high_like_threshold=50),
        llm_call=fake_llm,
        embedder=counter,
        now=NOW,
    )
    assert counter.calls == 0  # 全部命中 comments.embedding 缓存
    assert conn.execute("SELECT count(*) FROM comment_clusters WHERE work_id = %s", (work_id,)).fetchone()[0] == len(clusters)

    # 神评「标记为金句/钩子」+ 需求转灵感（comment 来源统一创建）
    mark = client.patch(f"/api/comments/{ids['c1']}", json={"quote_mark": "golden_line"})
    assert mark.status_code == 200 and mark.json()["quote_mark"] == "golden_line"
    assert client.patch(f"/api/comments/{ids['c1']}", json={"quote_mark": "hook"}).json()["quote_mark"] == "hook"
    assert client.patch(f"/api/comments/{ids['c1']}", json={"quote_mark": None}).json()["quote_mark"] is None
    assert client.patch(f"/api/comments/{ids['c1']}", json={"quote_mark": "other"}).status_code == 422
    assert client.patch(f"/api/comments/{ids['c1']}", json={}).status_code == 400
    assert client.patch(f"/api/comments/{uuid.uuid4()}", json={"quote_mark": "hook"}).status_code == 404
    assert client.patch("/api/comments/not-a-uuid", json={"quote_mark": "hook"}).status_code == 404

    demand = demands_api["items"][0]
    card = client.post(
        "/api/inspirations",
        json={
            "source_type": "comment",
            "source_id": demand["representative_comment_id"],
            "insight_type": "demand",
            "excerpt": demand["demand_text"],
        },
    )
    assert card.status_code == 201, card.text
    card_body = card.json()
    assert card_body["source_type"] == "comment" and card_body["insight_type"] == "demand"
    assert card_body["source_id"] == demand["representative_comment_id"] and card_body["excerpt"] == demand["demand_text"]
    duplicate = client.post(
        "/api/inspirations",
        json={"source_type": "comment", "source_id": demand["representative_comment_id"], "insight_type": "demand"},
    )
    assert duplicate.status_code == 200 and duplicate.json()["duplicate"] is True and duplicate.json()["id"] == card_body["id"]


def test_comment_cluster_rule_fallback_and_trigger_api(conn, test_dsn):
    client = _client(test_dsn)
    account_id = _insert_account(conn)
    work_id, ids = _seed_cluster_work(conn, account_id, "t6_rule_w")

    # 触发 API：202 入队 comment_cluster；重复触发去重；状态 pending
    triggered = client.post(f"/api/works/{work_id}/comments/cluster")
    assert triggered.status_code == 202, triggered.text
    body = triggered.json()
    assert body["status"] == "pending" and body["job_id"] and body["already_running"] is False
    job = conn.execute("SELECT job_type, target_type, target_id, dedupe_key, priority FROM collection_jobs WHERE id = %s", (body["job_id"],)).fetchone()
    assert job == ("comment_cluster", "work", work_id, f"comment_cluster:{work_id}", 7)
    again = client.post(f"/api/works/{work_id}/comments/cluster")
    assert again.status_code == 202 and again.json()["already_running"] is True
    assert client.post(f"/api/works/{uuid.uuid4()}/comments/cluster").status_code == 404

    # 无 LLM（未配置 Key 且未注入）→ 全部规则标注，label_source=rule，高赞也回退规则
    no_key_settings = Settings(database_url=test_dsn, llm_api_key="", comment_high_like_threshold=50)
    result = clustering.run_comment_cluster(conn, _job(queue.JOB_COMMENT_CLUSTER, work_id), settings=no_key_settings, now=NOW)
    info = result.request_info["comment_cluster"]
    assert info["clusters"] >= 1 and info["rule_clusters"] == info["clusters"] and info["llm_clusters"] == 0
    cluster_rows = conn.execute("SELECT label, intent, label_source, model FROM comment_clusters WHERE work_id = %s", (work_id,)).fetchall()
    assert all(row[2] == "rule" and row[3] is None for row in cluster_rows)
    methods = dict(conn.execute("SELECT intent_label_method, count(*) FROM comments WHERE work_id = %s GROUP BY 1", (work_id,)).fetchall())
    assert methods == {"rule": 10}
    # 规则簇标签来自高频关键词或意图中文（非空）
    assert all(row[0] for row in cluster_rows)

    # LLM 预算耗尽 / 调用失败 → 降级规则，不使任务失败
    def budget_exceeded(messages):
        raise budget.BudgetExceededError(used=100, limit=100, day="2026-12-28")

    clustering.run_comment_cluster(
        conn,
        _job(queue.JOB_COMMENT_CLUSTER, work_id),
        settings=Settings(database_url=test_dsn, llm_api_key="sk-test", comment_high_like_threshold=50),
        llm_call=budget_exceeded,
        now=NOW,
    )
    assert conn.execute("SELECT label_source FROM comment_clusters WHERE work_id = %s LIMIT 1", (work_id,)).fetchone()[0] == "rule"
    assert conn.execute("SELECT comment_cluster_status FROM works WHERE id = %s", (work_id,)).fetchone()[0] == "done"

    # 空评论作品：成功完成、0 簇、洞察空分布
    empty_work = _insert_work(conn, account_id, "t6_empty_w")
    empty_result = clustering.run_comment_cluster(conn, _job(queue.JOB_COMMENT_CLUSTER, empty_work), settings=no_key_settings, now=NOW)
    assert empty_result.request_info["comment_cluster"]["effective_comments"] == 0
    empty_insights = client.get(f"/api/works/{empty_work}/comments/insights").json()
    assert empty_insights["clusters"] == [] and empty_insights["metrics"]["demand_density"] is None
    assert empty_insights["metrics"]["top_comment_rate"] is None and empty_insights["status"] == "none"
    assert client.get(f"/api/works/{uuid.uuid4()}/comments/insights").status_code == 404
    assert client.get(f"/api/works/{uuid.uuid4()}/demands").status_code == 404


# --------------------------------------------------------------------------- T6-F6 带引用评论问答


def test_comment_qa_with_citations_refusal_budget_and_usage(conn, test_dsn, monkeypatch):
    client = _client(test_dsn)
    account_id = _insert_account(conn)
    work_id, ids = _seed_cluster_work(conn, account_id, "t6_qa_w")
    clustering.run_comment_cluster(
        conn, _job(queue.JOB_COMMENT_CLUSTER, work_id),
        settings=Settings(database_url=test_dsn, llm_api_key="sk-test"), now=NOW,
    )

    # 1) 有依据回答：通过 app.state.comment_qa_llm_call 注入假 LLM，引用 C1/C2
    captured: list[list[dict]] = []

    def answer_llm(messages):
        captured.append(messages)
        return json.dumps({"answer": "用户在集中求收纳清单链接和改造教程 [C1][C2]。", "cited_indices": [1, 2, 2, 999], "refused": False}, ensure_ascii=False)

    client.app.state.comment_qa_llm_call = answer_llm  # type: ignore[attr-defined]
    response = client.post(f"/api/works/{work_id}/comment-qa", json={"question": "用户在评论区最想要什么？"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["refused"] is False and body["prompt_version"] == "comment_qa_v1"
    assert "求" in body["answer"] and body["context_count"] == len(captured[0][1]["content"].split("[C")) - 1
    assert len(body["citations"]) == 2
    citation_ids = {c["comment_id"] for c in body["citations"]}
    assert citation_ids <= set(ids.values())
    assert all(c["content"] and c["tag"].startswith("C") for c in body["citations"])
    # 上下文包含问题、聚类摘要与编号评论
    user_prompt = captured[0][1]["content"]
    assert "用户在评论区最想要什么？" in user_prompt and "[C1]" in user_prompt and "聚类摘要" in user_prompt
    # 引用 ID 均真实存在于评论表
    for item in body["citations"]:
        assert conn.execute("SELECT 1 FROM comments WHERE id = %s AND work_id = %s", (item["comment_id"], work_id)).fetchone()

    # 2) 模型拒答 → refused=true，citations=[]
    client.app.state.comment_qa_llm_call = lambda messages: json.dumps(
        {"answer": "在当前评论中未找到充分依据。", "cited_indices": [], "refused": True}, ensure_ascii=False
    )
    refused = client.post(f"/api/works/{work_id}/comment-qa", json={"question": "用户对价格有什么反馈？"}).json()
    assert refused["refused"] is True and refused["citations"] == []
    assert refused["answer"] == qa.REFUSAL_TEXT

    # 3) 模型给出结论但没有任何有效引用（越界）→ 视为拒答，不编造引用
    client.app.state.comment_qa_llm_call = lambda messages: json.dumps(
        {"answer": "大家都觉得贵。", "cited_indices": [999], "refused": False}, ensure_ascii=False
    )
    invalid_cite = client.post(f"/api/works/{work_id}/comment-qa", json={"question": "价格怎么样"}).json()
    assert invalid_cite["refused"] is True and invalid_cite["citations"] == [] and invalid_cite["answer"] == qa.REFUSAL_TEXT

    # 4) 只有「哈哈哈」的作品：无充分依据 → 拒答
    haha_work = _insert_work(conn, account_id, "t6_haha_w", digg=100)
    for i in range(3):
        _insert_comment(conn, haha_work, f"ha{i}", "哈哈哈", digg=1)

    def refusal_llm(messages):
        return json.dumps({"answer": qa.REFUSAL_TEXT, "cited_indices": [], "refused": True}, ensure_ascii=False)

    client.app.state.comment_qa_llm_call = refusal_llm
    haha = client.post(f"/api/works/{haha_work}/comment-qa", json={"question": "用户对这个产品的价格有什么反馈"}).json()
    assert haha["refused"] is True and haha["citations"] == [] and haha["answer"] == qa.REFUSAL_TEXT

    # 5) 无评论作品：不调用 LLM 直接拒答
    bare_work = _insert_work(conn, account_id, "t6_bare_w")

    def should_not_call(messages):
        raise AssertionError("无评论时不应调用 LLM")

    client.app.state.comment_qa_llm_call = should_not_call
    bare = client.post(f"/api/works/{bare_work}/comment-qa", json={"question": "有什么需求"}).json()
    assert bare["refused"] is True and bare["context_count"] == 0 and bare["usage"] is None

    # 6) 未配置 LLM 且未注入 → 503 LLM_NOT_CONFIGURED
    no_key_client = _client(test_dsn, llm_api_key="")
    missing_llm = no_key_client.post(f"/api/works/{work_id}/comment-qa", json={"question": "用户在要什么"})
    assert missing_llm.status_code == 503 and missing_llm.json()["error"]["code"] == "LLM_NOT_CONFIGURED"

    # 7) 预算超限 → 429 LLM_BUDGET_EXCEEDED；LLM 调用失败 → 502
    def raise_budget(conn_, messages, **kwargs):
        raise budget.BudgetExceededError(used=1000001, limit=1000000, day="2026-12-28")

    monkeypatch.setattr(qa.budget, "guarded_chat_completion", raise_budget)
    over_budget = no_key_client.post(f"/api/works/{work_id}/comment-qa", json={"question": "用户在要什么"})
    assert over_budget.status_code == 429 and over_budget.json()["error"]["code"] == "LLM_BUDGET_EXCEEDED"

    def raise_call_error(conn_, messages, **kwargs):
        raise llm_module.LLMCallError("LLM 请求失败（HTTP 500）")

    monkeypatch.setattr(qa.budget, "guarded_chat_completion", raise_call_error)
    failed_call = no_key_client.post(f"/api/works/{work_id}/comment-qa", json={"question": "用户在要什么"})
    assert failed_call.status_code == 502 and failed_call.json()["error"]["code"] == "LLM_CALL_FAILED"

    # 8) 经 guard 成功调用：写入 llm_usage 并返回 usage（预算守卫/记账接入）
    def fake_guarded(conn_, messages, *, purpose, **kwargs):
        assert purpose == "comment_qa"
        usage_id = budget.record_llm_usage(
            conn_, purpose=purpose, model="test-model", prompt_tokens=120, completion_tokens=35, status="ok"
        )
        assert usage_id > 0
        return llm_module.LLMCompletion(
            content=json.dumps({"answer": "用户主要在求链接和教程 [C1]。", "cited_indices": [1], "refused": False}, ensure_ascii=False),
            model="test-model",
            prompt_tokens=120,
            completion_tokens=35,
            total_tokens=155,
        )

    monkeypatch.setattr(qa.budget, "guarded_chat_completion", fake_guarded)
    with_usage = no_key_client.post(f"/api/works/{work_id}/comment-qa", json={"question": "用户需求是什么"})
    assert with_usage.status_code == 200, with_usage.text
    usage_body = with_usage.json()
    assert usage_body["refused"] is False and len(usage_body["citations"]) == 1
    assert usage_body["usage"] == {"model": "test-model", "prompt_tokens": 120, "completion_tokens": 35, "total_tokens": 155}
    usage_row = conn.execute("SELECT purpose, prompt_tokens, completion_tokens, status FROM llm_usage WHERE purpose = 'comment_qa' ORDER BY id DESC LIMIT 1").fetchone()
    assert usage_row == ("comment_qa", 120, 35, "ok")

    # 9) 入参校验
    assert client.post(f"/api/works/{work_id}/comment-qa", json={"question": "   "}).status_code == 400
    assert client.post(f"/api/works/{work_id}/comment-qa", json={"question": ""}).status_code == 422
    assert client.post(f"/api/works/{work_id}/comment-qa", json={"question": "x" * 501}).status_code == 422
    assert client.post(f"/api/works/{uuid.uuid4()}/comment-qa", json={"question": "在要什么"}).status_code == 404
    assert client.post("/api/works/not-a-uuid/comment-qa", json={"question": "在要什么"}).status_code == 404


# --------------------------------------------------------------------------- 全部评论视图 / 自动采集 / 回复熔断


def test_all_comments_list_export_and_auto_collect_api(conn, test_dsn):
    account_id = _insert_account(conn, "t6_all", sec_uid="author_all")
    work_a = _insert_work(conn, account_id, "t6_all_w1", digg=50000, title="芯片横评")
    work_b = _insert_work(conn, account_id, "t6_all_w2", digg=8000, title="AI 工具测评")
    conn.execute("UPDATE works SET viral_index = 60 WHERE id = %s", (work_a,))
    conn.execute("UPDATE works SET viral_index = 99 WHERE id = %s", (work_b,))
    _insert_comment(conn, work_a, "ac1", "求横评数据表链接", digg=300, reply_count=1, publish_time=NOW)
    _insert_comment(conn, work_a, "ar1", "同求数据表", digg=20, parent="ac1", publish_time=NOW)
    _insert_comment(conn, work_b, "bc1", "这个 AI 工具叫什么", digg=120, publish_time=NOW)
    client = _client(test_dsn)

    body = client.get("/api/comments").json()
    assert body["view"] == "all" and body["matched_total"] == 3 and len(body["items"]) == 3
    summary = body["summary"]
    assert summary["total_comments"] == 3 and summary["main_comments"] == 2 and summary["reply_comments"] == 1
    assert summary["works_with_comments"] == 2 and summary["total_works"] == 2
    first = body["items"][0]
    assert first["platform_comment_id"] == "ac1" and first["work_title"] == "芯片横评" and first["work_author"] == "账号-t6_all"

    only_replies = client.get("/api/comments", params={"only_replies": True}).json()
    assert [item["platform_comment_id"] for item in only_replies["items"]] == ["ar1"]
    searched = client.get("/api/comments", params={"q": "芯片横评"}).json()
    assert searched["matched_total"] == 2
    high = client.get("/api/comments", params={"min_digg": 100}).json()
    assert {item["platform_comment_id"] for item in high["items"]} == {"ac1", "bc1"}
    assert client.get("/api/comments", params={"sort": "bad"}).status_code == 400
    assert client.get("/api/comments", params={"page_size": 101}).status_code == 422
    assert client.get("/api/comments", params={"intent_label": "nope"}).status_code == 400

    csv_resp = client.get("/api/comments/export")
    assert csv_resp.status_code == 200 and csv_resp.headers["x-export-rows"] == "3"
    text = csv_resp.content.decode("utf-8-sig")
    assert "所属作品" in text and "作品ID" in text and "芯片横评" in text
    masked = client.get("/api/comments/export", params={"mask": True}).content.decode("utf-8-sig")
    assert "账号-t6_all" not in masked and "R0001" in masked
    xlsx_resp = client.get("/api/comments/export", params={"format": "xlsx"})
    assert xlsx_resp.status_code == 200 and xlsx_resp.headers["x-export-rows"] == "3"

    # 自动采集：仅挑 comment_sync_status='none' 且评论数>0 的作品，按 BI 降序；受配额/limit 约束
    conn.execute("UPDATE works SET comment_count = 100, comment_sync_status = 'none' WHERE id IN (%s, %s)", (work_a, work_b))
    first_auto = client.post("/api/comments/auto-collect", json={"limit": 1})
    assert first_auto.status_code == 200
    result = first_auto.json()
    assert result["enqueued"] == [work_b] and result["used"] == 1
    assert conn.execute("SELECT comment_sync_status FROM works WHERE id = %s", (work_b,)).fetchone()[0] == "pending"
    second_auto = client.post("/api/comments/auto-collect", json={}).json()
    assert second_auto["enqueued"] == [work_a]
    third_auto = client.post("/api/comments/auto-collect", json={}).json()
    assert third_auto["enqueued"] == []
    assert conn.execute("SELECT count(*) FROM collection_jobs WHERE job_type = 'comment_sync'").fetchone()[0] == 2


def test_comment_sync_replies_backoff_skips_reply_endpoint_after_risk_control(conn):
    account_id = _insert_account(conn, "t6_backoff")
    work_1 = _insert_work(conn, account_id, "t6_bo_w1", digg=10000)
    work_2 = _insert_work(conn, account_id, "t6_bo_w2", digg=10000)
    work_3 = _insert_work(conn, account_id, "t6_bo_w3", digg=10000)
    fail_adapter = _FakeCommentAdapter(
        main_items=[_item("b1", "t6_bo_w1", "求教程", digg=100, reply_count=3)],
        fail_replies=CollectorError(code="UPSTREAM_RISK_CONTROL", message="risk control", retryable=True),
    )
    res1 = comment_service.run_comment_sync(conn, _job(queue.JOB_COMMENT_SYNC, work_1), adapter=fail_adapter, now=NOW)
    assert res1.request_info["comment_sync"]["reply_gap"] is True
    assert len(fail_adapter.reply_calls) == 1
    until = conn.execute("SELECT value #>> '{}' FROM app_settings WHERE key = %s", (comment_service.REPLIES_BACKOFF_KEY,)).fetchone()
    assert until is not None and until[0]

    # 熔断期内：不再调用回复端点（避免冷却主评论采集身份），主评论照常采集并标注缺口
    from datetime import timedelta

    ok_adapter = _FakeCommentAdapter(
        main_items=[_item("b2", "t6_bo_w2", "求链接", digg=90, reply_count=2)],
        replies={"b2": [_item("br2", "t6_bo_w2", "链接在主页", digg=5, parent="b2")]},
    )
    res2 = comment_service.run_comment_sync(conn, _job(queue.JOB_COMMENT_SYNC, work_2), adapter=ok_adapter, now=NOW + timedelta(minutes=5))
    assert res2.request_info["comment_sync"]["reply_gap"] is True and ok_adapter.reply_calls == []
    assert conn.execute("SELECT count(*) FROM comments WHERE work_id = %s AND parent_id IS NULL", (work_2,)).fetchone()[0] == 1

    # 熔断过期后恢复尝试，成功后清除熔断键
    res3 = comment_service.run_comment_sync(
        conn, _job(queue.JOB_COMMENT_SYNC, work_3), adapter=ok_adapter, now=NOW + timedelta(minutes=361)
    )
    assert res3.request_info["comment_sync"]["reply_gap"] is False and len(ok_adapter.reply_calls) == 1
    assert conn.execute("SELECT 1 FROM app_settings WHERE key = %s", (comment_service.REPLIES_BACKOFF_KEY,)).fetchone() is None
