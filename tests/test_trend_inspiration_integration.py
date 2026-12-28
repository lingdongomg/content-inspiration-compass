"""T4-F5 热榜条目 / 自建榜作品一键转灵感集成测试（统一灵感服务 + 来源回溯）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

NOW = datetime(2026, 12, 27, 17, 0, 0, tzinfo=timezone.utc)  # 上海时间 2026-12-28 01:00


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _insert_hot_item(conn, *, board_type="trending", snapshot_at=NOW, rank=1, title: str, item_url: str | None = None, matched_keyword: str | None = None) -> int:
    row = conn.execute(
        """
        INSERT INTO hot_items (platform, board_type, snapshot_at, rank, title, heat, category, item_url, matched_keyword, raw)
        VALUES ('douyin', %s, %s, %s, %s, 100000, '生活', %s, %s, '{}'::jsonb)
        RETURNING id
        """,
        (board_type, snapshot_at, rank, title, item_url, matched_keyword),
    ).fetchone()
    return int(row[0])


def _insert_board_work(conn, *, title: str, description: str, share_url: str | None) -> str:
    track = conn.execute("INSERT INTO tracks (name) VALUES ('灵感测试赛道') RETURNING id::text").fetchone()[0]
    account = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, status, build_status, track_id)
        VALUES ('douyin', 'ti_acc', '灵感测试账号', 30000, 'benchmark', 'active', 'ready', %s) RETURNING id::text
        """,
        (track,),
    ).fetchone()[0]
    now = datetime.now(timezone.utc)
    row = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, title, description, hashtags, publish_time, share_url,
                           digg, comment_count, collect_count, share_count, engagement, interaction_rate,
                           viral_index, rising_score, is_viral, is_rising, is_low_fan_viral, metric_version, metrics_computed_at)
        VALUES ('douyin', 'ti_work_1', %s, %s, %s, ARRAY['家装'], %s, %s, 900, 60, 300, 40, 1300, 0.0433, 95.5, 96.0, true, true, true, 1, %s)
        RETURNING id::text
        """,
        (account, title, description, now - timedelta(hours=2), share_url, now),
    ).fetchone()
    return str(row[0])


# --------------------------------------------------------------------------- 热榜条目 → 灵感卡


def test_hot_item_inspiration_source_fields_dedup_and_fallback_link(conn, test_dsn):
    client = _client(test_dsn)
    item_a = _insert_hot_item(
        conn, rank=1, title="家装避坑指南：预算翻倍的五个细节",
        item_url="https://www.douyin.com/hot/123", matched_keyword="家装避坑",
    )
    item_b = _insert_hot_item(conn, rank=2, title="小户型收纳的十个隐藏空间", item_url=None, matched_keyword="小户型")

    # 有原文链接：source_url 取 item_url，excerpt 取标题
    first = client.post("/api/inspirations", json={"source_type": "hot_item", "source_id": str(item_a)})
    assert first.status_code == 201, first.text
    card = first.json()
    assert card["created"] is True and card["duplicate"] is False
    assert card["source_type"] == "hot_item" and card["source_id"] == str(item_a)
    assert card["excerpt"] == "家装避坑指南：预算翻倍的五个细节"
    assert card["source_url"] == "https://www.douyin.com/hot/123"
    assert card["insight_type"] == "topic" and card["status"] == "new"
    assert card["id"] and card["created_at"] is not None

    # 重复点击：200 返回同一张卡（duplicate），不产生新行
    again = client.post("/api/inspirations", json={"source_type": "hot_item", "source_id": str(item_a)})
    assert again.status_code == 200
    assert again.json()["id"] == card["id"] and again.json()["created"] is False and again.json()["duplicate"] is True
    assert conn.execute("SELECT count(*) FROM inspirations WHERE source_type = 'hot_item' AND source_id = %s", (str(item_a),)).fetchone()[0] == 1

    # 同一热榜条目换一种灵感类型 → 允许新建（与作品卡一致：去重键含 insight_type）
    other = client.post(
        "/api/inspirations",
        json={"source_type": "hot_item", "source_id": str(item_a), "insight_type": "hook", "my_judgment": "前 3 秒抛预算"},
    )
    assert other.status_code == 201 and other.json()["id"] != card["id"]
    assert other.json()["insight_type"] == "hook" and other.json()["my_judgment"] == "前 3 秒抛预算"
    assert conn.execute("SELECT count(*) FROM inspirations WHERE source_type = 'hot_item' AND source_id = %s", (str(item_a),)).fetchone()[0] == 2

    # 无 item_url：source_url 回链站内热榜看板对应批次（本地日 + 槽位时间），可定位回该批次
    fallback = client.post("/api/inspirations", json={"source_type": "hot_item", "source_id": str(item_b)})
    assert fallback.status_code == 201, fallback.text
    fb = fallback.json()
    expected_url = "/trends?" + urlencode({"tab": "hot", "date": "2026-12-28", "slot": NOW.isoformat()})
    assert fb["excerpt"] == "小户型收纳的十个隐藏空间"
    assert fb["source_url"] == expected_url
    assert fb["source_url"].startswith("/trends?tab=hot&date=2026-12-28&slot=")

    # 合法摘录可覆盖标题；显式 source_url 可覆盖默认值
    custom = client.post(
        "/api/inspirations",
        json={
            "source_type": "hot_item", "source_id": str(item_b), "insight_type": "golden_line",
            "excerpt": "这 10 个隐藏空间太实用了", "source_url": "https://example.com/custom",
        },
    )
    assert custom.status_code == 201
    assert custom.json()["excerpt"] == "这 10 个隐藏空间太实用了"
    assert custom.json()["source_url"] == "https://example.com/custom"

    # 错误与校验：不存在的条目 / 非数字来源 / 缺 source_id / 非法类型
    assert client.post("/api/inspirations", json={"source_type": "hot_item", "source_id": "999999999"}).status_code == 404
    assert client.post("/api/inspirations", json={"source_type": "hot_item", "source_id": "not-a-number"}).status_code == 404
    missing = client.post("/api/inspirations", json={"source_type": "hot_item"})
    assert missing.status_code == 400 and missing.json()["error"]["code"] == "BAD_REQUEST"
    assert client.post("/api/inspirations", json={"source_type": "hot_item", "source_id": str(item_a), "insight_type": "bogus"}).status_code == 422
    assert client.post("/api/inspirations", json={"source_type": "bogus", "source_id": "1"}).status_code == 422


# --------------------------------------------------------------------------- 自建榜作品 → 灵感卡


def test_work_board_item_inspiration_marks_work_and_board_flag(conn, test_dsn):
    client = _client(test_dsn)
    work_id = _insert_board_work(
        conn,
        title="三万元改造 89㎡ 老破小",
        description="没有请设计师，自己画图找工长，总花费 3.1 万 #老破小 #改造",
        share_url="https://www.douyin.com/video/ti_work_1",
    )

    # 转灵感前：起飞榜卡片 has_inspiration=false
    before = client.get("/api/trend-boards/rising")
    assert before.status_code == 200
    before_work = next(item["work"] for item in before.json()["items"] if item["work"]["id"] == work_id)
    assert before_work["has_inspiration"] is False and before_work["inspiration_id"] is None
    assert before_work["analysis_mark"] == "none"

    # 一键转灵感（source_type=work）：摘录取作品文案、source_url 取作品链接、回填 analysis_mark=referenced
    created = client.post(f"/api/works/{work_id}/inspiration", json={"insight_type": "topic"})
    assert created.status_code == 201, created.text
    card = created.json()
    assert card["source_type"] == "work" and card["source_id"] == work_id
    assert card["excerpt"].startswith("没有请设计师，自己画图找工长")
    assert card["source_url"] == "https://www.douyin.com/video/ti_work_1"
    assert card["work_marks"] == {"is_favorited": False, "analysis_mark": "referenced"}

    # 榜单卡片同步可见（has_inspiration / inspiration_id / 拆解标记）
    after = client.get("/api/trend-boards/rising")
    after_work = next(item["work"] for item in after.json()["items"] if item["work"]["id"] == work_id)
    assert after_work["has_inspiration"] is True and after_work["inspiration_id"] == card["id"]
    assert after_work["analysis_mark"] == "referenced"
    assert conn.execute("SELECT analysis_mark FROM works WHERE id = %s", (work_id,)).fetchone()[0] == "referenced"

    # 重复点击：200 返回已有卡（duplicate），不新增行
    again = client.post(f"/api/works/{work_id}/inspiration", json={"insight_type": "topic"})
    assert again.status_code == 200
    assert again.json()["id"] == card["id"] and again.json()["created"] is False and again.json()["duplicate"] is True
    assert conn.execute("SELECT count(*) FROM inspirations WHERE source_type = 'work' AND source_id = %s", (work_id,)).fetchone()[0] == 1

    # 同一作品换类型（hook）→ 新卡（与热榜条目、热词共用同一套去重策略）
    hook = client.post(f"/api/works/{work_id}/inspiration", json={"insight_type": "hook", "excerpt": "3 万改造老破小"})
    assert hook.status_code == 201 and hook.json()["id"] != card["id"] and hook.json()["excerpt"] == "3 万改造老破小"
    assert conn.execute("SELECT count(*) FROM inspirations WHERE source_type = 'work' AND source_id = %s", (work_id,)).fetchone()[0] == 2


def test_unified_inspiration_dedup_key_spans_sources_independently(conn, test_dsn):
    """三类来源（work / hot_item / hot_word）共用统一创建服务：同来源同类型去重，不同来源互不影响。"""
    client = _client(test_dsn)
    work_id = _insert_board_work(conn, title="灵感去重作品", description="统一灵感服务去重验证", share_url=None)
    item_id = _insert_hot_item(conn, rank=1, title="灵感去重热榜条目", item_url=None)
    conn.execute(
        """
        INSERT INTO hot_words (track_id, platform, word, stat_week, mentions, prev_mentions, growth, is_new, source, sample_work_ids)
        SELECT a.track_id, 'douyin', '阳台书房', DATE '2026-12-21', 4, 0, NULL, true, 'title', ARRAY[%s::uuid]
        FROM works w JOIN accounts a ON a.id = w.account_id WHERE w.id = %s
        """,
        (work_id, work_id),
    )
    results = {
        "work": client.post(f"/api/works/{work_id}/inspiration", json={}),
        "hot_item": client.post("/api/inspirations", json={"source_type": "hot_item", "source_id": str(item_id)}),
        "hot_word": client.post("/api/inspirations", json={"source_type": "hot_word", "source_id": "阳台书房"}),
    }
    for source_type, resp in results.items():
        assert resp.status_code == 201, f"{source_type}: {resp.text}"
        body = resp.json()
        assert body["source_type"] == source_type and body["created"] is True and body["duplicate"] is False
        assert body["source_url"], f"{source_type} 应有可回溯来源链接"
    ids = {body.json()["id"] for body in results.values()}
    assert len(ids) == 3
    # 每类来源重复提交各返回同一张卡（200，duplicate=true）
    repeats = {
        "work": client.post(f"/api/works/{work_id}/inspiration", json={}),
        "hot_item": client.post("/api/inspirations", json={"source_type": "hot_item", "source_id": str(item_id)}),
        "hot_word": client.post("/api/inspirations", json={"source_type": "hot_word", "source_id": "阳台书房"}),
    }
    for source_type, resp in repeats.items():
        assert resp.status_code == 200, f"{source_type}: {resp.text}"
        assert resp.json()["id"] == results[source_type].json()["id"] and resp.json()["duplicate"] is True
    assert conn.execute("SELECT count(*) FROM inspirations").fetchone()[0] == 3
