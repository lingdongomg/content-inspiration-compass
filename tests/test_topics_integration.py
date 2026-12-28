"""T7 灵感卡 CRUD/审计 + 选题卡合并/来源链/看板/状态迁移/发布关联集成测试。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _insert_account(conn, uid: str = "t7_acc") -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, status, build_status)
        VALUES ('douyin', %s, %s, 30000, 'benchmark', 'active', 'ready') RETURNING id::text
        """,
        (uid, f"账号-{uid}"),
    ).fetchone()
    return str(row[0])


def _insert_work(conn, account_id: str, pid: str = "t7_work", *, title: str = "装修避坑指南") -> str:
    row = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, title, description)
        VALUES ('douyin', %s, %s, %s, %s) RETURNING id::text
        """,
        (pid, account_id, title, f"{title}文案"),
    ).fetchone()
    return str(row[0])


def _insert_comment(conn, work_id: str, cid: str = "t7_c1", content: str = "求一份完整报价清单") -> str:
    row = conn.execute(
        """
        INSERT INTO comments (platform, platform_comment_id, work_id, author_name, content, digg_count)
        VALUES ('douyin', %s, %s, '网友', %s, 88) RETURNING id::text
        """,
        (cid, work_id, content),
    ).fetchone()
    return str(row[0])


def _insert_my_work(conn, account_id: str, *, title: str, pid: str) -> str:
    row = conn.execute(
        """
        INSERT INTO my_works (account_id, platform_work_id, title, publish_time, play_count, digg_count, source)
        VALUES (%s, %s, %s, %s, 12000, 300, 'manual') RETURNING id::text
        """,
        (account_id, pid, title, datetime(2026, 12, 27, 10, 0, tzinfo=timezone.utc)),
    ).fetchone()
    return str(row[0])


# --------------------------------------------------------------------------- T7-F1 / F2 灵感卡


def test_inspiration_crud_filters_status_audit_and_batch_delete(conn, test_dsn):
    client = _client(test_dsn)
    account_id = _insert_account(conn)
    work_id = _insert_work(conn, account_id)

    # 手动新建（manual，无来源跳转链接；关联标签与赛道）
    track_id = conn.execute("INSERT INTO tracks (name) VALUES ('家装改造') RETURNING id::text").fetchone()[0]
    manual = client.post(
        "/api/inspirations",
        json={
            "source_type": "manual",
            "excerpt": "装修报价单里最容易被忽略的三项增项",
            "insight_type": "topic",
            "my_judgment": "适合做避坑系列",
            "tags": ["避坑", "家装"],
            "track_id": track_id,
        },
    )
    assert manual.status_code == 201, manual.text
    manual_card = manual.json()
    assert manual_card["source_type"] == "manual" and manual_card["source_id"] is None
    assert manual_card["status"] == "new"
    manual_id = manual_card["id"]

    detail = client.get(f"/api/inspirations/{manual_id}").json()
    assert detail["source_resolved"] is None and detail["topics"] == []
    assert detail["tags"] == ["避坑", "家装"] and detail["track_id"] == track_id

    # 作品来源卡：来源解析为作品标题与站内链接
    work_card = client.post(
        "/api/inspirations", json={"source_type": "work", "source_id": work_id, "insight_type": "hook"}
    )
    assert work_card.status_code == 201, work_card.text
    work_card_id = work_card.json()["id"]
    work_detail = client.get(f"/api/inspirations/{work_card_id}").json()
    assert work_detail["source_resolved"]["type"] == "work"
    assert work_detail["source_resolved"]["href"] == f"/works/{work_id}"
    assert work_detail["source_resolved"]["title"] == "装修避坑指南"

    # 列表筛选：总数 / 状态 / 洞察类型 / 标签 / 赛道 / 来源类型 / 关键词
    assert client.get("/api/inspirations").json()["total"] == 2
    assert client.get("/api/inspirations", params={"status": "new"}).json()["total"] == 2
    hooks = client.get("/api/inspirations", params={"insight_type": "hook"}).json()
    assert hooks["total"] == 1 and hooks["items"][0]["id"] == work_card_id
    assert client.get("/api/inspirations", params={"tag": "避坑"}).json()["total"] == 1
    assert client.get("/api/inspirations", params={"track_id": track_id}).json()["total"] == 1
    assert client.get("/api/inspirations", params={"source_type": "manual"}).json()["total"] == 1
    assert client.get("/api/inspirations", params={"q": "报价单"}).json()["total"] == 1
    assert client.get("/api/inspirations", params={"status": "nope"}).status_code == 400
    assert client.get("/api/inspirations", params={"page_size": 101}).status_code == 422

    # 状态流转 new → adopted 写审计日志（from/to）
    adopted = client.patch(f"/api/inspirations/{manual_id}", json={"status": "adopted"})
    assert adopted.status_code == 200, adopted.text
    assert adopted.json()["status"] == "adopted"
    log = conn.execute(
        "SELECT action, detail FROM activity_logs WHERE entity_type = 'inspiration' AND entity_id = %s AND action = 'status_changed'",
        (manual_id,),
    ).fetchone()
    assert log == ("status_changed", {"from": "new", "to": "adopted"})

    # 编辑摘录/判断/标签/类型 → 写 updated 审计；列表可见
    edited = client.patch(
        f"/api/inspirations/{manual_id}",
        json={"excerpt": "修订后的摘录", "my_judgment": "优先级高", "tags": ["避坑", "B"], "insight_type": "golden_line"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["excerpt"] == "修订后的摘录" and edited.json()["my_judgment"] == "优先级高"
    assert edited.json()["tags"] == ["避坑", "B"] and edited.json()["insight_type"] == "golden_line"
    updated_log = conn.execute(
        "SELECT detail FROM activity_logs WHERE entity_type = 'inspiration' AND entity_id = %s AND action = 'updated' ORDER BY id DESC LIMIT 1",
        (manual_id,),
    ).fetchone()
    assert set(updated_log[0]["fields"]) == {"excerpt", "my_judgment", "tags", "insight_type"}

    # 错误：空 PATCH 400；非法状态 422；不存在的 id 404；非法 UUID 404；无字段可删 400
    assert client.patch(f"/api/inspirations/{manual_id}", json={}).status_code == 400
    assert client.patch(f"/api/inspirations/{manual_id}", json={"status": "unknown"}).status_code == 422
    assert client.get(f"/api/inspirations/{uuid.uuid4()}").status_code == 404
    assert client.patch(f"/api/inspirations/{uuid.uuid4()}", json={"status": "adopted"}).status_code == 404
    assert client.get("/api/inspirations/not-a-uuid").status_code == 404

    # 批量清理：仅删除 dropped；其他状态与不存在 id 跳过；来源作品本身不受影响
    assert client.patch(f"/api/inspirations/{manual_id}", json={"status": "dropped"}).status_code == 200
    missing_id = str(uuid.uuid4())
    batch = client.post("/api/inspirations/batch-delete", json={"ids": [manual_id, work_card_id, missing_id]})
    assert batch.status_code == 200, batch.text
    result = batch.json()
    assert result["requested"] == 3 and result["deleted"] == 1 and result["deleted_ids"] == [manual_id]
    assert result["skipped"] == [{"id": work_card_id, "status": "new"}] and result["not_found"] == [missing_id]
    assert conn.execute("SELECT count(*) FROM inspirations").fetchone()[0] == 1
    assert client.get(f"/api/inspirations/{manual_id}").status_code == 404
    assert conn.execute("SELECT count(*) FROM works WHERE id = %s", (work_id,)).fetchone()[0] == 1
    assert client.post("/api/inspirations/batch-delete", json={"ids": []}).status_code == 422
    assert client.post("/api/inspirations/batch-delete", json={"ids": ["bad-id"]}).status_code == 400


# --------------------------------------------------------------------------- T7-F3 合并与来源链


def test_topic_merge_requires_title_and_builds_source_chain(conn, test_dsn):
    client = _client(test_dsn)
    account_id = _insert_account(conn)
    work_id = _insert_work(conn, account_id)
    comment_id = _insert_comment(conn, work_id)
    manual_card = client.post(
        "/api/inspirations", json={"source_type": "manual", "excerpt": "手工灵感", "insight_type": "topic"}
    ).json()
    work_card = client.post("/api/inspirations", json={"source_type": "work", "source_id": work_id}).json()
    comment_card = client.post(
        "/api/inspirations", json={"source_type": "comment", "source_id": comment_id, "insight_type": "demand"}
    ).json()
    insp_ids = [manual_card["id"], work_card["id"], comment_card["id"]]

    # 无标题候选被拒，不产生记录
    rejected = client.post("/api/topics", json={"title_candidates": [], "inspiration_ids": insp_ids})
    assert rejected.status_code == 400 and "至少填写 1 个标题候选" in rejected.json()["error"]["message"]
    rejected_blank = client.post("/api/topics", json={"title_candidates": ["  ", ""], "inspiration_ids": insp_ids})
    assert rejected_blank.status_code == 400
    assert conn.execute("SELECT count(*) FROM topics").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM topic_sources").fetchone()[0] == 0

    # 3 张灵感卡合并生成 1 张选题卡
    created = client.post(
        "/api/topics",
        json={
            "title_candidates": ["装修增项避坑清单", "装修多花的钱都在这 3 项"],
            "angle": "用报价单逐项拆解增项",
            "audience": "准备装修的年轻业主",
            "expected_highlight": "结尾给可打印清单",
            "inspiration_ids": insp_ids,
        },
    )
    assert created.status_code == 201, created.text
    topic = created.json()
    topic_id = topic["id"]
    assert topic["status"] == "backlog" and topic["status_label"] == "待评估"
    assert topic["title_candidates"] == ["装修增项避坑清单", "装修多花的钱都在这 3 项"]
    assert topic["allowed_transitions"] == ["planned", "dropped"]
    assert len(topic["inspirations"]) == 3
    assert conn.execute("SELECT count(*) FROM topic_sources WHERE topic_id = %s", (topic_id,)).fetchone()[0] == 3
    # 来源链：每张灵感卡都能解析回原对象（manual 无跳转，work/comment → 作品详情）
    chain = {item["id"]: item["source_resolved"] for item in topic["inspirations"]}
    assert chain[manual_card["id"]] is None
    assert chain[work_card["id"]]["href"] == f"/works/{work_id}"
    assert chain[work_card["id"]]["title"] == "装修避坑指南"
    assert chain[comment_card["id"]]["href"] == f"/works/{work_id}"
    assert chain[comment_card["id"]]["title"] == "求一份完整报价清单"
    # 参考作品自动汇总自 work 来源灵感卡
    assert topic["reference_work_ids"] == [work_id]
    assert topic["reference_works"][0]["href"] == f"/works/{work_id}"
    assert topic["activities"][0]["action"] == "created" and topic["activities"][0]["detail"]["inspiration_count"] == 3

    # 错误：不存在的灵感卡 / 非法 UUID / 非法参考作品
    assert client.post("/api/topics", json={"title_candidates": ["x"], "inspiration_ids": [str(uuid.uuid4())]}).status_code == 400
    assert client.post("/api/topics", json={"title_candidates": ["x"], "inspiration_ids": ["bad"]}).status_code == 400
    assert client.post("/api/topics", json={"title_candidates": ["x"], "reference_work_ids": [str(uuid.uuid4())]}).status_code == 400
    assert client.post("/api/topics", json={"title_candidates": ["x" * 101]}).status_code == 400
    assert client.post("/api/topics", json={"title_candidates": ["a", "b", "c", "d", "e", "f"]}).status_code == 422

    # 编辑选题卡字段并写审计
    patched = client.patch(f"/api/topics/{topic_id}", json={"angle": "新角度", "title_candidates": ["唯一新标题"]})
    assert patched.status_code == 200 and patched.json()["angle"] == "新角度"
    assert patched.json()["title_candidates"] == ["唯一新标题"]
    assert any(item["action"] == "updated" for item in patched.json()["activities"])
    assert client.patch(f"/api/topics/{topic_id}", json={"title_candidates": []}).status_code == 400
    assert client.patch(f"/api/topics/{topic_id}", json={}).status_code == 400

    # 列表与看板
    listing = client.get("/api/topics", params={"status": "backlog"}).json()
    assert listing["total"] == 1 and listing["items"][0]["inspiration_count"] == 3
    assert client.get("/api/topics", params={"status": "nope"}).status_code == 400
    board = client.get("/api/topics/board").json()
    assert [col["status"] for col in board["columns"]] == ["backlog", "planned", "scripting", "published", "reviewed", "dropped"]
    assert [col["label"] for col in board["columns"]] == ["待评估", "已排期", "脚本中", "已发布", "已复盘", "已放弃"]
    backlog_col = board["columns"][0]
    assert backlog_col["count"] == 1 and backlog_col["items"][0]["id"] == topic_id
    assert board["transitions"]["backlog"] == ["planned", "dropped"] and board["columns"][5]["terminal"] is True
    assert client.get(f"/api/topics/{uuid.uuid4()}").status_code == 404
    assert client.get("/api/topics/not-a-uuid").status_code == 404
    assert client.patch(f"/api/topics/{uuid.uuid4()}", json={"angle": "x"}).status_code == 404


# --------------------------------------------------------------------------- T7-F4 / F5 迁移与发布关联


def test_topic_transitions_publish_linking_and_warnings(conn, test_dsn):
    client = _client(test_dsn)
    account_id = _insert_account(conn)
    my_work_1 = _insert_my_work(conn, account_id, title="我的装修避坑作品", pid="my_w1")
    my_work_2 = _insert_my_work(conn, account_id, title="我的第二个作品", pid="my_w2")
    card = client.post("/api/inspirations", json={"source_type": "manual", "excerpt": "灵感"}).json()
    topic = client.post(
        "/api/topics", json={"title_candidates": ["选题一"], "inspiration_ids": [card["id"]]}
    ).json()
    topic_id = topic["id"]

    # 非法迁移：待评估 → 已发布 被拒 409 并返回允许的下一状态；数据不变、不写日志
    illegal = client.post(f"/api/topics/{topic_id}/transition", json={"to_status": "published"})
    assert illegal.status_code == 409, illegal.text
    err = illegal.json()["error"]
    assert err["code"] == "INVALID_TOPIC_TRANSITION"
    assert err["details"] == {
        "from": "backlog", "to": "published", "allowed": ["planned", "dropped"], "allowed_labels": ["已排期", "已放弃"]
    }
    assert conn.execute("SELECT status FROM topics WHERE id = %s", (topic_id,)).fetchone()[0] == "backlog"
    assert conn.execute("SELECT count(*) FROM activity_logs WHERE entity_type='topic' AND action='status_changed'").fetchone()[0] == 0

    # 合法链路：backlog → planned → scripting → published（关联我的作品 + published_at）
    step1 = client.post(f"/api/topics/{topic_id}/transition", json={"to_status": "planned"})
    assert step1.status_code == 200 and step1.json()["topic"]["status"] == "planned" and step1.json()["warning"] is None
    step2 = client.post(f"/api/topics/{topic_id}/transition", json={"to_status": "scripting"})
    assert step2.status_code == 200 and step2.json()["topic"]["status"] == "scripting"
    # 非法迁移：脚本中 → 已复盘 被拒，允许 [published, dropped]
    bad_review = client.post(f"/api/topics/{topic_id}/transition", json={"to_status": "reviewed"})
    assert bad_review.status_code == 409 and bad_review.json()["error"]["details"]["allowed"] == ["published", "dropped"]
    # 不存在的我的作品 → 400
    bad_link = client.post(
        f"/api/topics/{topic_id}/transition", json={"to_status": "published", "my_work_id": str(uuid.uuid4())}
    )
    assert bad_link.status_code == 400 and "我的作品" in bad_link.json()["error"]["message"]

    published = client.post(
        f"/api/topics/{topic_id}/transition",
        json={"to_status": "published", "my_work_ids": [my_work_1], "published_at": "2026-12-28T10:00:00+08:00"},
    )
    assert published.status_code == 200, published.text
    body = published.json()
    assert body["warning"] is None
    p_topic = body["topic"]
    assert p_topic["status"] == "published" and p_topic["status_label"] == "已发布"
    assert p_topic["published_at"] == "2026-12-28T02:00:00+00:00"
    assert p_topic["my_work_id"] == my_work_1 and p_topic["my_works_warning"] is None
    assert [m["id"] for m in p_topic["my_works"]] == [my_work_1]
    assert p_topic["my_works"][0]["title"] == "我的装修避坑作品"
    assert conn.execute("SELECT count(*) FROM topic_my_works WHERE topic_id = %s", (topic_id,)).fetchone()[0] == 1
    assert conn.execute("SELECT my_work_id::text FROM topics WHERE id = %s", (topic_id,)).fetchone()[0] == my_work_1
    log = conn.execute(
        "SELECT detail FROM activity_logs WHERE entity_type='topic' AND entity_id=%s AND action='status_changed' ORDER BY id DESC LIMIT 1",
        (topic_id,),
    ).fetchone()
    assert log[0]["from"] == "scripting" and log[0]["to"] == "published" and log[0]["my_work_ids"] == [my_work_1]
    assert any(item["action"] == "status_changed" and item["detail"]["to"] == "planned" for item in p_topic["activities"])

    # 发布后：published → planned 被拒；published → reviewed 成功
    assert client.post(f"/api/topics/{topic_id}/transition", json={"to_status": "planned"}).status_code == 409
    reviewed = client.post(f"/api/topics/{topic_id}/transition", json={"to_status": "reviewed"})
    assert reviewed.status_code == 200 and reviewed.json()["topic"]["status"] == "reviewed"
    # 终态：reviewed / dropped 不可再迁移
    terminal = client.post(f"/api/topics/{topic_id}/transition", json={"to_status": "dropped"})
    assert terminal.status_code == 409 and terminal.json()["error"]["details"]["allowed"] == []

    # 发布后补挂/更换我的作品（PATCH my_work_ids）
    relinked = client.patch(f"/api/topics/{topic_id}", json={"my_work_ids": [my_work_1, my_work_2]})
    assert relinked.status_code == 200
    assert [m["id"] for m in relinked.json()["my_works"]] == [my_work_1, my_work_2]
    assert conn.execute("SELECT my_work_id::text FROM topics WHERE id = %s", (topic_id,)).fetchone()[0] == my_work_1
    assert client.patch(f"/api/topics/{topic_id}", json={"my_work_ids": [str(uuid.uuid4())]}).status_code == 400

    # 未关联我的作品时发布：允许保存并返回提示
    topic2 = client.post("/api/topics", json={"title_candidates": ["选题二（不关联作品）"]}).json()
    tid2 = topic2["id"]
    for status in ("planned", "scripting"):
        assert client.post(f"/api/topics/{tid2}/transition", json={"to_status": status}).status_code == 200
    unlinked = client.post(f"/api/topics/{tid2}/transition", json={"to_status": "published"})
    assert unlinked.status_code == 200, unlinked.text
    assert unlinked.json()["warning"] == "尚未关联我的作品，发布后将无法自动对比数据"
    u_topic = unlinked.json()["topic"]
    assert u_topic["my_works"] == [] and u_topic["my_works_warning"] == "尚未关联我的作品，发布后将无法自动对比数据"
    assert u_topic["published_at"] is not None  # 缺省 published_at = 当前时间

    # 非法输入
    assert client.post(f"/api/topics/{topic_id}/transition", json={"to_status": "shipped"}).status_code == 400
    assert client.post(f"/api/topics/{uuid.uuid4()}/transition", json={"to_status": "planned"}).status_code == 404

    # 我的作品选项接口（供发布弹窗选择）
    options = client.get("/api/my-works").json()
    assert options["total"] == 2 and {item["id"] for item in options["items"]} == {my_work_1, my_work_2}
    assert options["items"][0]["account_nickname"] == "账号-t7_acc" and options["items"][0]["digg_count"] == 300
