"""P1-F6 内容日历测试：默认月、分桶、时区、区间校验、改期移动、空区间。"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.topics import calendar_view


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _create_topic(client: TestClient, title: str, planned_date: str | None = None) -> str:
    body: dict = {"title_candidates": [title]}
    if planned_date:
        body["planned_date"] = planned_date
    resp = client.post("/api/topics", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_calendar_buckets_timezone_and_reschedule(conn, test_dsn):
    client = _client(test_dsn)
    t1 = _create_topic(client, "排期选题甲", "2026-12-10")
    t2 = _create_topic(client, "排期选题乙", "2026-12-31")
    t3 = _create_topic(client, "已发布选题丙", "2026-12-07")

    # 我的账号 + 我的作品（用于已发布选题带出关联作品标题）
    account_id = conn.execute(
        "INSERT INTO accounts (platform, platform_uid, role, status, build_status, nickname) "
        "VALUES ('douyin', 'p1_cal_me', 'me', 'active', 'ready', '日历测试号') RETURNING id::text"
    ).fetchone()[0]
    work_id = conn.execute(
        "INSERT INTO my_works (account_id, title, source) VALUES (%s, '我的作品标题', 'manual') RETURNING id::text",
        (account_id,),
    ).fetchone()[0]
    # 2026-12-05T16:30Z = 东八区 2026-12-06 00:30（UTC 日期与本地日期不同，用于验证时区归类）
    conn.execute(
        "UPDATE topics SET status = 'published', published_at = %s, my_work_id = %s WHERE id = %s",
        ("2026-12-05T16:30:00+00:00", work_id, t3),
    )

    resp = client.get("/api/topics/calendar", params={"start": "2026-12-01", "end": "2026-12-31"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["range"] == {"start": "2026-12-01", "end": "2026-12-31"}
    days = data["days"]
    assert len(days) == 31
    assert days[0]["date"] == "2026-12-01" and days[0]["weekday"] == 2 and days[0]["weekday_label"] == "周二"
    by_date = {d["date"]: d for d in days}
    assert [item["id"] for item in by_date["2026-12-10"]["scheduled"]] == [t1]
    assert by_date["2026-12-10"]["scheduled"][0]["title"] == "排期选题甲"
    assert by_date["2026-12-10"]["scheduled"][0]["status_label"]
    assert [item["id"] for item in by_date["2026-12-31"]["scheduled"]] == [t2]
    # 已发布按东八区日期（12-06）归桶，而不是 UTC 日期 12-05
    assert by_date["2026-12-05"]["published"] == []
    published = by_date["2026-12-06"]["published"]
    assert [item["id"] for item in published] == [t3]
    assert published[0]["my_work_title"] == "我的作品标题"
    assert published[0]["published_date"] == "2026-12-06"
    assert datetime.fromisoformat(published[0]["published_at"]) == datetime(2026, 12, 5, 16, 30, tzinfo=timezone.utc)
    # 排期在 12-07 的 t3 仍归 scheduled（planned_date 桶），已发布另归 published 桶
    assert [item["id"] for item in by_date["2026-12-07"]["scheduled"]] == [t3]
    assert data["totals"]["days"] == 31
    assert data["totals"]["scheduled"] == 3
    assert data["totals"]["published"] == 1
    assert data["totals"]["by_status"].get("backlog") == 2

    # 改期：t1 从 12-10 移到 12-20
    patch = client.patch(f"/api/topics/{t1}", json={"planned_date": "2026-12-20"})
    assert patch.status_code == 200, patch.text
    assert patch.json()["planned_date"] == "2026-12-20"
    after = client.get("/api/topics/calendar", params={"start": "2026-12-01", "end": "2026-12-31"}).json()
    after_map = {d["date"]: d for d in after["days"]}
    assert after_map["2026-12-10"]["scheduled"] == []
    assert [item["id"] for item in after_map["2026-12-20"]["scheduled"]] == [t1]

    # 清空排期后不再出现在 scheduled
    cleared = client.patch(f"/api/topics/{t1}", json={"planned_date": ""})
    assert cleared.status_code == 200, cleared.text
    after_clear = client.get("/api/topics/calendar", params={"start": "2026-12-01", "end": "2026-12-31"}).json()
    assert after_clear["totals"]["scheduled"] == 2


def test_calendar_default_month_uses_shanghai_time(conn):
    # 2026-11-30T17:00Z = 东八区 2026-12-01 01:00 → 默认月应为 2026-12
    result = calendar_view.get_calendar(conn, now=datetime(2026, 11, 30, 17, 0, tzinfo=timezone.utc))
    assert result["range"] == {"start": "2026-12-01", "end": "2026-12-31"}
    assert len(result["days"]) == 31
    assert result["totals"] == {"days": 31, "scheduled": 0, "published": 0, "by_status": {}}
    # 2026-02 闰年判断：2026 非闰年 28 天
    feb = calendar_view.get_calendar(conn, now=datetime(2026, 2, 15, tzinfo=timezone.utc))
    assert feb["range"] == {"start": "2026-02-01", "end": "2026-02-28"} and len(feb["days"]) == 28


def test_calendar_validation_and_empty_range(conn, test_dsn):
    client = _client(test_dsn)
    bad_cases = [
        {"start": "2026-13-01", "end": "2026-12-31"},
        {"start": "2026-12-01", "end": "2026/12/31"},
        {"start": "2026-12-31", "end": "2026-12-01"},
        {"start": "2026-12-01", "end": "2027-02-05"},  # 63 天 > 62
        {"start": "not-a-date"},
    ]
    for params in bad_cases:
        resp = client.get("/api/topics/calendar", params=params)
        assert resp.status_code == 400, f"{params} -> {resp.status_code} {resp.text}"
        assert resp.json()["error"]["code"] == "BAD_REQUEST"

    # 恰好 62 天：2026-12-01 ~ 2027-01-31
    ok = client.get("/api/topics/calendar", params={"start": "2026-12-01", "end": "2027-01-31"})
    assert ok.status_code == 200
    assert len(ok.json()["days"]) == 62
    # 空区间：补齐每天且列表为空
    empty = client.get("/api/topics/calendar", params={"start": "2027-03-01", "end": "2027-03-07"})
    assert empty.status_code == 200
    body = empty.json()
    assert len(body["days"]) == 7
    assert all(day["scheduled"] == [] and day["published"] == [] for day in body["days"])
    assert body["totals"] == {"days": 7, "scheduled": 0, "published": 0, "by_status": {}}
    assert body["days"][0]["weekday"] == 1 and body["days"][0]["weekday_label"] == "周一"