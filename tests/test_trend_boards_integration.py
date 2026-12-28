"""T4-F2 自建同赛道榜单集成测试（PostgreSQL tracklens_test + FastAPI TestClient）。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.trends import boards

_AUTO = object()
NOW = datetime(2026, 12, 27, 16, 0, 0, tzinfo=timezone.utc)


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _insert_track(conn, name: str) -> str:
    row = conn.execute("INSERT INTO tracks (name) VALUES (%s) RETURNING id::text", (name,)).fetchone()
    return str(row[0])


def _insert_account(conn, uid: str, *, followers=30_000, role: str = "benchmark", track_id: str | None = None) -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, status, build_status, track_id)
        VALUES ('douyin', %s, %s, %s, %s, 'active', 'ready', %s) RETURNING id::text
        """,
        (uid, f"账号-{uid}", followers, role, track_id),
    ).fetchone()
    return str(row[0])


def _insert_group(conn, name: str) -> str:
    row = conn.execute("INSERT INTO groups (name, kind) VALUES (%s, 'static') RETURNING id::text", (name,)).fetchone()
    return str(row[0])


def _add_member(conn, group_id: str, account_id: str) -> None:
    conn.execute(
        "INSERT INTO group_members (group_id, account_id, added_by) VALUES (%s, %s, 'manual')",
        (group_id, account_id),
    )


def _insert_work(
    conn,
    account_id: str,
    pid: str,
    *,
    title: str | None = None,
    publish_time: datetime | None = _AUTO,  # type: ignore[assignment]
    digg: int = 0,
    comment: int = 0,
    collect: int = 0,
    share: int = 0,
    engagement: int | None = _AUTO,  # type: ignore[assignment]
    ir: float | None = _AUTO,  # type: ignore[assignment]
    viral: float | None = None,
    rising: float | None = None,
    is_viral: bool | None = None,
    is_rising: bool | None = None,
    is_low_fan_viral: bool = False,
) -> str:
    pub = NOW - timedelta(days=1) if publish_time is _AUTO else publish_time
    e = (digg + comment + collect + share) if engagement is _AUTO else engagement
    if ir is _AUTO:
        followers = conn.execute("SELECT followers FROM accounts WHERE id = %s", (account_id,)).fetchone()[0]
        interaction_rate = round(e / max(int(followers or 0), 1000), 4) if e is not None else None
    else:
        interaction_rate = ir
    viral_flag = bool(is_viral) if is_viral is not None else bool(viral is not None and viral >= 90)
    rising_flag = bool(is_rising) if is_rising is not None else bool(rising is not None and rising >= 95)
    row = conn.execute(
        """
        INSERT INTO works (
            platform, platform_work_id, account_id, work_type, title, description,
            publish_time, digg, comment_count, collect_count, share_count,
            engagement, interaction_rate, viral_index, rising_score,
            is_viral, is_rising, is_low_fan_viral, metric_version, metrics_computed_at
        )
        VALUES ('douyin', %s, %s, 'video', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, %s)
        RETURNING id::text
        """,
        (
            pid, account_id, title or f"作品-{pid}", f"{pid} 的文案", pub, digg, comment, collect, share,
            e, interaction_rate, viral, rising, viral_flag, rising_flag, is_low_fan_viral, NOW - timedelta(hours=1),
        ),
    ).fetchone()
    return str(row[0])


def _insert_comment(
    conn,
    work_id: str,
    cid: str,
    *,
    digg: int,
    content: str | None = None,
    parent_id: str | None = None,
    author_name: str = "热心观众",
    is_author_reply: bool = False,
    publish_time: datetime | None = None,
) -> str:
    row = conn.execute(
        """
        INSERT INTO comments (platform_comment_id, work_id, content, digg_count, parent_id, author_name,
                              is_author_reply, publish_time)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id::text
        """,
        (cid, work_id, content or f"评论-{cid}", digg, parent_id, author_name, is_author_reply, publish_time or NOW),
    ).fetchone()
    return str(row[0])


def _ids(board_result: dict) -> list[str]:
    return [item["work"]["id"] for item in board_result["items"]]


# --------------------------------------------------------------------------- 起飞榜


def test_rising_board_conditions_ordering_scope_and_shape(conn, test_dsn):
    now = datetime.now(timezone.utc)  # 与 API 真实时钟一致，避免跨分钟/跨小时导致 48h 边界漂移
    track_a = _insert_track(conn, "赛道A")
    track_b = _insert_track(conn, "赛道B")
    acc_a = _insert_account(conn, "tb_acc_a", followers=30_000, track_id=track_a)
    acc_b = _insert_account(conn, "tb_acc_b", followers=50_000, track_id=track_b)
    acc_c = _insert_account(conn, "tb_acc_c", followers=49_999, track_id=track_a)
    acc_dropped = _insert_account(conn, "tb_acc_dropped", followers=5_000, role="dropped", track_id=track_a)
    g1 = _insert_group(conn, "核心对标")
    _add_member(conn, g1, acc_a)
    _add_member(conn, g1, acc_b)

    tag_kb = conn.execute(
        "INSERT INTO tags (name, kind, category, sort) VALUES ('口播', 'custom', '自定义', 500) RETURNING id::text"
    ).fetchone()[0]
    tag_jq = conn.execute(
        "INSERT INTO tags (name, kind, category, sort) VALUES ('家装', 'custom', '自定义', 500) RETURNING id::text"
    ).fetchone()[0]
    tag_pending = conn.execute(
        "INSERT INTO tags (name, kind, category, sort) VALUES ('剧情', 'custom', '自定义', 500) RETURNING id::text"
    ).fetchone()[0]
    for tag_id, confirmed in ((tag_kb, True), (tag_jq, True), (tag_pending, False)):
        conn.execute(
            "INSERT INTO account_tags (account_id, tag_id, source, confirmed) VALUES (%s, %s, 'manual', %s)",
            (acc_a, tag_id, confirmed),
        )

    r1 = _insert_work(conn, acc_a, "r1", title="起飞一", publish_time=now - timedelta(hours=10), digg=500, viral=80, rising=97.0)
    r2 = _insert_work(conn, acc_b, "r2", publish_time=now - timedelta(hours=46), digg=300, rising=95.0)
    r3 = _insert_work(conn, acc_c, "r3", publish_time=now - timedelta(hours=1), digg=900, rising=94.99)
    _insert_work(conn, acc_a, "r4", publish_time=now - timedelta(hours=49), digg=100, rising=99.0)  # 超出 48h
    _insert_work(conn, acc_a, "r5", publish_time=None, digg=100, rising=96.0)  # 无发布时间
    _insert_work(conn, acc_dropped, "r6", publish_time=now - timedelta(hours=2), digg=100, rising=98.0)  # 已弃用
    r7 = _insert_work(conn, acc_c, "r7", publish_time=now - timedelta(hours=1), digg=200, rising=95.0)  # 与 r2 同分

    result = boards.get_trend_board(conn, boards.BOARD_RISING, now=now)
    assert result["board"] == "rising" and result["title"] == "起飞榜"
    assert result["total"] == 3 and result["limit"] == 50
    assert result["filters"] == {"track": None, "group": None}
    # 起飞指数降序；同分按发布时间新的在前（r7 新于 r2）
    assert _ids(result) == [r1, r7, r2]
    assert [item["rank"] for item in result["items"]] == [1, 2, 3]
    assert all(item["kind"] == "work" and item["comment"] is None for item in result["items"])

    first = result["items"][0]["work"]
    assert first["id"] == r1 and first["title"] == "起飞一"
    assert first["rising_score"] == 97.0 and first["is_rising"] is True
    assert first["digg"] == 500 and first["interaction_rate"] == round(500 / 30_000, 4)
    assert first["author"] == {
        "id": acc_a, "nickname": "账号-tb_acc_a", "avatar_url": None, "followers": 30_000, "role": "benchmark",
    }
    # 只返回已确认标签（未确认的「剧情」不参与）
    assert {tag["name"] for tag in first["tags"]} == {"口播", "家装"}
    assert all(tag["kind"] == "custom" for tag in first["tags"])
    assert first["has_inspiration"] is False and first["inspiration_id"] is None

    # 与作品表存储值逐项一致
    row = conn.execute(
        """
        SELECT digg, comment_count, collect_count, share_count, engagement, interaction_rate, viral_index,
               rising_score, is_viral, is_rising, title, publish_time
        FROM works WHERE id = %s
        """,
        (r1,),
    ).fetchone()
    assert first["digg"] == row[0] and first["comment_count"] == row[1] and first["collect_count"] == row[2]
    assert first["share_count"] == row[3] and first["engagement"] == row[4]
    assert first["interaction_rate"] == float(row[5]) and first["viral_index"] == float(row[6])
    assert first["rising_score"] == float(row[7]) and first["is_viral"] == row[8] and first["is_rising"] == row[9]
    assert first["title"] == row[10] and first["publish_time"] is not None

    # 分组 / 赛道筛选
    assert _ids(boards.get_trend_board(conn, boards.BOARD_RISING, group=g1, now=now)) == [r1, r2]
    assert _ids(boards.get_trend_board(conn, boards.BOARD_RISING, track=track_a, now=now)) == [r1, r7]
    assert _ids(boards.get_trend_board(conn, boards.BOARD_RISING, track=track_b, now=now)) == [r2]
    empty = boards.get_trend_board(conn, boards.BOARD_RISING, group=str(uuid.uuid4()), now=now)
    assert empty["total"] == 0 and empty["items"] == []
    limited = boards.get_trend_board(conn, boards.BOARD_RISING, limit=1, now=now)
    assert limited["total"] == 3 and len(limited["items"]) == 1 and limited["items"][0]["work"]["id"] == r1

    # API：返回值、筛选、参数校验、options
    client = _client(test_dsn)
    api_all = client.get("/api/trend-boards/rising")
    assert api_all.status_code == 200, api_all.text
    body = api_all.json()
    assert body["title"] == "起飞榜" and body["total"] == 3
    assert [item["work"]["id"] for item in body["items"]] == [r1, r7, r2]
    assert body["items"][0]["work"]["viral_index"] == 80.0
    assert [i["work"]["id"] for i in client.get("/api/trend-boards/rising", params={"group": g1}).json()["items"]] == [r1, r2]
    assert [i["work"]["id"] for i in client.get("/api/trend-boards/rising", params={"track": track_b}).json()["items"]] == [r2]
    assert client.get("/api/trend-boards/rising", params={"group": str(uuid.uuid4())}).json()["total"] == 0
    assert client.get("/api/trend-boards/rising", params={"track": "not-a-uuid"}).status_code == 400
    assert client.get("/api/trend-boards/rising", params={"limit": 0}).status_code == 422
    assert client.get("/api/trend-boards/rising", params={"limit": 101}).status_code == 422
    assert client.get("/api/trend-boards/not_a_board").status_code == 404

    options = client.get("/api/trend-boards/options")
    assert options.status_code == 200
    opt = options.json()
    assert [b["type"] for b in opt["boards"]] == ["rising", "low_fan_viral", "high_interaction", "top_comments"]
    assert [b["title"] for b in opt["boards"]] == ["起飞榜", "低粉爆款榜", "高互动榜", "神评榜"]
    assert {t["id"] for t in opt["tracks"]} == {track_a, track_b}
    assert {g["id"] for g in opt["groups"]} >= {g1}
    assert opt["tracks"][0]["name"] == "赛道A"


# --------------------------------------------------------------------------- 低粉爆款榜


def test_low_fan_viral_board_boundaries(conn, test_dsn):
    track_a = _insert_track(conn, "赛道A")
    track_b = _insert_track(conn, "赛道B")
    acc_c = _insert_account(conn, "lf_acc_c", followers=49_999, track_id=track_a)
    acc_b = _insert_account(conn, "lf_acc_b", followers=50_000, track_id=track_b)   # 恰好 5w → 不满足 <5w
    acc_a = _insert_account(conn, "lf_acc_a", followers=30_000, track_id=track_a)
    acc_dropped = _insert_account(conn, "lf_acc_dropped", followers=5_000, role="dropped", track_id=track_a)
    g2 = _insert_group(conn, "小账号组")
    _add_member(conn, g2, acc_c)

    l1 = _insert_work(conn, acc_c, "l1", digg=500, viral=95.5, is_low_fan_viral=True)
    _insert_work(conn, acc_c, "l2", digg=600, viral=94.99)
    _insert_work(conn, acc_b, "l3", digg=900, viral=99.0, is_low_fan_viral=True)       # 粉丝 = 5w → 排除
    l4 = _insert_work(conn, acc_a, "l4", digg=300, viral=95.0)                          # 边界 BI=95.0 → 包含
    _insert_work(conn, acc_dropped, "l5", digg=900, viral=99.0, is_low_fan_viral=True)
    _insert_work(conn, acc_a, "l6", digg=400, viral=None, is_low_fan_viral=True)        # 物化标记脏值但无 BI → 排除

    result = boards.get_trend_board(conn, boards.BOARD_LOW_FAN_VIRAL, now=NOW)
    assert result["board"] == "low_fan_viral" and result["title"] == "低粉爆款榜"
    assert result["total"] == 2 and _ids(result) == [l1, l4]
    top = result["items"][0]["work"]
    assert top["viral_index"] == 95.5 and top["is_low_fan_viral"] is True
    assert top["author"]["followers"] == 49_999
    assert result["items"][1]["work"]["viral_index"] == 95.0  # BI=95.0 包含（≥）
    assert "50000" in result["criteria"]
    assert _ids(boards.get_trend_board(conn, boards.BOARD_LOW_FAN_VIRAL, group=g2, now=NOW)) == [l1]
    assert _ids(boards.get_trend_board(conn, boards.BOARD_LOW_FAN_VIRAL, track=track_b, now=NOW)) == []

    client = _client(test_dsn)
    api = client.get("/api/trend-boards/low_fan_viral")
    assert api.status_code == 200
    assert [item["work"]["id"] for item in api.json()["items"]] == [l1, l4]
    assert api.json()["total"] == 2


# --------------------------------------------------------------------------- 高互动榜


def test_high_interaction_board_thresholds_and_ordering(conn, test_dsn):
    acc_a = _insert_account(conn, "hi_acc_a", followers=30_000)
    acc_b = _insert_account(conn, "hi_acc_b", followers=50_000)
    acc_c = _insert_account(conn, "hi_acc_c", followers=49_999)
    acc_d = _insert_account(conn, "hi_acc_d", followers=800)     # 粉丝 < 1000 → 排除
    acc_e = _insert_account(conn, "hi_acc_e", followers=1_000)   # 粉丝 = 1000 边界 → 包含

    h8 = _insert_work(conn, acc_e, "h8", digg=1200)                                     # E=1200, IR=1.2
    h7 = _insert_work(conn, acc_b, "h7", digg=2000, comment=1000, collect=500, share=500)  # E=4000, IR=0.08
    h1 = _insert_work(conn, acc_a, "h1", digg=800, comment=100, collect=60, share=40)     # E=1000 边界, IR=0.0333
    h5 = _insert_work(conn, acc_c, "h5", digg=600, comment=200, collect=200, share=200)   # E=1200, IR=0.024
    _insert_work(conn, acc_b, "h2", digg=999)                                           # E=999 < 1000
    _insert_work(conn, acc_a, "h3", digg=99, comment=901, collect=200)                  # digg 99 < 100
    _insert_work(conn, acc_d, "h4", digg=1000)                                          # 粉丝 800 < 1000
    _insert_work(conn, acc_a, "h6", digg=1500, engagement=None, ir=None)                # 未计算指标（NULL）

    result = boards.get_trend_board(conn, boards.BOARD_HIGH_INTERACTION, now=NOW)
    assert result["board"] == "high_interaction" and result["title"] == "高互动榜"
    assert result["total"] == 4 and _ids(result) == [h8, h7, h1, h5]
    rates = [item["work"]["interaction_rate"] for item in result["items"]]
    assert rates == [1.2, 0.08, 0.0333, 0.024] and rates == sorted(rates, reverse=True)
    assert result["items"][2]["work"]["engagement"] == 1000  # E=1000 含边界
    assert result["items"][0]["work"]["author"]["followers"] == 1_000
    assert all(item["work"]["digg"] >= 100 for item in result["items"])
    assert all(item["work"]["engagement"] >= 1000 for item in result["items"])

    client = _client(test_dsn)
    api = client.get("/api/trend-boards/high_interaction")
    assert api.status_code == 200
    assert [item["work"]["id"] for item in api.json()["items"]] == [h8, h7, h1, h5]
    assert api.json()["items"][2]["work"]["interaction_rate"] == 0.0333


# --------------------------------------------------------------------------- 神评榜


def test_top_comments_board_thresholds_scope_and_shape(conn, test_dsn):
    track_a = _insert_track(conn, "赛道A")
    track_b = _insert_track(conn, "赛道B")
    acc_a = _insert_account(conn, "tc_acc_a", track_id=track_a)
    acc_b = _insert_account(conn, "tc_acc_b", track_id=track_b)
    acc_c = _insert_account(conn, "tc_acc_c", track_id=track_a)
    acc_dropped = _insert_account(conn, "tc_acc_dropped", role="dropped", track_id=track_a)
    g1 = _insert_group(conn, "核心对标")
    _add_member(conn, g1, acc_a)
    _add_member(conn, g1, acc_b)
    g2 = _insert_group(conn, "空组")
    _add_member(conn, g2, acc_c)

    w_c1 = _insert_work(conn, acc_a, "w_c1", title="万赞作品", digg=10_000, publish_time=NOW - timedelta(days=1))
    w_c2 = _insert_work(conn, acc_b, "w_c2", title="百赞作品", digg=100, publish_time=NOW - timedelta(days=1))
    w_c3 = _insert_work(conn, acc_a, "w_c3", title="零赞作品", digg=0, publish_time=NOW - timedelta(days=1))
    w_c4 = _insert_work(conn, acc_dropped, "w_c4", title="弃用账号作品", digg=10_000, publish_time=NOW - timedelta(days=1))

    _insert_comment(conn, w_c1, "c1", digg=600, content="神评第一条", author_name="观众甲")
    _insert_comment(conn, w_c1, "c2", digg=500, content="刚好 5%")            # 500 = 10000×5% → 含边界
    _insert_comment(conn, w_c1, "c3", digg=499, content="差一分")             # < 500 → 排除
    _insert_comment(conn, w_c2, "c4", digg=40, content="低于最低点赞")         # 40 < 50 → 排除
    _insert_comment(conn, w_c1, "c5", digg=5000, parent_id="c1", content="二级回复")  # 回复 → 排除
    _insert_comment(conn, w_c1, "c6", digg=2000, is_author_reply=True, content="作者自己回复")  # 作者回复 → 排除
    _insert_comment(conn, w_c2, "c7", digg=50, content="百赞作品神评")         # 50 ≥ 50 且 ≥ 100×5% → 包含
    _insert_comment(conn, w_c3, "c8", digg=55, content="零赞作品热评")         # 作品赞为 0：55 ≥ 0 且 ≥ 50 → 包含，ratio 为 NULL
    _insert_comment(conn, w_c4, "c9", digg=900, content="弃用账号作品评论")    # 账号已弃用 → 排除

    result = boards.get_trend_board(conn, boards.BOARD_TOP_COMMENTS, now=NOW)
    assert result["board"] == "top_comments" and result["title"] == "神评榜"
    assert result["total"] == 4
    assert [item["comment"]["platform_comment_id"] for item in result["items"]] == ["c1", "c2", "c8", "c7"]
    assert [item["rank"] for item in result["items"]] == [1, 2, 3, 4]
    assert all(item["kind"] == "comment" for item in result["items"])

    top = result["items"][0]
    assert top["comment"] == {
        "id": top["comment"]["id"],
        "platform_comment_id": "c1",
        "content": "神评第一条",
        "digg_count": 600,
        "reply_count": 0,
        "author_name": "观众甲",
        "publish_time": NOW,
        "ratio_to_work_digg": 0.06,
    }
    assert top["work"]["id"] == w_c1 and top["work"]["title"] == "万赞作品"
    assert top["work"]["digg"] == 10_000 and top["work"]["author"]["id"] == acc_a
    zero_work_comment = result["items"][2]
    assert zero_work_comment["comment"]["platform_comment_id"] == "c8"
    assert zero_work_comment["comment"]["ratio_to_work_digg"] is None  # 作品点赞为 0 不计算比值
    assert zero_work_comment["work"]["id"] == w_c3
    assert result["items"][3]["comment"]["ratio_to_work_digg"] == 0.5

    # 分组 / 赛道筛选：g1（acc_a + acc_b）→ 全部 4 条；track_b（acc_b）→ 仅 c7；g2（acc_c，无评论）→ 空
    assert [item["comment"]["platform_comment_id"] for item in boards.get_trend_board(conn, boards.BOARD_TOP_COMMENTS, group=g1, now=NOW)["items"]] == [
        "c1", "c2", "c8", "c7",
    ]
    assert [item["comment"]["platform_comment_id"] for item in boards.get_trend_board(conn, boards.BOARD_TOP_COMMENTS, track=track_b, now=NOW)["items"]] == ["c7"]
    empty = boards.get_trend_board(conn, boards.BOARD_TOP_COMMENTS, group=g2, now=NOW)
    assert empty["total"] == 0 and empty["items"] == []
    limited = boards.get_trend_board(conn, boards.BOARD_TOP_COMMENTS, limit=2, now=NOW)
    assert limited["total"] == 4 and [item["comment"]["platform_comment_id"] for item in limited["items"]] == ["c1", "c2"]

    client = _client(test_dsn)
    api = client.get("/api/trend-boards/top_comments")
    assert api.status_code == 200
    api_items = api.json()["items"]
    assert [item["comment"]["platform_comment_id"] for item in api_items] == ["c1", "c2", "c8", "c7"]
    assert api_items[0]["work"]["title"] == "万赞作品"
    assert client.get("/api/trend-boards/top_comments", params={"group": g2}).json()["total"] == 0
