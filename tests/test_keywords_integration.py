"""T4-F4 关键词/订阅词 CRUD、热榜与热词命中集成测试（PostgreSQL tracklens_test + FastAPI TestClient）。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.collectors.models import HotBoard, HotItem
from app.config import Settings
from app.jobs import queue
from app.main import create_app
from app.trends import hot_words, keywords as keyword_service
from app.trends.service import floor_slot, get_hot_board_items, get_hot_board_overview, run_hot_snapshot

NOW = datetime(2026, 12, 27, 12, 6, 0, tzinfo=timezone.utc)


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _insert_track(conn, name: str, *, keywords: list[str] | None = None, is_active: bool = True) -> str:
    row = conn.execute(
        "INSERT INTO tracks (name, keywords, is_active) VALUES (%s, %s::text[], %s) RETURNING id::text",
        (name, list(keywords or []), is_active),
    ).fetchone()
    return str(row[0])


def _insert_account(conn, uid: str, track_id: str | None) -> str:
    row = conn.execute(
        "INSERT INTO accounts (platform, platform_uid, nickname, followers, track_id) VALUES ('douyin', %s, %s, 10000, %s) RETURNING id::text",
        (uid, f"账号-{uid}", track_id),
    ).fetchone()
    return str(row[0])


def _insert_work(conn, account_id: str, pid: str, *, title: str, description: str = "", hashtags: list[str] | None = None, publish_time: datetime) -> str:
    row = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, title, description, hashtags, publish_time, digg, engagement)
        VALUES ('douyin', %s, %s, %s, %s, %s::text[], %s, 100, 100) RETURNING id::text
        """,
        (pid, account_id, title, description, list(hashtags or []), publish_time),
    ).fetchone()
    return str(row[0])


def _job(payload: dict | None = None) -> queue.JobRow:
    return queue.JobRow(
        id=str(uuid.uuid4()),
        job_type=queue.JOB_HOT_SNAPSHOT,
        target_type="hot_board",
        target_id="trending",
        dedupe_key=None,
        priority=3,
        status="running",
        attempts=1,
        max_attempts=3,
        scheduled_for=None,
        started_at=NOW,
        finished_at=None,
        last_error=None,
        payload=dict(payload or {}),
        adapter=None,
    )


class FakeHotAdapter:
    name = "fake-hot"

    def __init__(self, titles: list[str]):
        self.items = [HotItem(word=title, web_url=f"https://www.douyin.com/hot/{i + 1}", hot_value=1000 - i) for i, title in enumerate(titles)]

    def fetch_hot_board(self) -> HotBoard:
        return HotBoard(platform="douyin", board="trending", items=self.items)


def _matched_rows(conn, snapshot_at: datetime) -> list[tuple[str, str | None]]:
    rows = conn.execute(
        "SELECT title, matched_keyword FROM hot_items WHERE snapshot_at = %s ORDER BY rank",
        (snapshot_at,),
    ).fetchall()
    return [(row[0], row[1]) for row in rows]


# --------------------------------------------------------------------------- CRUD / 校验


def test_subscriptions_crud_and_track_keywords_api(conn, test_dsn):
    client = _client(test_dsn)
    empty = client.get("/api/keywords")
    assert empty.status_code == 200 and empty.json() == {"subscriptions": [], "tracks": []}

    # 新增订阅词：展示去空白、保留原大小写；归一化后重复 → 409
    created = client.post("/api/keywords/subscriptions", json={"word": "  家装  "})
    assert created.status_code == 201, created.text
    sub = created.json()
    assert sub["word"] == "家装" and sub["id"] and sub["created_at"] is not None
    ootd = client.post("/api/keywords/subscriptions", json={"word": "ＯＯＴＤ"})  # 全角
    assert ootd.status_code == 201 and ootd.json()["word"] == "OOTD"
    dup = client.post("/api/keywords/subscriptions", json={"word": "ootd"})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "CONFLICT"
    dup_trad = client.post("/api/keywords/subscriptions", json={"word": "家裝"})  # 繁简归一后与「家装」重复
    assert dup_trad.status_code == 409

    # 非法词
    assert client.post("/api/keywords/subscriptions", json={"word": ""}).status_code == 422
    assert client.post("/api/keywords/subscriptions", json={"word": "   "}).status_code == 400
    assert client.post("/api/keywords/subscriptions", json={"word": "!!!📌"}).status_code == 400
    assert client.post("/api/keywords/subscriptions", json={"word": "词" * 31}).status_code == 400

    # 修改订阅词：重命名、归一化冲突、不存在 / 非法 id
    renamed = client.patch(f"/api/keywords/subscriptions/{ootd.json()['id']}", json={"word": "OOTD穿搭"})
    assert renamed.status_code == 200 and renamed.json()["word"] == "OOTD穿搭"
    conflict = client.patch(f"/api/keywords/subscriptions/{ootd.json()['id']}", json={"word": "家裝"})
    assert conflict.status_code == 409
    assert client.patch(f"/api/keywords/subscriptions/{uuid.uuid4()}", json={"word": "新词"}).status_code == 404
    assert client.patch("/api/keywords/subscriptions/not-a-uuid", json={"word": "新词"}).status_code == 404
    assert client.patch(f"/api/keywords/subscriptions/{ootd.json()['id']}", json={"word": "!!!"}).status_code == 400

    listing = client.get("/api/keywords/subscriptions").json()
    assert listing["total"] == 2 and [item["word"] for item in listing["items"]] == ["家装", "OOTD穿搭"]

    # 赛道关键词：整体替换 + 清洗去重 + 校验
    track = _insert_track(conn, "家装改造", keywords=["旧词"])
    updated = client.put(f"/api/keywords/tracks/{track}", json={"keywords": ["家装", " 家装 ", "全屋定制", "家装改造"]})
    assert updated.status_code == 200, updated.text
    assert updated.json() == {"track_id": track, "track_name": "家装改造", "keywords": ["家装", "全屋定制", "家装改造"]}
    overview = client.get("/api/keywords").json()
    assert overview["tracks"] == [{"id": track, "name": "家装改造", "keywords": ["家装", "全屋定制", "家装改造"]}]
    assert {item["word"] for item in overview["subscriptions"]} == {"家装", "OOTD穿搭"}
    assert client.put(f"/api/keywords/tracks/{track}", json={"keywords": "不是数组"}).status_code == 422
    assert client.put(f"/api/keywords/tracks/{track}", json={"keywords": ["ok", ""]}).status_code == 400
    assert client.put(f"/api/keywords/tracks/{track}", json={"keywords": [f"词{i}" for i in range(51)]}).status_code == 400
    assert client.put(f"/api/keywords/tracks/{uuid.uuid4()}", json={"keywords": ["家装"]}).status_code == 404
    assert client.put("/api/keywords/tracks/not-a-uuid", json={"keywords": ["家装"]}).status_code == 404

    # 删除订阅词
    first_id = sub["id"]
    deleted = client.delete(f"/api/keywords/subscriptions/{first_id}")
    assert deleted.status_code == 200 and deleted.json() == {"deleted": True, "id": first_id}
    assert client.delete(f"/api/keywords/subscriptions/{first_id}").status_code == 404
    assert client.delete("/api/keywords/subscriptions/not-a-uuid").status_code == 404
    assert [item["word"] for item in client.get("/api/keywords/subscriptions").json()["items"]] == ["OOTD穿搭"]


# --------------------------------------------------------------------------- 热榜快照命中


def test_hot_snapshot_matching_priority_normalization_and_next_batch_effect(conn, test_dsn):
    track = _insert_track(conn, "家装改造", keywords=["家装改造", "装修", "全屋定制"])
    _insert_track(conn, "停用赛道", keywords=["健身房"], is_active=False)  # 未激活赛道的关键词不参与热榜匹配
    keyword_service.create_subscription(conn, "家装")   # 订阅词优先于更长的赛道关键词「家装改造」
    keyword_service.create_subscription(conn, "OOTD")
    keyword_service.create_subscription(conn, "阳台")

    slot1 = floor_slot(NOW)  # 12:00Z
    adapter = FakeHotAdapter(
        [
            "家装改造避坑指南",          # 订阅词 家装 优先于赛道词 家装改造
            "装修日记：预算怎么省",      # 赛道关键词 装修
            "全屋定製避坑",              # 繁转简 → 全屋定制
            "今天的ｏｏｔｄ分享",        # 全角+小写 → OOTD
            "陽台改造灵感",              # 繁体 → 阳台
            "周末去哪儿玩",              # 无命中
            "健身房打卡第一天",          # 仅未激活赛道关键词 → 不命中
        ]
    )
    result = run_hot_snapshot(conn, _job({"snapshot_at": slot1.isoformat()}), adapter=adapter, now=NOW)
    assert result.request_info["hot_snapshot"]["matched"] == 5
    assert result.request_info["hot_snapshot"]["items"] == 7
    assert _matched_rows(conn, slot1) == [
        ("家装改造避坑指南", "家装"),
        ("装修日记：预算怎么省", "装修"),
        ("全屋定製避坑", "全屋定制"),
        ("今天的ｏｏｔｄ分享", "OOTD"),
        ("陽台改造灵感", "阳台"),
        ("周末去哪儿玩", None),
        ("健身房打卡第一天", None),
    ]

    # 下一批快照之前：标题「周末露营装备清单」「健身房打卡」都不命中
    slot2 = slot1 + timedelta(minutes=30)
    adapter2 = FakeHotAdapter(["周末露营装备清单", "健身房打卡第一天"])
    first_pass = run_hot_snapshot(conn, _job({"snapshot_at": slot2.isoformat()}), adapter=adapter2, now=slot2)
    assert first_pass.request_info["hot_snapshot"]["matched"] == 0
    assert _matched_rows(conn, slot2) == [("周末露营装备清单", None), ("健身房打卡第一天", None)]

    # 改/加关键词与订阅词：
    # - 新增订阅词「露营」；
    # - 赛道关键词改为包含「健身房」（同时把「家装改造」去掉，验证后续批次不再按旧词命中）。
    keyword_service.create_subscription(conn, "露营")
    keyword_service.set_track_keywords(conn, track, ["装修", "全屋定制", "健身房"])
    # 同时删除订阅词「家装」，使旧词「家装」彻底不再命中
    for item in keyword_service.list_subscriptions(conn):
        if item["word"] == "家装":
            keyword_service.delete_subscription(conn, item["id"])

    slot3 = slot1 + timedelta(hours=1)
    adapter3 = FakeHotAdapter(["周末露营装备清单", "健身房打卡第一天", "家装改造避坑指南"])
    after = run_hot_snapshot(conn, _job({"snapshot_at": slot3.isoformat()}), adapter=adapter3, now=slot3)
    assert after.request_info["hot_snapshot"]["matched"] == 2
    assert _matched_rows(conn, slot3) == [
        ("周末露营装备清单", "露营"),
        ("健身房打卡第一天", "健身房"),
        # 「家装改造」不再命中：订阅词「家装」已删除、赛道旧词「家装改造」已移除 → None
        ("家装改造避坑指南", None),
    ]
    # 旧批次记录保持原样（新词只在下一批快照生效）
    assert _matched_rows(conn, slot2) == [("周末露营装备清单", None), ("健身房打卡第一天", None)]

    # 看板总览：槽位带 matched 计数，matched_count 汇总当日已命中条目
    overview = get_hot_board_overview(conn, board_type="trending", date="2026-12-27", now=NOW + timedelta(minutes=70))
    slots = {item["snapshot_at"]: item for item in overview["slots"]}
    assert slots[slot1.isoformat()] == {"snapshot_at": slot1.isoformat(), "filled": True, "count": 7, "matched": 5}
    assert slots[slot2.isoformat()]["matched"] == 0 and slots[slot2.isoformat()]["count"] == 2
    assert slots[slot3.isoformat()] == {"snapshot_at": slot3.isoformat(), "filled": True, "count": 3, "matched": 2}
    assert overview["filled_slots"] == 3 and overview["matched_count"] == 7

    # 批次条目携带 matched_keyword
    items = get_hot_board_items(conn, board_type="trending", snapshot_at=slot1)
    assert [item["matched_keyword"] for item in items["items"]] == ["家装", "装修", "全屋定制", "OOTD", "阳台", None, None]

    # 最近命中（站内提示点 / P1 推送 hook）：时间倒序、按小时窗口过滤
    hits = keyword_service.get_recent_hits(conn, hours=24, limit=3, now=NOW + timedelta(minutes=70))
    assert hits["total"] == 7 and len(hits["items"]) == 3
    # 时间倒序：slot3 的 2 条（rank1 露营、rank2 健身房）在前，随后是 slot1 的 rank1（家装）；无命中的条目不返回
    assert [item["matched_keyword"] for item in hits["items"]] == ["露营", "健身房", "家装"]
    assert hits["items"][0]["snapshot_at"] == slot3.isoformat()
    assert all(item["matched_keyword"] is not None for item in hits["items"])
    hourly = keyword_service.get_recent_hits(conn, hours=1, limit=50, now=NOW + timedelta(minutes=70))
    # now=13:16Z，1 小时窗口从 12:16Z 起：仅 slot2（12:30，0 命中）与 slot3（13:00，2 命中）
    assert hourly["total"] == 2 and {item["matched_keyword"] for item in hourly["items"]} == {"健身房", "露营"}

    # API：hits 接口（以真实当前时间写入一条命中，确保落在默认 24h 窗口内）
    client = _client(test_dsn)
    real_now = datetime.now(timezone.utc)
    real_slot = floor_slot(real_now)
    run_hot_snapshot(conn, _job({"snapshot_at": real_slot.isoformat()}), adapter=FakeHotAdapter(["周末露营装备清单"]), now=real_now)
    api_hits = client.get("/api/keywords/hits", params={"hours": 24, "limit": 5})
    assert api_hits.status_code == 200
    data = api_hits.json()
    assert data["total"] >= 1 and data["hours"] == 24 and data["limit"] == 5
    top = data["items"][0]
    assert top["matched_keyword"] == "露营" and top["title"] == "周末露营装备清单"
    assert {"id", "board_type", "snapshot_at", "rank", "title", "heat", "item_url", "matched_keyword"} <= set(top)
    assert api_hits.json()["items"][0]["snapshot_at"] == real_slot.isoformat()
    assert client.get("/api/keywords/hits", params={"hours": 0}).status_code == 422
    assert client.get("/api/keywords/hits", params={"limit": 101}).status_code == 422
    # 看板总览 API（今天）已包含命中计数字段
    over_api = client.get("/api/hot-boards").json()
    assert "matched_count" in over_api and all("matched" in slot for slot in over_api["slots"])
    assert over_api["matched_count"] >= 1


# --------------------------------------------------------------------------- 热词命中（查询时）


def test_hot_words_matching_uses_track_keywords_and_subscriptions_immediately(conn, test_dsn):
    t1 = _insert_track(conn, "赛道一家装", keywords=["家装"])
    t2 = _insert_track(conn, "赛道二美食", keywords=["美食"])
    acc1 = _insert_account(conn, "kw_acc_1", t1)
    acc2 = _insert_account(conn, "kw_acc_2", t2)

    week = datetime(2026, 12, 21, tzinfo=timezone.utc).date()  # 2026-12-21 周一
    in_week = datetime(2026, 12, 23, 4, 0, tzinfo=timezone.utc)
    for i in range(3):
        _insert_work(conn, acc1, f"kw_1_{i}", title="家装改造避坑", description="装修避坑指南", hashtags=["家装改造"], publish_time=in_week)
    _insert_work(conn, acc2, "kw_2_0", title="美食探店", description="美食探店打卡", hashtags=["美食探店"], publish_time=in_week)

    summary = hot_words.compute_hot_words_for_track(conn, t1, week)
    assert summary["words"] >= 3
    # 初始关键词：t1 赛道词「家装」；暂无订阅词
    initial = hot_words.get_hot_words(conn, track=t1, week="2026-12-21")
    by_word = {item["word"]: item for item in initial["items"]}
    assert by_word["家装"]["matched_keyword"] == "家装"        # 精确/包含均命中赛道词
    assert by_word["家装改造"]["matched_keyword"] == "家装"    # 包含命中赛道词
    assert by_word["避坑"]["matched_keyword"] is None
    assert by_word["装修避坑"]["matched_keyword"] is None
    # t2 的赛道词「美食」不参与 t1 热词匹配
    assert "美食" not in by_word and all(item["matched_keyword"] in (None, "家装") for item in initial["items"])

    # 加热词订阅词即时生效：订阅「改造」后，热词「家装改造」命中的是订阅词「改造」（订阅词优先于赛道词「家装」）
    keyword_service.create_subscription(conn, "改造")
    after_sub = hot_words.get_hot_words(conn, track=t1, week="2026-12-21")
    by_word2 = {item["word"]: item for item in after_sub["items"]}
    assert by_word2["家装改造"]["matched_keyword"] == "改造"
    assert by_word2["家装"]["matched_keyword"] == "家装"
    # 话题精确匹配优先：热词「避坑」精确命中新订阅词「避坑」，而「装修避坑」退化为包含命中
    keyword_service.create_subscription(conn, "避坑")
    after_exact = hot_words.get_hot_words(conn, track=t1, week="2026-12-21")
    by_word3 = {item["word"]: item for item in after_exact["items"]}
    assert by_word3["避坑"]["matched_keyword"] == "避坑"
    assert by_word3["装修避坑"]["matched_keyword"] == "避坑"
    # 赛道关键词改动同样即时反映在热词高亮
    keyword_service.set_track_keywords(conn, t1, ["装修"])
    after_track = hot_words.get_hot_words(conn, track=t1, week="2026-12-21")
    by_word4 = {item["word"]: item for item in after_track["items"]}
    assert by_word4["家装"]["matched_keyword"] is None       # 赛道词已不含「家装」，且无该订阅词
    assert by_word4["装修避坑"]["matched_keyword"] == "避坑"   # 订阅词仍优先于赛道词「装修」
    assert by_word4["家装改造"]["matched_keyword"] == "改造"   # 订阅词「改造」仍命中

    # API 返回同样的 matched_keyword 字段
    client = _client(test_dsn)
    api = client.get("/api/hot-words", params={"track": t1, "week": "2026-12-21"})
    assert api.status_code == 200
    api_by_word = {item["word"]: item for item in api.json()["items"]}
    assert api_by_word["家装改造"]["matched_keyword"] == "改造"
    assert api_by_word["避坑"]["matched_keyword"] == "避坑"
    assert "matched_keyword" in api_by_word["家装"]
