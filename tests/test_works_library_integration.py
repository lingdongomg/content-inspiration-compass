"""T3-F3/F4/F5 作品库列表、详情曲线、收藏标记与一键转灵感集成测试。"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import db
from app.config import Settings
from app.main import create_app

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _insert_account(conn, uid: str, *, nickname: str | None = None, followers: int = 10_000, role: str = "benchmark") -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, status, build_status)
        VALUES ('douyin', %s, %s, %s, %s, 'active', 'ready') RETURNING id::text
        """,
        (uid, nickname or f"账号-{uid}", followers, role),
    ).fetchone()
    return str(row[0])


def _insert_tag(conn, name: str, *, category: str = "自定义") -> str:
    row = conn.execute(
        "INSERT INTO tags (name, kind, category, sort) VALUES (%s, 'custom', %s, 500) RETURNING id::text",
        (name, category),
    ).fetchone()
    return str(row[0])


def _attach_tag(conn, account_id: str, tag_id: str) -> None:
    conn.execute(
        "INSERT INTO account_tags (account_id, tag_id, source, confirmed) VALUES (%s, %s, 'manual', true)",
        (account_id, tag_id),
    )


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
    publish_time: datetime | None = None,
    digg: int = 0,
    comment: int = 0,
    collect: int = 0,
    share: int = 0,
    title: str | None = None,
    description: str | None = None,
    hashtags: tuple[str, ...] = (),
    duration_sec: int | None = 30,
    work_type: str = "video",
    share_url: str | None = None,
    engagement: int | None = None,
    viral_index: float | None = None,
    rising_score: float | None = None,
    is_viral: bool | None = None,
    is_rising: bool = False,
    metrics_computed_at: datetime | None = None,
    analysis_status: str = "none",
    analysis_mark: str = "none",
    is_favorited: bool = False,
) -> str:
    computed_at = metrics_computed_at
    if computed_at is None and (viral_index is not None or engagement is not None):
        computed_at = NOW - timedelta(hours=1)
    interaction_rate = round(engagement / 10000, 4) if engagement is not None else None
    viral_flag = bool(is_viral) if is_viral is not None else bool(viral_index is not None and viral_index >= 90)
    row = conn.execute(
        """
        INSERT INTO works (
            platform, platform_work_id, account_id, work_type, title, description, hashtags,
            duration_sec, publish_time, share_url, digg, comment_count, collect_count, share_count,
            engagement, interaction_rate, viral_index, rising_score, is_viral, is_rising,
            is_low_fan_viral, metric_version, metrics_computed_at, analysis_status, analysis_mark,
            is_favorited
        )
        VALUES ('douyin', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                false, 1, %s, %s, %s, %s)
        RETURNING id::text
        """,
        (
            pid, account_id, work_type, title or f"标题-{pid}", description, list(hashtags), duration_sec,
            publish_time if publish_time is not None else NOW - timedelta(days=1), share_url,
            digg, comment, collect, share, engagement, interaction_rate, viral_index, rising_score,
            viral_flag, is_rising, computed_at, analysis_status, analysis_mark, is_favorited,
        ),
    ).fetchone()
    return str(row[0])


@pytest.fixture
def seeded(conn):
    acc_a = _insert_account(conn, "lib_a", nickname="账号A", followers=60_000)
    acc_b = _insert_account(conn, "lib_b", nickname="账号B", followers=20_000)
    acc_c = _insert_account(conn, "lib_c", nickname="账号C", followers=8_000)
    g1 = _insert_group(conn, "核心对标")
    g2 = _insert_group(conn, "小账号")
    _add_member(conn, g1, acc_a)
    _add_member(conn, g1, acc_b)
    _add_member(conn, g2, acc_b)
    tag_kb = _insert_tag(conn, "口播")
    tag_jq = _insert_tag(conn, "剧情")
    _attach_tag(conn, acc_a, tag_kb)
    _attach_tag(conn, acc_b, tag_kb)
    _attach_tag(conn, acc_b, tag_jq)

    w1 = _insert_work(
        conn, acc_a, "lib_w1", publish_time=NOW - timedelta(days=2), digg=900, comment=50, collect=20, share=30,
        title="家装避坑指南", description="五个家装避坑点 #家装", duration_sec=60,
        share_url="https://www.douyin.com/video/lib_w1", engagement=1000, viral_index=95.5,
        rising_score=97.0, is_viral=True, is_rising=True, analysis_status="done", analysis_mark="referenced",
        is_favorited=True,
    )
    w2 = _insert_work(
        conn, acc_a, "lib_w2", publish_time=NOW - timedelta(days=4), digg=100,
        title="旧房改造", description="旧房改造预算表", duration_sec=120,
        share_url="https://www.douyin.com/video/lib_w2", engagement=100, viral_index=70.0,
    )
    w3 = _insert_work(
        conn, acc_b, "lib_w3", publish_time=NOW - timedelta(days=1), digg=500, comment=0,
        title="口播开场白", description="三秒抓住注意力", duration_sec=15,
        engagement=500, viral_index=90.0, is_viral=True, analysis_mark="pending",
    )
    w4 = _insert_work(
        conn, acc_b, "lib_w4", publish_time=NOW - timedelta(days=10), digg=50,
        title="老作品", description="十几天前发布", engagement=50, viral_index=50.0,
    )
    w5 = _insert_work(conn, acc_c, "lib_w5", publish_time=NOW - timedelta(days=1), digg=20, title="待指标")
    w6 = _insert_work(conn, acc_c, "lib_w6", publish_time=NOW - timedelta(days=1), digg=10, title="从未计算", engagement=None)
    w7 = _insert_work(
        conn, acc_a, "lib_w7", publish_time=NOW - timedelta(days=100), digg=10, title="窗口外",
        engagement=10, viral_index=10.0,
    )
    insp_id = conn.execute(
        "INSERT INTO inspirations (source_type, source_id, excerpt, insight_type) VALUES ('work', %s, '摘录', 'topic') RETURNING id::text",
        (w1,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO work_analyses (work_id, status, report, model, prompt_version) VALUES (%s, 'final', %s::jsonb, 'test-model', 'breakdown_v1')",
        (w1, '{"hook": "前 3 秒先抛预算"}'),
    )
    return {
        "accounts": {"a": acc_a, "b": acc_b, "c": acc_c},
        "groups": {"g1": g1, "g2": g2},
        "tags": {"kb": tag_kb, "jq": tag_jq},
        "works": {"w1": w1, "w2": w2, "w3": w3, "w4": w4, "w5": w5, "w6": w6, "w7": w7},
        "inspiration_id": insp_id,
    }


def _ids(resp) -> list[str]:
    assert resp.status_code == 200, resp.text
    return [item["id"] for item in resp.json()["items"]]


def test_list_works_filters_sorting_pagination_and_shape(seeded, test_dsn):
    data = seeded
    acc, groups, tags, works = data["accounts"], data["groups"], data["tags"], data["works"]
    client = _client(test_dsn)

    # 全部作品：总 7 条；默认按 publish_time 倒序
    all_resp = client.get("/api/works?page_size=50")
    assert all_resp.status_code == 200
    body = all_resp.json()
    assert body["total"] == 7 and body["pages"] == 1 and body["sort"] == "publish_time" and body["order"] == "desc"
    order = [item["id"] for item in body["items"]]
    assert order[0] in (works["w3"], works["w5"], works["w6"])  # 都是 1 天前
    assert order[-1] == works["w7"]

    # 组合筛选：分组=核心对标 + 近 7 天 + BI ≥ 90，按 BI 降序 → w1(95.5) 然后 w3(90.0)
    resp = client.get(
        "/api/works",
        params={
            "group": groups["g1"],
            "publish_from": (NOW - timedelta(days=7)).isoformat(),
            "publish_to": NOW.isoformat(),
            "viral_min": "90",
            "sort": "viral_index",
            "order": "desc",
        },
    )
    assert _ids(resp) == [works["w1"], works["w3"]]
    assert resp.json()["total"] == 2
    first = resp.json()["items"][0]
    assert first["viral_index"] == 95.5 and first["is_viral"] is True and first["is_rising"] is True
    assert first["engagement"] == 1000 and first["metrics_state"] == "ready"
    assert first["author"] == {
        "id": acc["a"], "nickname": "账号A", "avatar_url": None, "followers": 60_000, "role": "benchmark",
    }
    assert first["has_inspiration"] is True and first["inspiration_id"] == data["inspiration_id"]
    assert first["analysis_status"] == "done" and first["analysis_mark"] == "referenced" and first["is_favorited"] is True

    # 排序：按互动量降序 / 互动率降序 / 起飞指数降序
    by_e = client.get("/api/works", params={"sort": "engagement", "order": "desc", "page_size": 50}).json()["items"]
    non_null_e = [i["engagement"] for i in by_e if i["engagement"] is not None]
    assert non_null_e == sorted(non_null_e, reverse=True)
    assert by_e[0]["id"] == works["w1"]
    # 无指标的 w5/w6 engagement 为 NULL，排在最后（NULLS LAST）
    assert {by_e[-1]["id"], by_e[-2]["id"]} == {works["w5"], works["w6"]}
    assert all(i["metrics_state"] == "pending" for i in by_e[-2:])
    assert all(i["engagement"] is None for i in by_e[-2:])

    by_rising = client.get("/api/works", params={"sort": "rising_score", "order": "desc"}).json()["items"]
    assert by_rising[0]["id"] == works["w1"]

    # 标签筛选（任一/全部）：口播 → A、B 的作品；口播+剧情 all → 仅 B 的作品
    tag_any = client.get("/api/works", params={"tag": tags["kb"], "page_size": 50})
    assert set(_ids(tag_any)) == {works["w1"], works["w2"], works["w3"], works["w4"], works["w7"]}
    tag_all = client.get("/api/works", params={"tag": f"{tags['kb']},{tags['jq']}", "tag_match": "all", "page_size": 50})
    assert set(_ids(tag_all)) == {works["w3"], works["w4"]}
    # 分组任一：g1 → A、B 作品；g2 → 仅 B
    assert set(_ids(client.get("/api/works", params={"group": groups["g2"], "page_size": 50}))) == {works["w3"], works["w4"]}

    # 搜索（标题/文案）
    assert _ids(client.get("/api/works", params={"q": "避坑"})) == [works["w1"]]
    assert _ids(client.get("/api/works", params={"q": "预算表"})) == [works["w2"]]
    assert client.get("/api/works", params={"q": "100%_"}).json()["total"] == 0  # LIKE 通配符被转义

    # 布尔/枚举/区间筛选
    assert set(_ids(client.get("/api/works", params={"is_viral": "true", "page_size": 50}))) == {works["w1"], works["w3"]}
    assert set(_ids(client.get("/api/works", params={"is_rising": "true", "page_size": 50}))) == {works["w1"]}
    assert _ids(client.get("/api/works", params={"analysis_status": "done"})) == [works["w1"]]
    assert _ids(client.get("/api/works", params={"analysis_mark": "pending"})) == [works["w3"]]
    assert _ids(client.get("/api/works", params={"favorite": "true"})) == [works["w1"]]
    assert _ids(client.get("/api/works", params={"has_inspiration": "true"})) == [works["w1"]]
    assert set(_ids(client.get("/api/works", params={"duration_min": "60", "duration_max": "120", "page_size": 50}))) == {
        works["w1"], works["w2"],
    }
    # 默认排序为 publish_time desc：w3（1 天前）先于 w1（2 天前）
    assert _ids(client.get("/api/works", params={"engagement_min": "500", "engagement_max": "1000", "page_size": 50})) == [
        works["w3"], works["w1"],
    ]
    assert set(_ids(client.get("/api/works", params={"viral_max": "70", "page_size": 50}))) == {works["w2"], works["w4"], works["w7"]}
    assert set(_ids(client.get("/api/works", params={"work_type": "image"}))) == set()

    # 分页稳定：page_size=2 逐页取无重复无遗漏（按 engagement 降序 + id 次序）
    paged: list[str] = []
    for page in (1, 2, 3, 4):
        resp = client.get("/api/works", params={"sort": "engagement", "order": "desc", "page_size": 2, "page": page})
        assert resp.status_code == 200 and resp.json()["pages"] == 4
        paged.extend(item["id"] for item in resp.json()["items"])
    assert len(paged) == 7 and len(set(paged)) == 7

    # 参数校验：非法排序/非法 UUID/区间倒置/超页大小
    assert client.get("/api/works", params={"sort": "drop_table"}).status_code == 400
    assert client.get("/api/works", params={"account": "not-a-uuid"}).status_code == 400
    assert client.get("/api/works", params={"viral_min": "90", "viral_max": "10"}).status_code == 400
    assert client.get("/api/works", params={"is_viral": "maybe"}).status_code == 422
    assert client.get("/api/works", params={"page_size": 101}).status_code == 422
    assert client.get("/api/works", params={"publish_from": "2026-13-40"}).status_code == 400


def test_filter_options_follow_tag_and_group_scope(seeded, test_dsn):
    data = seeded
    client = _client(test_dsn)
    resp = client.get("/api/works/filters")
    assert resp.status_code == 200
    full = resp.json()
    assert {a["id"] for a in full["accounts"]} == set(data["accounts"].values())
    assert {g["id"] for g in full["groups"]} == set(data["groups"].values())
    # 未加筛选：返回全部账号/分组与全部标签（含 19 个系统标签种子的子集 + 自定义标签）
    assert {t["id"] for t in full["tags"]} >= set(data["tags"].values())
    assert all({"id", "name", "kind", "category", "color", "account_count"} <= set(t) for t in full["tags"])
    a_item = next(a for a in full["accounts"] if a["id"] == data["accounts"]["a"])
    assert a_item["work_count"] == 3

    # 按标签「口播」联动：账号只剩 A、B；分组只剩包含 A/B 的 g1/g2；标签只剩 A/B 已确认的口播、剧情
    scoped = client.get("/api/works/filters", params={"tag": data["tags"]["kb"]}).json()
    assert {a["id"] for a in scoped["accounts"]} == {data["accounts"]["a"], data["accounts"]["b"]}
    assert {g["id"] for g in scoped["groups"]} == {data["groups"]["g1"], data["groups"]["g2"]}
    assert {t["id"] for t in scoped["tags"]} == {data["tags"]["kb"], data["tags"]["jq"]}

    # 按分组「小账号」（仅 B）联动：账号只剩 B；标签只剩 B 的口播/剧情；分组只剩包含 B 的 g1/g2
    scoped_g = client.get("/api/works/filters", params={"group": data["groups"]["g2"]}).json()
    assert {a["id"] for a in scoped_g["accounts"]} == {data["accounts"]["b"]}
    assert {t["id"] for t in scoped_g["tags"]} == {data["tags"]["kb"], data["tags"]["jq"]}

    # 组合：分组 g2 + 标签 口播 → 仅 B；非法 UUID → 400
    combo = client.get("/api/works/filters", params={"group": data["groups"]["g2"], "tag": data["tags"]["kb"]}).json()
    assert {a["id"] for a in combo["accounts"]} == {data["accounts"]["b"]}
    assert client.get("/api/works/filters", params={"tag": "bad"}).status_code == 400


def test_work_detail_snapshots_gap_and_entries(seeded, test_dsn):
    works = seeded["works"]
    client = _client(test_dsn)
    # 快照序列：3 个时间点，中间一条统计字段全为 NULL（缺失不补零）
    with db.connect(test_dsn) as raw:
        raw.execute(
            """
            INSERT INTO work_snapshots (work_id, captured_at, digg, comment_count, collect_count, share_count, delta_digg)
            VALUES
              (%s, %s, 500, 10, 5, 2, NULL),
              (%s, %s, NULL, NULL, NULL, NULL, NULL),
              (%s, %s, 900, 50, 20, 30, 400)
            """,
            (works["w1"], NOW - timedelta(days=1), works["w1"], NOW - timedelta(hours=12), works["w1"], NOW),
        )

    resp = client.get(f"/api/works/{works['w1']}")
    assert resp.status_code == 200
    detail = resp.json()
    assert detail["id"] == works["w1"] and detail["title"] == "家装避坑指南"
    assert detail["description"] == "五个家装避坑点 #家装" and detail["hashtags"] == []
    assert detail["duration_sec"] == 60 and detail["share_url"] == "https://www.douyin.com/video/lib_w1"
    assert detail["viral_index"] == 95.5 and detail["rising_score"] == 97.0
    assert detail["engagement"] == 1000 and detail["is_viral"] is True and detail["is_low_fan_viral"] is False
    snaps_body = detail["snapshots"]
    assert len(snaps_body) == 3
    assert [datetime.fromisoformat(s["captured_at"]) for s in snaps_body] == [
        NOW - timedelta(days=1), NOW - timedelta(hours=12), NOW,
    ]
    assert snaps_body[0]["digg"] == 500 and snaps_body[0]["delta_digg"] is None
    assert all(snaps_body[1][k] is None for k in ("digg", "comment_count", "collect_count", "share_count", "play_count", "delta_digg"))
    assert snaps_body[2]["digg"] == 900 and snaps_body[2]["delta_digg"] == 400 and snaps_body[2]["play_count"] is None
    entries = detail["entries"]
    assert entries["transcript"]["available"] is False
    assert entries["analysis"]["available"] is True and entries["analysis"]["status"] == "final"
    assert detail["analysis_status"] == "done"  # works.analysis_status 与报告状态（draft/final）分层表达
    assert entries["comments"] == {"collected": 0, "top_level": 0}
    assert entries["inspiration"]["id"] == seeded["inspiration_id"]

    snaps = client.get(f"/api/works/{works['w1']}/snapshots")
    assert snaps.status_code == 200 and snaps.json()["total"] == 3
    assert snaps.json()["items"][1]["digg"] is None

    # 播放量缺失的详情：play_count 为 null（前端显示「—」）
    w2_detail = client.get(f"/api/works/{works['w2']}").json()
    assert w2_detail["play_count"] is None and w2_detail["snapshots"] == []

    assert client.get(f"/api/works/{uuid.uuid4()}").status_code == 404
    assert client.get("/api/works/not-a-uuid").status_code == 404
    assert client.get(f"/api/works/{uuid.uuid4()}/snapshots").status_code == 404


def test_marks_and_one_click_inspiration(seeded, test_dsn):
    works = seeded["works"]
    client = _client(test_dsn)
    w2 = works["w2"]

    # 标记部分更新
    r1 = client.patch(f"/api/works/{w2}/marks", json={"is_favorited": True})
    assert r1.status_code == 200 and r1.json() == {
        "work_id": w2, "is_favorited": True, "analysis_mark": "none", "analysis_status": "none",
    }
    r2 = client.patch(f"/api/works/{w2}/marks", json={"analysis_mark": "done"})
    assert r2.status_code == 200 and r2.json()["analysis_mark"] == "done" and r2.json()["is_favorited"] is True
    assert client.patch(f"/api/works/{w2}/marks", json={}).status_code == 400
    assert client.patch(f"/api/works/{w2}/marks", json={"analysis_mark": "bogus"}).status_code == 422
    assert client.patch(f"/api/works/{uuid.uuid4()}/marks", json={"is_favorited": False}).status_code == 404

    # 一键转灵感：201 创建；来源/摘录/类型正确；works.analysis_mark 回填 referenced
    body = {"insight_type": "hook", "my_judgment": "前 3 秒先抛预算", "tags": ["钩子", "口播", "钩子"]}
    created = client.post(f"/api/works/{w2}/inspiration", json=body)
    assert created.status_code == 201, created.text
    card = created.json()
    assert card["created"] is True and card["duplicate"] is False
    assert card["source_type"] == "work" and card["source_id"] == w2
    assert card["insight_type"] == "hook" and card["my_judgment"] == "前 3 秒先抛预算"
    assert card["tags"] == ["钩子", "口播"]
    assert card["excerpt"] == "旧房改造预算表"
    assert card["source_url"] == "https://www.douyin.com/video/lib_w2"
    assert card["status"] == "new" and card["my_judgment"] == "前 3 秒先抛预算"
    assert card["work_marks"] == {"is_favorited": True, "analysis_mark": "referenced"}
    assert client.get(f"/api/works/{w2}").json()["analysis_mark"] == "referenced"

    # 重复点击：200 返回已有卡片（同 id），不新增行
    again = client.post(f"/api/works/{w2}/inspiration", json=body)
    assert again.status_code == 200
    assert again.json()["id"] == card["id"] and again.json()["created"] is False and again.json()["duplicate"] is True
    assert again.json()["excerpt"] == "旧房改造预算表"  # 重复请求不覆盖已有内容

    # 同一作品、不同灵感类型 → 新卡（如默认 topic）
    other = client.post(f"/api/works/{w2}/inspiration", json={"excerpt": "自定义摘录"})
    assert other.status_code == 201
    assert other.json()["insight_type"] == "topic" and other.json()["excerpt"] == "自定义摘录"

    with db.connect(test_dsn) as raw:
        cards = raw.execute(
            "SELECT source_type, source_id, insight_type, excerpt FROM inspirations WHERE source_id = %s ORDER BY insight_type",
            (w2,),
        ).fetchall()
        assert [(r[0], r[1], r[2]) for r in cards] == [("work", w2, "hook"), ("work", w2, "topic")]
        assert raw.execute("SELECT analysis_mark FROM works WHERE id = %s", (w2,)).fetchone()[0] == "referenced"

    # 列表筛选 has_inspiration 反映最新状态
    assert set(_ids(client.get("/api/works", params={"has_inspiration": "true", "page_size": 50}))) >= {seeded["works"]["w1"], w2}

    # 错误与校验
    assert client.post(f"/api/works/{uuid.uuid4()}/inspiration", json={}).status_code == 404
    assert client.post("/api/works/not-a-uuid/inspiration", json={}).status_code == 404
    assert client.post(f"/api/works/{works['w3']}/inspiration", json={"insight_type": "bogus"}).status_code == 422
    assert client.post(f"/api/works/{works['w3']}/inspiration", json={"excerpt": "x" * 2001}).status_code == 422


def test_list_works_10k_within_2s_and_counts_consistent(conn, test_dsn):
    acc = _insert_account(conn, "perf_acc", nickname="性能账号", followers=50_000)
    conn.execute(
        """
        INSERT INTO works (
            platform, platform_work_id, account_id, work_type, title, description, publish_time,
            digg, engagement, interaction_rate, viral_index, is_viral, rising_score, is_rising,
            metric_version, metrics_computed_at
        )
        SELECT 'douyin', 'perf_' || g, %s, 'video', '性能作品 ' || g, '压测文案 ' || g,
               %s - ((g %% 90) || ' days')::interval - ((g %% 24) || ' hours')::interval,
               g * 10, g * 10, (g * 10)::float8 / 50000, (g %% 101)::numeric(5,2), (g %% 10 = 0)::boolean,
               (g %% 50)::numeric(5,2), (g %% 25 = 0)::boolean, 1, %s
        FROM generate_series(1, 10000) AS g
        """,
        (acc, NOW, NOW),
    )
    client = _client(test_dsn)

    started = time.perf_counter()
    resp = client.get(
        "/api/works",
        params={
            "sort": "viral_index", "order": "desc", "page_size": 24,
            "viral_min": "90", "is_viral": "true",
            "publish_from": (NOW - timedelta(days=90)).isoformat(), "publish_to": NOW.isoformat(),
        },
    )
    elapsed = time.perf_counter() - started
    assert resp.status_code == 200
    body = resp.json()
    assert elapsed < 2.0, f"10k works first page took {elapsed:.3f}s"
    assert body["page_size"] == 24 and len(body["items"]) == 24
    values = [item["viral_index"] for item in body["items"]]
    assert values == sorted(values, reverse=True)
    assert all(v >= 90 for v in values)
    expected = int(
        conn.execute(
            """
            SELECT count(*) FROM works w
            WHERE w.viral_index >= 90 AND w.is_viral
              AND w.publish_time >= %s AND w.publish_time <= %s
            """,
            (NOW - timedelta(days=90), NOW),
        ).fetchone()[0]
    )
    assert body["total"] == expected and body["pages"] == (expected + 23) // 24

    # 第二页不与第一页重复；组合筛选（标题搜索 + 互动区间）与手工 SQL 一致
    page2 = client.get(
        "/api/works",
        params={
            "sort": "viral_index", "order": "desc", "page_size": 24, "page": 2,
            "viral_min": "90", "is_viral": "true",
            "publish_from": (NOW - timedelta(days=90)).isoformat(), "publish_to": NOW.isoformat(),
        },
    ).json()
    assert not ({i["id"] for i in body["items"]} & {i["id"] for i in page2["items"]})

    q = client.get("/api/works", params={"q": "性能作品 999", "engagement_min": "9990", "page_size": 50}).json()
    assert q["total"] == int(
        conn.execute(
            "SELECT count(*) FROM works WHERE title ILIKE %s AND engagement >= 9990",
            ("%性能作品 999%",),
        ).fetchone()[0]
    )
