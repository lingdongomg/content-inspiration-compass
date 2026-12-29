"""P1-F3 需求聚合测试：相似合并、赛道过滤、时间窗口、周趋势、空数据、转灵感。"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.config import Settings
from app.demands.aggregation import is_similar, normalize_text
from app.main import create_app

SHANGHAI = ZoneInfo("Asia/Shanghai")


def _week_start_of(dt: datetime) -> str:
    """UTC 时间 → 其东八区所在周的周一（YYYY-MM-DD），用于动态断言周趋势分桶。"""
    local = dt.astimezone(SHANGHAI)
    return (local.date() - timedelta(days=local.weekday())).isoformat()


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def test_normalize_and_similarity_unit():
    left = normalize_text("求详细装修预算表")
    right = normalize_text("求一份装修预算表")
    assert left == "详细装修预算表" and right == "装修预算表"
    assert is_similar(left, right)
    assert not is_similar(normalize_text("求美食教程"), normalize_text("装修多少钱"))
    # 二元组 Jaccard ≥ 0.45 也命中（非子串）：6/10 = 0.6
    assert is_similar("装修预算表超全攻略", "装修预算表超全清单")
    assert not is_similar("装修预算表怎么列", "装修预算表如何列")  # 4/10 = 0.4 < 0.45 且非子串


def _seed(conn):
    t1 = str(uuid4())
    t2 = str(uuid4())
    conn.execute("INSERT INTO tracks (id, name) VALUES (%s, '家居赛道'), (%s, '美食赛道')", (t1, t2))
    a1 = conn.execute(
        "INSERT INTO accounts (platform, platform_uid, track_id, nickname) VALUES ('douyin', 'd_a1', %s, '对标甲') RETURNING id::text",
        (t1,),
    ).fetchone()[0]
    a2 = conn.execute(
        "INSERT INTO accounts (platform, platform_uid, track_id, nickname) VALUES ('douyin', 'd_a2', %s, '对标乙') RETURNING id::text",
        (t1,),
    ).fetchone()[0]
    a3 = conn.execute(
        "INSERT INTO accounts (platform, platform_uid, track_id, nickname) VALUES ('douyin', 'd_a3', %s, '美食丙') RETURNING id::text",
        (t2,),
    ).fetchone()[0]
    w1 = conn.execute(
        "INSERT INTO works (platform, platform_work_id, account_id, title) VALUES ('douyin', 'w_a', %s, '装修预算表') RETURNING id::text",
        (a1,),
    ).fetchone()[0]
    w2 = conn.execute(
        "INSERT INTO works (platform, platform_work_id, account_id, title) VALUES ('douyin', 'w_b', %s, '装修避坑') RETURNING id::text",
        (a2,),
    ).fetchone()[0]
    w3 = conn.execute(
        "INSERT INTO works (platform, platform_work_id, account_id, title) VALUES ('douyin', 'w_c', %s, '家常菜') RETURNING id::text",
        (a3,),
    ).fetchone()[0]

    def add_comment(work_id: str, pid: str, content: str, digg: int, publish: str) -> str:
        return conn.execute(
            "INSERT INTO comments (platform, platform_comment_id, work_id, content, digg_count, publish_time) "
            "VALUES ('douyin', %s, %s, %s, %s, %s) RETURNING id::text",
            (pid, work_id, content, digg, publish),
        ).fetchone()[0]

    # 时间相对「当前时刻」构造，保证任意日期/星期运行都落在同一窗口语义内：
    # - 3 天前：近 30 天内、近 24h 外（周趋势里可能落在上周或本周，断言按实际周桶动态核对）
    # - 1 小时前：近 24h 内（days=1 窄窗口命中）
    # - 70 天前：30 天窗口外、180 天窗口内
    now = datetime.now(timezone.utc)
    t_prev = (now - timedelta(days=3)).isoformat()
    t_recent = (now - timedelta(hours=1)).isoformat()
    t_old = (now - timedelta(days=70)).isoformat()

    c1 = add_comment(w1, "c_1", "求详细装修预算表", 10, t_prev)
    c2 = add_comment(w2, "c_2", "求一份装修预算表", 30, t_recent)
    c3 = add_comment(w1, "c_3", "为什么装修会超预算", 5, t_recent)
    c4 = add_comment(w3, "c_4", "求美食教程", 8, t_recent)
    c_old = add_comment(w1, "c_old", "求旧装修教程", 1, t_old)

    def add_demand(work_id: str, text: str, dtype: str, mention: int, cid: str, cids: list[str], created: str):
        conn.execute(
            "INSERT INTO comment_demands (work_id, demand_text, demand_type, mention_count, representative_comment_id, comment_ids, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s::uuid[], %s)",
            (work_id, text, dtype, mention, cid, cids, created),
        )

    add_demand(w1, "求详细装修预算表", "tutorial", 1, c1, [c1], t_prev)
    add_demand(w2, "求一份装修预算表", "tutorial", 2, c2, [c2], t_recent)
    add_demand(w1, "为什么装修会超预算", "reason", 2, c3, [c3], t_recent)
    add_demand(w3, "求美食教程", "tutorial", 1, c4, [c4], t_recent)
    add_demand(w1, "求旧装修教程", "tutorial", 1, c_old, [c_old], t_old)
    return {
        "t1": t1,
        "t2": t2,
        "w1": w1,
        "w2": w2,
        "c1": c1,
        "c2": c2,
        "c3": c3,
        "c4": c4,
        "now": now,
        "t_c1": now - timedelta(days=3),
        "t_c2": now - timedelta(hours=1),
        "t_c3": now - timedelta(hours=1),
    }


def test_aggregate_merges_similar_and_isolates_track_and_window(conn, test_dsn):
    seed = _seed(conn)
    client = _client(test_dsn)

    resp = client.get("/api/demands/aggregate", params={"track_id": seed["t1"], "days": 30, "limit": 20})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["totals"]["days"] == 30
    assert body["totals"]["demands"] == 3  # 旧需求（11-01）与美食赛道均不在窗口/赛道内
    assert body["totals"]["works"] == 2
    assert body["totals"]["clusters"] == 2
    assert len(body["clusters"]) == 2

    first, second = body["clusters"]
    assert first["demand_type"] == "tutorial" and first["mention_count"] == 3 and first["work_count"] == 2
    # 标签取簇内 digg 更高的原句（c2 digg=30 > c1 digg=10）
    assert first["label"] == "求一份装修预算表"
    assert first["demand_type_label"] == "求教程"
    works = first["works"]
    assert {w["work_id"] for w in works} == {seed["w1"], seed["w2"]}
    w2_entry = next(w for w in works if w["work_id"] == seed["w2"])
    assert w2_entry["title"] == "装修避坑" and w2_entry["mention_count"] == 2
    assert first["sample_comment_ids"][0] == seed["c2"]
    assert {c["comment_id"] for c in first["sample_comments"]} == {seed["c1"], seed["c2"]}
    trend = first["weekly_trend"]
    assert len(trend) == 8
    week_starts = [item["week_start"] for item in trend]
    assert week_starts == sorted(week_starts)
    assert week_starts[-1] == _week_start_of(seed["now"])
    # 按种子时间实际所在周桶动态核对（3 天前 + 1 小时前的两条教程需求）
    expected_tutorial = Counter({_week_start_of(seed["t_c1"]): 1})
    expected_tutorial[_week_start_of(seed["t_c2"])] += 2
    actual_tutorial = {item["week_start"]: item["mentions"] for item in trend if item["mentions"]}
    assert actual_tutorial == dict(expected_tutorial)

    assert second["demand_type"] == "reason" and second["mention_count"] == 2 and second["label"] == "为什么装修会超预算"
    assert {item["week_start"]: item["mentions"] for item in second["weekly_trend"] if item["mentions"]} == {
        _week_start_of(seed["t_c3"]): 2
    }

    # 另一个赛道只见自己的需求
    other = client.get("/api/demands/aggregate", params={"track_id": seed["t2"]}).json()
    assert other["totals"]["demands"] == 1 and other["totals"]["clusters"] == 1
    assert other["clusters"][0]["label"] == "求美食教程"

    # 不传 track 时聚合所有赛道；days=180 包含旧需求
    no_track = client.get("/api/demands/aggregate").json()
    assert no_track["totals"]["demands"] == 4 and no_track["totals"]["clusters"] == 3
    wide = client.get("/api/demands/aggregate", params={"days": 180, "track_id": seed["t1"]}).json()
    assert wide["totals"]["demands"] == 4
    # 短窗口（days=1）只剩近 24h 内的需求（1 小时前的 2 条；3 天前与 70 天前均在窗口外）
    narrow = client.get("/api/demands/aggregate", params={"days": 1, "track_id": seed["t1"], "limit": 1}).json()
    assert narrow["totals"]["demands"] == 2 and len(narrow["clusters"]) == 1
    assert narrow["totals"]["clusters"] == 1

    # 参数校验
    bad_track = client.get("/api/demands/aggregate", params={"track_id": "not-a-uuid"})
    assert bad_track.status_code == 400
    assert client.get("/api/demands/aggregate", params={"days": 0}).status_code == 422
    assert client.get("/api/demands/aggregate", params={"limit": 101}).status_code == 422


def test_demand_trend_buckets_and_empty(conn, test_dsn):
    client = _client(test_dsn)
    empty = client.get("/api/demands/aggregate").json()
    assert empty["clusters"] == [] and empty["totals"] == {"demands": 0, "works": 0, "clusters": 0, "days": 30}
    empty_trend = client.get("/api/demands/trend", params={"weeks": 3}).json()
    assert len(empty_trend["weeks"]) == 3
    assert all(w["total"] == 0 for w in empty_trend["weeks"])

    seed = _seed(conn)
    trend = client.get("/api/demands/trend", params={"track_id": seed["t1"], "weeks": 2})
    assert trend.status_code == 200, trend.text
    weeks = trend.json()["weeks"]
    cur_week = _week_start_of(seed["now"])
    prev_week = (datetime.fromisoformat(cur_week) - timedelta(days=7)).date().isoformat()
    assert [w["week_start"] for w in weeks] == [prev_week, cur_week]
    # 按种子时间动态归桶：c1（3 天前）与 c2/c3（1 小时前）可能同周也可能跨周；total 为 mention_count 之和
    expected = {prev_week: Counter(), cur_week: Counter()}
    expected[_week_start_of(seed["t_c1"])]["tutorial"] += 1
    expected[_week_start_of(seed["t_c2"])]["tutorial"] += 2
    expected[_week_start_of(seed["t_c3"])]["reason"] += 2
    for week in weeks:
        exp = expected[week["week_start"]]
        assert week["total"] == sum(exp.values())
        assert week["by_type"]["tutorial"] == exp["tutorial"]
        assert week["by_type"]["reason"] == exp["reason"]
    assert sum(w["total"] for w in weeks) == 5
    assert set(weeks[0]["by_type"]) == {"tutorial", "link", "review", "same_style", "reason", "other"}
    # weeks=8 时更早的空周补 0（70 天前的旧需求在 8 周窗口外；上周/本周共 5 次提及）
    eight = client.get("/api/demands/trend", params={"track_id": seed["t1"]}).json()["weeks"]
    assert len(eight) == 8 and all(w["total"] == 0 for w in eight[:-2])
    assert sum(w["total"] for w in eight) == 5
    assert client.get("/api/demands/trend", params={"weeks": 27}).status_code == 422
    assert client.get("/api/demands/trend", params={"track_id": "bad"}).status_code == 400


def test_demand_cluster_to_inspiration_idempotent(conn, test_dsn):
    seed = _seed(conn)
    client = _client(test_dsn)
    resp = client.post("/api/demands/clusters/to-inspiration", json={
        "comment_id": seed["c2"],
        "demand_text": "求一份装修预算表",
        "track_id": seed["t1"],
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["created"] is True
    card = body["inspiration"]
    assert card["source_type"] == "comment" and card["source_id"] == seed["c2"]
    assert card["excerpt"] == "求一份装修预算表" and card["insight_type"] == "demand"
    assert card["track_id"] == seed["t1"]
    assert "赛道需求" in card["tags"] and "求教程" in card["tags"]

    again = client.post("/api/demands/clusters/to-inspiration", json={
        "comment_id": seed["c2"], "demand_text": "求一份装修预算表",
    }).json()
    assert again["created"] is False and again["inspiration"]["id"] == card["id"]
    assert conn.execute("SELECT count(*) FROM inspirations WHERE source_type = 'comment'").fetchone()[0] == 1

    # 仅给 demand_text 时按 comment_demands.demand_text 反查代表评论
    by_text = client.post("/api/demands/clusters/to-inspiration", json={"demand_text": "为什么装修会超预算"})
    assert by_text.status_code == 200, by_text.text
    assert by_text.json()["created"] is True
    assert by_text.json()["inspiration"]["source_id"] == seed["c3"]
    assert "问原因" in by_text.json()["inspiration"]["tags"]

    # 错误路径
    missing = client.post("/api/demands/clusters/to-inspiration", json={})
    assert missing.status_code == 400
    unknown_text = client.post("/api/demands/clusters/to-inspiration", json={"demand_text": "不存在的需求文本"})
    assert unknown_text.status_code == 400
    ghost = client.post("/api/demands/clusters/to-inspiration", json={"comment_id": str(uuid4()), "demand_text": "x"})
    assert ghost.status_code == 404
    bad_track = client.post("/api/demands/clusters/to-inspiration", json={"comment_id": seed["c2"], "track_id": "nope"})
    assert bad_track.status_code == 400