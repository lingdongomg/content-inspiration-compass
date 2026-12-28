"""P1-F4 周报与推送测试：周口径、五段 payload、幂等生成、推送渠道、任务与调度。"""

from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.jobs.queue import JobRow
from app.jobs.scheduler import enqueue_weekly_report_tick
from app.main import create_app
from app.reports import service as report_service
from app.reports.handler import run_weekly_report_job

NOW_MONDAY = datetime(2026, 12, 28, 0, 30, tzinfo=timezone.utc)  # 东八区 2026-12-28 周一 08:30


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def test_week_helpers_unit():
    assert report_service.week_bounds(date(2026, 12, 24)) == (date(2026, 12, 21), date(2026, 12, 27))
    assert report_service.parse_week_start("2026-12-24") == date(2026, 12, 21)
    assert report_service.parse_week_start(None, now=NOW_MONDAY) == date(2026, 12, 21)
    # 跨年：2026-01-01 周四所在周周一 2025-12-29
    assert report_service.week_bounds(date(2026, 1, 1)) == (date(2025, 12, 29), date(2026, 1, 4))
    with pytest.raises(report_service.ReportValidationError):
        report_service.parse_week_start("2026/12/21")
    with pytest.raises(report_service.ReportValidationError):
        report_service.parse_week_start(12345)


def _seed(conn):
    track_id = str(uuid4())
    conn.execute("INSERT INTO tracks (id, name) VALUES (%s, '家居赛道')", (track_id,))
    account_id = conn.execute(
        "INSERT INTO accounts (platform, platform_uid, track_id, nickname) VALUES ('douyin', 'd_rep', %s, '对标甲') RETURNING id::text",
        (track_id,),
    ).fetchone()[0]
    work_id = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, title, publish_time, rising_score, digg)
        VALUES ('douyin', 'w_rep', %s, '装修预算 5 万搞定', '2026-12-27T02:00:00+00:00', 97.5, 12000)
        RETURNING id::text
        """,
        (account_id,),
    ).fetchone()[0]
    # 热词（本周 2026-12-21）
    conn.execute(
        "INSERT INTO hot_words (track_id, platform, word, stat_week, mentions, growth, is_new) VALUES "
        "(%s, 'douyin', '装修预算', '2026-12-21', 50, 0.5, false), "
        "(%s, 'douyin', '小户型', '2026-12-21', 20, NULL, true), "
        "(%s, 'douyin', '旧词', '2026-12-14', 99, 0.1, false)",
        (track_id, track_id, track_id),
    )
    # 需求
    comment_id = conn.execute(
        "INSERT INTO comments (platform, platform_comment_id, work_id, content, digg_count, publish_time) "
        "VALUES ('douyin', 'c_rep', %s, '求装修预算表', 10, '2026-12-22T03:00:00+00:00') RETURNING id::text",
        (work_id,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO comment_demands (work_id, demand_text, demand_type, mention_count, representative_comment_id, comment_ids, created_at) "
        "VALUES (%s, '求装修预算表', 'tutorial', 3, %s, %s::uuid[], '2026-12-22T03:00:00+00:00')",
        (work_id, comment_id, [comment_id]),
    )
    # 选题：一条本周新建，一条更早创建但本周发布且关联我的作品
    my_work_id = conn.execute(
        "INSERT INTO my_works (account_id, title, publish_time) VALUES (%s, '我的装修视频', '2026-12-23T04:00:00+00:00') RETURNING id::text",
        (account_id,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO topics (title_candidates, status, created_at) VALUES (ARRAY['新选题'], 'planned', '2026-12-22T02:00:00+00:00')"
    )
    conn.execute(
        "INSERT INTO topics (title_candidates, status, created_at, published_at, my_work_id) "
        "VALUES (ARRAY['已发布选题'], 'published', '2026-12-10T02:00:00+00:00', '2026-12-23T04:00:00+00:00', %s)",
        (my_work_id,),
    )
    # 关键词命中（hot_items.matched_keyword）
    conn.execute(
        "INSERT INTO hot_items (platform, board_type, snapshot_at, rank, title, matched_keyword) VALUES "
        "('douyin', 'trending', '2026-12-22T01:00:00+00:00', 1, '装修预算话题', '装修'), "
        "('douyin', 'trending', '2026-12-23T01:00:00+00:00', 2, '装修预算攻略', '装修'), "
        "('douyin', 'trending', '2026-12-23T01:00:00+00:00', 3, '小户型收纳', '小户型'), "
        "('douyin', 'trending', '2026-12-14T01:00:00+00:00', 1, '上周命中', '装修')"
    )
    return {"track_id": track_id, "work_id": work_id}


def test_generate_weekly_report_payload_and_idempotent(conn, test_dsn):
    seed = _seed(conn)
    client = _client(test_dsn)

    resp = client.post("/api/reports/weekly/generate", json={"week_start": "2026-12-25"})
    assert resp.status_code == 201, resp.text
    report = resp.json()
    assert report["week_start"] == "2026-12-21" and report["week_end"] == "2026-12-27"
    assert report["created"] is True
    payload = report["payload"]
    assert set(payload) == {"hot_words", "rising_works", "demands", "topics", "keyword_hits"}

    assert [w["word"] for w in payload["hot_words"]] == ["装修预算", "小户型"]
    assert payload["hot_words"][1]["is_new"] is True and payload["hot_words"][1]["growth"] is None
    assert payload["hot_words"][0]["mentions"] == 50 and payload["hot_words"][0]["growth"] == 0.5

    assert len(payload["rising_works"]) == 1
    rising = payload["rising_works"][0]
    assert rising["work_id"] == seed["work_id"] and rising["title"] == "装修预算 5 万搞定"
    assert rising["rising_score"] == 97.5 and rising["account_nickname"] == "对标甲"

    assert len(payload["demands"]) == 1
    demand = payload["demands"][0]
    assert demand["label"] == "求装修预算表" and demand["demand_type"] == "tutorial"
    assert demand["demand_type_label"] == "求教程" and demand["mention_count"] == 3 and demand["work_count"] == 1

    topics = payload["topics"]
    assert topics["created_count"] == 1 and topics["status_counts"] == {"planned": 1}
    assert topics["published_count"] == 1
    assert topics["published"][0]["title"] == "已发布选题"
    assert topics["published"][0]["my_work_title"] == "我的装修视频"

    assert payload["keyword_hits"][0] == {"keyword": "装修", "hits": 2}
    assert {item["keyword"]: item["hits"] for item in payload["keyword_hits"]} == {"装修": 2, "小户型": 1}
    assert "灵感罗盘周报 2026-12-21 ~ 2026-12-27" in report["summary"]
    assert "装修预算" in report["summary"] and "发布 1 篇" in report["summary"]
    assert len(report["summary"]) <= report_service.SUMMARY_MAX_CHARS
    assert report["deliveries"] == [] and report["status"] == "generated"

    # 幂等：重复生成同一周不新增行，仍 200 且 created=false
    again = client.post("/api/reports/weekly/generate", json={"week_start": "2026-12-21"})
    assert again.status_code == 200, again.text
    assert again.json()["created"] is False
    assert again.json()["id"] == report["id"]
    assert conn.execute("SELECT count(*) FROM weekly_reports").fetchone()[0] == 1

    # 列表 / 详情 / 404 / 参数校验
    items = client.get("/api/reports/weekly").json()["items"]
    assert len(items) == 1 and items[0]["week_start"] == "2026-12-21" and items[0]["last_delivery"] is None
    detail = client.get("/api/reports/weekly/2026-12-25")
    assert detail.status_code == 200 and detail.json()["id"] == report["id"]
    assert client.get("/api/reports/weekly/2026-12-14").status_code == 404
    assert client.get("/api/reports/weekly/not-a-date").status_code == 400


def test_generate_default_last_week(conn, test_dsn, monkeypatch):
    # 不传 week_start 时按当前时间取上周：直接用 service 层传固定 now 验证
    report, created = report_service.generate_weekly_report(conn, week_start=None, now=NOW_MONDAY)
    assert created is True
    assert report["week_start"] == "2026-12-21" and report["week_end"] == "2026-12-27"
    assert report["payload"]["hot_words"] == [] and report["payload"]["rising_works"] == []
    assert "本周暂无热词数据" in report["summary"]
    # API 缺省（当前系统时间 2026-12-28）也生成上一自然周
    resp = _client(test_dsn).post("/api/reports/weekly/generate")
    assert resp.status_code in (200, 201), resp.text
    assert resp.json()["week_start"] == "2026-12-21"


def test_push_channels_feishu_only_and_failure(conn, test_dsn, monkeypatch):
    _seed(conn)
    client = _client(test_dsn)
    generated = client.post("/api/reports/weekly/generate", json={"week_start": "2026-12-21"}).json()
    assert generated["week_start"] == "2026-12-21"

    calls = []

    def fake_opener(url, payload, timeout):
        calls.append((url, payload))
        if "fail" in url:
            return 500, "internal error"
        return 200, '{"code":0,"msg":"success"}'

    monkeypatch.setattr(report_service, "_default_opener", fake_opener)
    monkeypatch.setenv("REPORT_FEISHU_WEBHOOK", "https://open.feishu.cn/open-apis/bot/v2/hook/abc")
    monkeypatch.delenv("REPORT_WECOM_WEBHOOK", raising=False)

    resp = client.post("/api/reports/weekly/2026-12-21/push", json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    statuses = {item["channel"]: item["status"] for item in body["results"]}
    assert statuses == {"feishu": "sent", "wecom": "skipped"}
    assert len(calls) == 1
    url, payload = calls[0]
    assert url.endswith("/abc")
    assert payload["msg_type"] == "text" and payload["content"]["text"] == generated["summary"]
    assert len(body["deliveries"]) == 2
    assert body["deliveries"][0]["channel"] == "feishu" and body["deliveries"][0]["status"] == "sent"

    detail = client.get("/api/reports/weekly/2026-12-21").json()
    assert detail["status"] == "pushed" and len(detail["deliveries"]) == 2
    listed = client.get("/api/reports/weekly").json()["items"][0]
    assert listed["last_delivery"]["channel"] == "wecom" and listed["last_delivery"]["status"] == "skipped"

    # 飞书返回 500 → failed，原因不泄露 webhook 地址；其他渠道不受影响
    monkeypatch.setenv("REPORT_FEISHU_WEBHOOK", "https://open.feishu.cn/fail/hook/secret-token")
    monkeypatch.setenv("REPORT_WECOM_WEBHOOK", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=wecom-key")
    failed = client.post("/api/reports/weekly/2026-12-21/push", json={"channels": ["feishu", "wecom"]})
    assert failed.status_code == 200, failed.text
    by_channel = {item["channel"]: item for item in failed.json()["results"]}
    assert by_channel["feishu"]["status"] == "failed"
    assert "secret-token" not in by_channel["feishu"]["detail"]
    assert "HTTP 500" in by_channel["feishu"]["detail"]
    assert by_channel["wecom"]["status"] == "sent"
    wecom_payload = [payload for url, payload in calls if "qyapi" in url][-1]
    assert wecom_payload["msgtype"] == "markdown" and wecom_payload["markdown"]["content"] == generated["summary"]

    # 错误路径
    assert client.post("/api/reports/weekly/2026-12-21/push", json={"channels": ["dingtalk"]}).status_code == 400
    assert client.post("/api/reports/weekly/2026-12-21/push", json={"channels": []}).status_code == 400
    assert client.post("/api/reports/weekly/2026-12-14/push", json={"channels": ["feishu"]}).status_code == 404


def test_weekly_report_job_handler_and_scheduler(conn, test_dsn):
    _seed(conn)
    job = JobRow(
        id=str(uuid4()),
        job_type="weekly_report",
        target_type="all",
        target_id="*",
        dedupe_key="weekly_report:2026-12-21",
        priority=8,
        status="running",
        attempts=1,
        max_attempts=3,
        scheduled_for=None,
        started_at=None,
        finished_at=None,
        last_error=None,
        payload={"week_start": "2026-12-21", "auto_push": True},
        adapter=None,
    )
    calls = []

    def fake_opener(url, payload, timeout):
        calls.append((url, payload))
        return 200, '{"errcode":0,"errmsg":"ok"}'

    result = run_weekly_report_job(
        conn,
        job,
        opener=fake_opener,
        settings={
            "REPORT_FEISHU_WEBHOOK": "",
            "REPORT_WECOM_WEBHOOK": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=k",
        },
    )
    assert result.items_count == 1 and result.adapter == "weekly_report"
    assert len(calls) == 1 and "qyapi" in calls[0][0] and calls[0][1]["msgtype"] == "markdown"
    row = conn.execute("SELECT payload, deliveries FROM weekly_reports WHERE week_start = '2026-12-21'").fetchone()
    assert row[0]["topics"]["published_count"] == 1
    assert len(row[1]) == 1 and row[1][0]["channel"] == "wecom" and row[1][0]["status"] == "sent"

    # 未配置任何 webhook 时只生成不推送
    job2 = JobRow(**{**job.__dict__, "payload": {"week_start": "2026-12-14", "auto_push": True}})
    run_weekly_report_job(conn, job2, opener=fake_opener, settings={"REPORT_FEISHU_WEBHOOK": "", "REPORT_WECOM_WEBHOOK": ""})
    assert conn.execute("SELECT deliveries FROM weekly_reports WHERE week_start = '2026-12-14'").fetchone()[0] == []

    # 调度器：周一 08:30 入队上周周报，重复入队幂等
    job_id = enqueue_weekly_report_tick(conn, now=NOW_MONDAY)
    assert job_id is not None
    row = conn.execute("SELECT job_type, target_type, dedupe_key, payload FROM collection_jobs WHERE id = %s", (job_id,)).fetchone()
    assert row[0] == "weekly_report" and row[1] == "all"
    assert row[2] == "weekly_report:2026-12-21" and row[3]["week_start"] == "2026-12-21" and row[3]["auto_push"] is True
    assert enqueue_weekly_report_tick(conn, now=NOW_MONDAY) is None