"""T2-F5 账号画像卡聚合集成测试（PostgreSQL tracklens_test + FastAPI TestClient）。"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient

from app.accounts import profile_card as profile_card_service
from app.accounts.profile_card import get_profile_card
from app.config import Settings
from app.main import create_app
from app.tags import service as tag_service

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
SHANGHAI = ZoneInfo("Asia/Shanghai")


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _insert_account(
    conn,
    uid: str,
    *,
    nickname: str | None = None,
    followers: int | None = 68365,
    total_likes: int | None = 26281,
    works_count: int | None = 8,
    role: str = "benchmark",
    status: str = "active",
    build_status: str = "ready",
    note: str | None = "头像很清晰，参考选题",
) -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, douyin_id, bio, verified,
                              followers, total_likes, works_count, role, status, build_status, note)
        VALUES ('douyin', %s, %s, %s, %s, true, %s, %s, %s, %s, %s, %s, %s) RETURNING id::text
        """,
        (
            uid,
            nickname or f"账号-{uid}",
            f"dy_{uid}",
            "分享小户型改造与收纳",
            followers,
            total_likes,
            works_count,
            role,
            status,
            build_status,
            note,
        ),
    ).fetchone()
    return str(row[0])


def _insert_work(
    conn,
    account_id: str,
    wid: str,
    publish_time: datetime | None,
    *,
    work_type: str = "video",
    title: str | None = None,
    description: str | None = None,
    hashtags: list[str] | None = None,
    duration_sec: int | None = 45,
    viral_index: float | None = None,
    is_viral: bool = False,
    digg: int = 0,
    comment_count: int = 0,
    collect_count: int = 0,
    share_count: int = 0,
) -> str:
    row = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, work_type, title, description, hashtags,
                           duration_sec, publish_time, cover_url, share_url, digg, comment_count,
                           collect_count, share_count, viral_index, is_viral, first_seen_at)
        VALUES ('douyin', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id::text
        """,
        (
            wid,
            account_id,
            work_type,
            title,
            description,
            hashtags or [],
            duration_sec,
            publish_time,
            f"https://cdn.example/{wid}.jpg",
            f"https://www.douyin.com/video/{wid}",
            digg,
            comment_count,
            collect_count,
            share_count,
            viral_index,
            is_viral,
            publish_time or NOW,
        ),
    ).fetchone()
    return str(row[0])


def _insert_snapshot(conn, account_id: str, stat_date, followers: int) -> None:
    conn.execute(
        """
        INSERT INTO account_snapshots (account_id, stat_date, followers, total_likes, works_count,
                                       delta_followers, captured_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (account_id, stat_date, followers, 26281, 8, 10, NOW),
    )


def _seed_rich_account(conn) -> str:
    """8 条作品：6 条在近 30 天（3 爆款 / 6 样本 = 50%）、2 条在窗口外；1 条图集。"""
    account = _insert_account(conn, "profile_rich")
    spec = [
        ("w1", datetime(2026, 12, 26, 1, 30, tzinfo=timezone.utc), "video", "小户型收纳技巧 第一集", "小户型收纳技巧分享 #家居", ["家装", "收纳"], 45, 95, True, 120, 10, 5, 2),
        ("w2", datetime(2026, 12, 25, 14, 0, tzinfo=timezone.utc), "image", "小户型收纳技巧 第二集", "收纳技巧分享", ["家装"], None, 96, True, 80, 6, 3, 1),
        ("w3", datetime(2026, 12, 24, 2, 15, tzinfo=timezone.utc), "video", "卧室改造教程", "手把手教你卧室改造", ["家装", "卧室改造"], 60, 40, False, 30, 2, 1, 0),
        ("w4", datetime(2026, 12, 23, 3, 0, tzinfo=timezone.utc), "video", "厨房收纳清单", "厨房收纳技巧", ["收纳"], 30, 50, False, 25, 1, 0, 0),
        ("w5", datetime(2026, 12, 22, 4, 45, tzinfo=timezone.utc), "video", "小户型改造前后对比", "小户型改造记录", ["家装"], 55, 95, True, 200, 20, 8, 4),
        ("w6", datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc), "video", "客厅灯光布置", "灯光布置技巧分享", ["灯光"], 40, 40, False, 18, 1, 0, 0),
        ("old1", datetime(2026, 11, 15, 2, 0, tzinfo=timezone.utc), "video", "旧作品 小户型", "旧作品收纳技巧", ["家装"], 35, 99, True, 300, 30, 10, 5),
        ("old2", datetime(2026, 11, 10, 2, 0, tzinfo=timezone.utc), "image", "旧图文", "旧作品分享", ["家装"], None, 97, True, 150, 8, 4, 2),
    ]
    for row in spec:
        _insert_work(conn, account, *row[:2], work_type=row[2], title=row[3], description=row[4],
                     hashtags=row[5], duration_sec=row[6], viral_index=row[7], is_viral=row[8],
                     digg=row[9], comment_count=row[10], collect_count=row[11], share_count=row[12])
    return account


# --------------------------------------------------------------------------- 画像卡聚合


def test_profile_card_aggregates_metrics_and_matches_database(conn):
    account = _seed_rich_account(conn)
    tag_service.set_content_form(conn, account, "口播")
    for offset, followers in [(0, 68365), (12, 68000), (56, 65000)]:
        _insert_snapshot(conn, account, datetime(2026, 12, 27).date() - timedelta(days=offset), followers)

    card = get_profile_card(conn, account, days=30, now=NOW)
    assert card is not None

    # 基础信息
    acc = card["account"]
    assert acc["id"] == account and acc["nickname"] == "账号-profile_rich"
    assert acc["followers"] == 68365 and acc["total_likes"] == 26281 and acc["works_count"] == 8
    assert acc["role"] == "benchmark" and acc["status"] == "active" and acc["build_status"] == "ready"
    assert acc["note"] == "头像很清晰，参考选题" and acc["verified"] is True
    assert "recent_works" not in acc

    # 更新频率：近 30 天 6 条 → 周均 1.4 → 周更 1–2
    freq = card["update_frequency"]
    assert freq["posts_30d"] == 6 and freq["weekly_posts"] == 1.4
    assert freq["tag"] == "更新频率·周更1-2" and freq["label"] == "周更1-2"
    assert freq["last_publish_at"] == datetime(2026, 12, 26, 1, 30, tzinfo=timezone.utc)

    # 近 30 天爆款率：样本 6（窗口内 6 条均有指标）、爆款 3（w1/w2/w5）→ 50% → 爆款率·高
    burst = card["burst"]
    assert burst == {
        "window_days": 30,
        "sample": 6,
        "viral": 3,
        "rate": 0.5,
        "rate_percent": 50.0,
        "tag": "爆款率·高",
        "label": "高",
        "insufficient_sample": False,
    }

    # 内容形式分布（账号级标签）
    assert card["content_forms"] == [
        {"form": "口播", "confirmed": True, "source": "manual", "confidence": None, "ratio": 1.0}
    ]

    # 作品类型分布：video 6 / image 2
    assert card["work_types"] == [
        {"work_type": "video", "label": "视频", "count": 6, "ratio": 0.75},
        {"work_type": "image", "label": "图文", "count": 2, "ratio": 0.25},
    ]

    # 发布时段：按 Asia/Shanghai 统计；8 条作品分布在第 10/11/12/13/22/9 小时
    pub = card["publish_hours"]
    assert pub["basis_works"] == 8
    assert sum(pub["hours"]) == 8 and sum(sum(row) for row in pub["by_weekday_hour"]) == 8
    assert pub["hours"][10] == 3  # w3(10:15) + old1(10:00) + old2(10:00)
    assert pub["hours"][9] == 1 and pub["hours"][22] == 1 and pub["hours"][11] == 1
    assert pub["peak_hour"] == 10 and pub["peak_count"] == 3
    # 校验两条具体作品的「星期 × 小时」落格（周一..周日索引 0..6）
    w1_local = datetime(2026, 12, 26, 1, 30, tzinfo=timezone.utc).astimezone(SHANGHAI)
    w2_local = datetime(2026, 12, 25, 14, 0, tzinfo=timezone.utc).astimezone(SHANGHAI)
    assert pub["by_weekday_hour"][w1_local.isoweekday() - 1][w1_local.hour] >= 1
    assert pub["by_weekday_hour"][w2_local.isoweekday() - 1][w2_local.hour] >= 1
    assert pub["weekday_labels"] == ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

    # 高频热词：话题优先（家装 6 条作品）、正文重复 n-gram（小户型 4 条作品）
    words = {item["word"]: item for item in card["top_words"]}
    assert words["家装"]["kind"] == "hashtag" and words["家装"]["count"] == 6
    assert words["家装"]["score"] == 18  # 6 × 3 + 0
    # 「收纳」同时是话题（w1/w4）与正文 n-gram（w1/w2/w4/old1）：合并去重后 4 条作品，score = 2×3 + 4
    assert words["收纳"]["kind"] == "hashtag" and words["收纳"]["count"] == 4
    assert words["收纳"]["score"] == 10
    assert words["小户型"]["kind"] == "keyword" and words["小户型"]["count"] == 4
    assert words["收纳技巧"]["kind"] == "keyword" and words["收纳技巧"]["count"] >= 3
    assert "分享" not in words  # 停用词过滤
    assert all(len(item["word"]) >= 2 for item in card["top_words"])
    scores = [item["score"] for item in card["top_words"]]
    assert scores == sorted(scores, reverse=True)
    assert len(card["top_words"]) <= 15

    # 最近作品：8 条按发布时间倒序，字段完整
    recent = card["recent_works"]
    assert [w["work_id"] for w in recent] == ["w1", "w2", "w3", "w4", "w5", "w6", "old1", "old2"]
    first = recent[0]
    assert first["title"] == "小户型收纳技巧 第一集"
    assert first["work_type"] == "video" and first["duration_sec"] == 45
    assert first["stats"] == {"digg": 120, "comment": 10, "collect": 5, "share": 2}
    assert first["hashtags"] == ["家装", "收纳"]
    assert first["web_url"] == "https://www.douyin.com/video/w1"

    # 与数据库抽样核对一致
    row = conn.execute("SELECT followers, total_likes, works_count FROM accounts WHERE id = %s", (account,)).fetchone()
    assert row == (68365, 26281, 8)
    sql_posts = conn.execute(
        "SELECT count(*) FROM works WHERE account_id = %s AND publish_time BETWEEN %s AND %s",
        (account, NOW - timedelta(days=30), NOW),
    ).fetchone()[0]
    assert sql_posts == freq["posts_30d"] == 6
    sql_sample, sql_viral = conn.execute(
        """
        SELECT count(*) FILTER (WHERE viral_index IS NOT NULL),
               count(*) FILTER (WHERE is_viral)
        FROM works WHERE account_id = %s AND publish_time BETWEEN %s AND %s
        """,
        (account, NOW - timedelta(days=30), NOW),
    ).fetchone()
    assert (sql_sample, sql_viral) == (burst["sample"], burst["viral"])
    sql_types = dict(conn.execute("SELECT work_type, count(*) FROM works WHERE account_id = %s GROUP BY work_type", (account,)).fetchall())
    assert sql_types == {"video": 6, "image": 2}

    # 7/30/90 日走势随窗口变化（快照在 -0/-12/-56 天）
    assert get_profile_card(conn, account, days=7, now=NOW)["trend"]["point_count"] == 1
    thirty = get_profile_card(conn, account, days=30, now=NOW)["trend"]
    assert thirty["point_count"] == 2 and thirty["insufficient_history"] is False
    assert [p["followers"] for p in thirty["points"]] == [68000, 68365]  # 升序（12 天前 → 今天）
    ninety = get_profile_card(conn, account, days=90, now=NOW)["trend"]
    assert ninety["point_count"] == 3

    assert get_profile_card(conn, str(uuid.uuid4()), now=NOW) is None
    with pytest.raises(ValueError):
        get_profile_card(conn, account, days=14, now=NOW)


def test_profile_card_empty_and_burst_insufficient_sample(conn):
    # 新账号：无作品、无快照、无内容形式标签
    fresh = _insert_account(
        conn, "card_fresh", followers=120, total_likes=0, works_count=0, note=None
    )
    card = get_profile_card(conn, fresh, days=7, now=NOW)
    assert card["trend"]["point_count"] == 0
    assert card["trend"]["insufficient_history"] is True
    assert card["trend"]["hint"] == "历史快照不足，持续采集后显示走势"
    assert card["update_frequency"] == {
        "window_days": 30,
        "posts_30d": 0,
        "weekly_posts": 0.0,
        "tag": "更新频率·断更",
        "label": "断更",
        "last_publish_at": None,
    }
    assert card["burst"] == {
        "window_days": 30,
        "sample": 0,
        "viral": 0,
        "rate": None,
        "rate_percent": None,
        "tag": None,
        "label": None,
        "insufficient_sample": True,
    }
    assert card["content_forms"] == [] and card["work_types"] == []
    assert card["top_words"] == [] and card["recent_works"] == []
    assert card["publish_hours"]["basis_works"] == 0
    assert card["publish_hours"]["peak_hour"] is None and card["publish_hours"]["peak_count"] == 0
    assert card["publish_hours"]["hours"] == [0] * 24
    assert card["publish_hours"]["by_weekday_hour"] == [[0] * 24 for _ in range(7)]

    # 样本不足（4 条作品，其中 4 条爆款）→ 爆款率为 NULL，不贴爆款率标签
    small = _insert_account(conn, "card_small", followers=5000, works_count=4)
    for i in range(4):
        _insert_work(
            conn, small, f"small_{i}", NOW - timedelta(days=1, hours=i),
            title=f"小样测试第{i}条", viral_index=95, is_viral=True, hashtags=["测试"],
        )
    small_card = get_profile_card(conn, small, days=30, now=NOW)
    assert small_card["burst"]["sample"] == 4 and small_card["burst"]["viral"] == 4
    assert small_card["burst"]["rate"] is None and small_card["burst"]["rate_percent"] is None
    assert small_card["burst"]["tag"] is None and small_card["burst"]["insufficient_sample"] is True
    assert small_card["update_frequency"]["tag"] == "更新频率·断更"  # 4 条/30 天 → 周均 0.93


def test_profile_card_recent_works_limit_20_and_null_publish_time(conn):
    account = _insert_account(conn, "card_many", works_count=27)
    for i in range(25):
        _insert_work(conn, account, f"many_{i:02d}", NOW - timedelta(hours=i + 1), title=f"作品 {i:02d}")
    _insert_work(conn, account, "many_null_1", None, title="无发布时间 1")
    _insert_work(conn, account, "many_null_2", None, title="无发布时间 2")

    card = get_profile_card(conn, account, days=30, now=NOW)
    recent = card["recent_works"]
    assert len(recent) == 20
    assert [w["work_id"] for w in recent] == [f"many_{i:02d}" for i in range(20)]  # 最新 20 条
    # 发布时段只统计有发布时间的作品
    assert card["publish_hours"]["basis_works"] == 25
    # 无发布时间作品不因 NULL 报错
    assert card["update_frequency"]["posts_30d"] == 25


def test_profile_card_api_matches_service_and_validation(conn, test_dsn):
    account = _seed_rich_account(conn)
    tag_service.set_content_form(conn, account, "教程")
    client = _client(test_dsn)

    resp = client.get(f"/api/accounts/{account}/profile-card?days=30")
    assert resp.status_code == 200
    body = resp.json()
    raw_service = profile_card_service.get_profile_card(conn, account, days=30, now=datetime.now(timezone.utc))
    # 统一 UTC 时间序列化形式（jsonable_encoder 输出 +00:00，FastAPI JSON 输出 Z），避免依赖库版本差异
    service_body = json.loads(json.dumps(jsonable_encoder(raw_service)).replace("+00:00", "Z"))
    assert body["account"]["id"] == account
    assert body["update_frequency"] == service_body["update_frequency"]
    assert body["burst"] == service_body["burst"]
    assert body["content_forms"] == service_body["content_forms"]
    assert body["work_types"] == service_body["work_types"]
    assert body["publish_hours"] == service_body["publish_hours"]
    assert body["top_words"] == service_body["top_words"]
    assert body["recent_works"] == service_body["recent_works"]
    assert body["trend"]["point_count"] == service_body["trend"]["point_count"]
    assert body["generated_at"] is not None

    week = client.get(f"/api/accounts/{account}/profile-card?days=7")
    assert week.status_code == 200 and week.json()["trend"]["days"] == 7
    quarter = client.get(f"/api/accounts/{account}/profile-card?days=90")
    assert quarter.status_code == 200 and quarter.json()["trend"]["days"] == 90

    assert client.get(f"/api/accounts/{account}/profile-card?days=14").status_code == 422
    assert client.get(f"/api/accounts/{uuid.uuid4()}/profile-card").status_code == 404
    assert client.get("/api/accounts/not-a-uuid/profile-card").status_code == 404
