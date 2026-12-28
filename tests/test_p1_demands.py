"""P1-F3 需求聚合测试：相似合并、赛道过滤、时间窗口、周趋势、空数据、转灵感。"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from app.config import Settings
from app.demands.aggregation import is_similar, normalize_text
from app.main import create_app

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)  # 东八区 2026-12-28 20:00（周一）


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

    c1 = add_comment(w1, "c_1", "求详细装修预算表", 10, "2026-12-27T10:00:00+00:00")  # 上周（东八区 12-27 周日）
    c2 = add_comment(w2, "c_2", "求一份装修预算表", 30, "2026-12-28T02:00:00+00:00")  # 本周一
    c3 = add_comment(w1, "c_3", "为什么装修会超预算", 5, "2026-12-28T03:00:00+00:00")
    c4 = add_comment(w3, "c_4", "求美食教程", 8, "2026-12-28T03:00:00+00:00")
    c_old = add_comment(w1, "c_old", "求旧装修教程", 1, "2026-11-01T03:00:00+00:00")

    def add_demand(work_id: str, text: str, dtype: str, mention: int, cid: str, cids: list[str], created: str):
        conn.execute(
            "INSERT INTO comment_demands (work_id, demand_text, demand_type, mention_count, representative_comment_id, comment_ids, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s::uuid[], %s)",
            (work_id, text, dtype, mention, cid, cids, created),
        )

    add_demand(w1, "求详细装修预算表", "tutorial", 1, c1, [c1], "2026-12-27T10:00:00+00:00")
    add_demand(w2, "求一份装修预算表", "tutorial", 2, c2, [c2], "2026-12-28T02:00:00+00:00")
    add_demand(w1, "为什么装修会超预算", "reason", 2, c3, [c3], "2026-12-28T03:00:00+00:00")
    add_demand(w3, "求美食教程", "tutorial", 1, c4, [c4], "2026-12-28T03:00:00+00:00")
    add_demand(w1, "求旧装修教程", "tutorial", 1, c_old, [c_old], "2026-11-01T03:00:00+00:00")
    return {"t1": t1, "t2": t2, "w1": w1, "w2": w2, "c1": c1, "c2": c2, "c3": c3, "c4": c4}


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
    assert trend[-1]["week_start"] == "2026-12-28" and trend[-1]["mentions"] == 2
    assert trend[-2]["week_start"] == "2026-12-21" and trend[-2]["mentions"] == 1

    assert second["demand_type"] == "reason" and second["mention_count"] == 2 and second["label"] == "为什么装修会超预算"
    assert second["weekly_trend"][-1]["mentions"] == 2

    # 另一个赛道只见自己的需求
    other = client.get("/api/demands/aggregate", params={"track_id": seed["t2"]}).json()
    assert other["totals"]["demands"] == 1 and other["totals"]["clusters"] == 1
    assert other["clusters"][0]["label"] == "求美食教程"

    # 不传 track 时聚合所有赛道；days=180 包含旧需求
    no_track = client.get("/api/demands/aggregate").json()
    assert no_track["totals"]["demands"] == 4 and no_track["totals"]["clusters"] == 3
    wide = client.get("/api/demands/aggregate", params={"days": 180, "track_id": seed["t1"]}).json()
    assert wide["totals"]["demands"] == 4
    # 短窗口（days=1）只剩 12-28 当天的需求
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
    assert [w["week_start"] for w in weeks] == ["2026-12-21", "2026-12-28"]
    assert weeks[0]["total"] == 1 and weeks[0]["by_type"]["tutorial"] == 1
    assert weeks[1]["total"] == 4 and weeks[1]["by_type"]["tutorial"] == 2 and weeks[1]["by_type"]["reason"] == 2
    assert set(weeks[0]["by_type"]) == {"tutorial", "link", "review", "same_style", "reason", "other"}
    # weeks=8 时更早的空周补 0
    eight = client.get("/api/demands/trend", params={"track_id": seed["t1"]}).json()["weeks"]
    assert len(eight) == 8 and all(w["total"] == 0 for w in eight[:-2])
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