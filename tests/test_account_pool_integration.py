"""T2-F6 账号池列表、筛选、导出与批量操作集成测试（PostgreSQL tracklens_test + FastAPI TestClient）。"""

from __future__ import annotations

import csv
import io
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.accounts import pool as accounts_pool
from app.config import Settings
from app.groups import service as group_service
from app.jobs import queue
from app.main import create_app
from app.tags import service as tag_service

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _insert_account(
    conn,
    uid: str,
    *,
    nickname: str | None = None,
    douyin_id: str | None = None,
    followers: int | None = 2000,
    total_likes: int | None = 1000,
    works_count: int | None = 3,
    role: str = "benchmark",
    status: str = "active",
    build_status: str = "ready",
    note: str | None = None,
    verified: bool = False,
    last_synced_at: datetime | None = None,
    created_at: datetime | None = None,
) -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, douyin_id, bio, verified, followers,
                              total_likes, works_count, role, status, build_status, note,
                              last_synced_at, created_at)
        VALUES ('douyin', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id::text
        """,
        (
            uid,
            nickname if nickname is not None else f"账号-{uid}",
            douyin_id,
            "简介",
            verified,
            followers,
            total_likes,
            works_count,
            role,
            status,
            build_status,
            note,
            last_synced_at,
            created_at or NOW,
        ),
    ).fetchone()
    return str(row[0])


def _add_works(
    conn,
    account_id: str,
    prefix: str,
    count: int,
    *,
    viral: int = 0,
    days_ago: float = 1.0,
) -> list[str]:
    work_ids: list[str] = []
    for i in range(count):
        viral_this = i < viral
        # T3-F2 起「爆款」唯一判据为 is_viral，样本判据为 viral_index IS NOT NULL：已计算作品两者成对写入
        viral_index, is_viral = (95, True) if viral_this else (40, False)
        publish_time = NOW - timedelta(days=days_ago, hours=i + 1)
        row = conn.execute(
            """
            INSERT INTO works (platform, platform_work_id, account_id, publish_time, viral_index, is_viral, first_seen_at)
            VALUES ('douyin', %s, %s, %s, %s, %s, %s) RETURNING id::text
            """,
            (f"{prefix}_{i}", account_id, publish_time, viral_index, is_viral, publish_time),
        ).fetchone()
        work_ids.append(str(row[0]))
    return work_ids


def _ids(items: list[dict]) -> list[str]:
    return [item["id"] for item in items]


# --------------------------------------------------------------------------- 列表：筛选/搜索/排序/分页


def test_list_accounts_filters_search_sort_and_pagination(conn, test_dsn):
    client = _client(test_dsn)

    a1 = _insert_account(
        conn, "pool_a1", nickname="家装老王", douyin_id="dy_jz", followers=25000, role="benchmark",
        status="active", last_synced_at=NOW - timedelta(hours=1), created_at=NOW - timedelta(hours=5),
        verified=True, note="参考口播不参考选题",
    )
    a2 = _insert_account(
        conn, "pool_a2", nickname="Bob", douyin_id="dy_ms", followers=3000, role="cross",
        status="active", last_synced_at=NOW - timedelta(hours=2), created_at=NOW - timedelta(hours=4),
    )
    a3 = _insert_account(
        conn, "pool_a3", nickname="家装测评师", douyin_id="dy_jz2", followers=150000, role="benchmark",
        status="paused", last_synced_at=None, created_at=NOW - timedelta(hours=3),
    )
    a4 = _insert_account(
        conn, "pool_a4", nickname="Dave", douyin_id="dy_lx", followers=1500000, role="me",
        status="login_required", last_synced_at=NOW - timedelta(hours=3), created_at=NOW - timedelta(hours=2),
    )
    a5 = _insert_account(
        conn, "pool_a5", nickname="Eve", douyin_id=None, followers=None, role="observe",
        status="active", last_synced_at=NOW - timedelta(hours=4), created_at=NOW - timedelta(hours=1),
    )

    # 作品：a1 近 30 天 6 条 3 爆款（50% → 高，周均 1.4）；a2 4 条 0 爆款（样本不足 → rate null）；其余无作品
    _add_works(conn, a1, "p_pool_a1", 6, viral=3)
    _add_works(conn, a1, "p_pool_a1_old", 4, viral=4, days_ago=40)
    _add_works(conn, a2, "p_pool_a2", 4, viral=0)

    # 标签：房装赛道 → a1/a3 已确认；美食 → a1/a2 已确认；未确认标签挂到 a5（不应被筛选命中）
    tag_home = tag_service.create_tag(conn, name="家装赛道")
    tag_food = tag_service.create_tag(conn, name="美食")
    for account_id in (a1, a3):
        tag_service.attach_custom_tag(conn, account_id, tag_home["id"])
    for account_id in (a1, a2):
        tag_service.attach_custom_tag(conn, account_id, tag_food["id"])
    conn.execute(
        "INSERT INTO account_tags (account_id, tag_id, source, confirmed) VALUES (%s, %s, 'auto', false)",
        (a5, tag_home["id"]),
    )

    # 分组：核心 = {a1, a2}；跨界 = {a2}
    core = group_service.create_group(conn, name="核心")
    cross = group_service.create_group(conn, name="跨界")
    group_service.add_group_member(conn, core["id"], a1)
    group_service.add_group_member(conn, core["id"], a2)
    group_service.add_group_member(conn, cross["id"], a2)

    # 默认列表：按 created_at 降序，分页元信息正确
    resp = client.get("/api/accounts")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 5 and body["page"] == 1 and body["page_size"] == 20 and body["pages"] == 1
    assert _ids(body["items"]) == [a5, a4, a3, a2, a1]

    item_a1 = next(item for item in body["items"] if item["id"] == a1)
    assert item_a1["nickname"] == "家装老王" and item_a1["sec_uid"] == "pool_a1"
    assert item_a1["followers"] == 25000 and item_a1["role"] == "benchmark" and item_a1["status"] == "active"
    assert item_a1["verified"] is True and item_a1["note"] == "参考口播不参考选题"
    assert item_a1["size_tag"] == "量级·成长" and item_a1["size_label"] == "成长"
    assert item_a1["posts_30d"] == 6 and item_a1["weekly_posts_30d"] == 1.4
    assert item_a1["burst_sample_30d"] == 6 and item_a1["burst_viral_30d"] == 3
    assert item_a1["burst_rate_30d"] == 0.5 and item_a1["burst_label"] == "高"
    assert item_a1["created_at"] is not None
    assert {tag["name"] for tag in item_a1["tags"]} == {"家装赛道", "美食"}
    assert [group["name"] for group in item_a1["groups"]] == ["核心"]

    item_a2 = next(item for item in body["items"] if item["id"] == a2)
    assert item_a2["size_label"] == "新锐" and item_a2["burst_sample_30d"] == 4
    assert item_a2["burst_rate_30d"] is None and item_a2["burst_label"] is None
    item_a5 = next(item for item in body["items"] if item["id"] == a5)
    assert item_a5["size_label"] is None and item_a5["followers"] is None
    assert item_a5["tags"] == []  # 未确认标签不在列表展示/筛选中生效

    # 角色筛选（单值/多值/非法）
    assert set(_ids(client.get("/api/accounts?role=benchmark").json()["items"])) == {a1, a3}
    assert set(_ids(client.get("/api/accounts?role=benchmark,me").json()["items"])) == {a1, a3, a4}
    assert client.get("/api/accounts?role=dropped").json()["total"] == 0
    bad_role = client.get("/api/accounts?role=ceo")
    assert bad_role.status_code == 400 and bad_role.json()["error"]["code"] == "BAD_REQUEST"

    # 状态筛选
    assert set(_ids(client.get("/api/accounts?status=active").json()["items"])) == {a1, a2, a5}
    assert set(_ids(client.get("/api/accounts?status=paused,login_required").json()["items"])) == {a3, a4}

    # 量级筛选（按粉丝数阈值直接判定；NULL 粉丝不落入新锐）
    assert _ids(client.get("/api/accounts?size=head").json()["items"]) == [a4]
    assert _ids(client.get("/api/accounts?size=mid").json()["items"]) == [a3]
    assert _ids(client.get("/api/accounts?size=growth").json()["items"]) == [a1]
    assert _ids(client.get("/api/accounts?size=new").json()["items"]) == [a2]
    assert set(_ids(client.get("/api/accounts?size=new,head").json()["items"])) == {a2, a4}
    assert client.get("/api/accounts?size=huge").status_code == 400

    # 标签筛选：默认 all（同时拥有全部所选标签），any 为任一；只认已确认标签
    assert set(_ids(client.get(f"/api/accounts?tags={tag_home['id']}").json()["items"])) == {a1, a3}
    assert set(_ids(client.get(f"/api/accounts?tags={tag_home['id']},{tag_food['id']}&tag_match=any").json()["items"])) == {
        a1, a2, a3,
    }
    assert _ids(client.get(f"/api/accounts?tags={tag_home['id']},{tag_food['id']}&tag_match=all").json()["items"]) == [a1]
    assert client.get("/api/accounts?tags=not-a-uuid").status_code == 400

    # 分组筛选：默认 any，all 需同时在所有所选分组
    assert set(_ids(client.get(f"/api/accounts?groups={core['id']}").json()["items"])) == {a1, a2}
    assert set(_ids(client.get(f"/api/accounts?groups={core['id']},{cross['id']}").json()["items"])) == {a1, a2}
    assert _ids(
        client.get(f"/api/accounts?groups={core['id']},{cross['id']}&group_match=all").json()["items"]
    ) == [a2]
    assert client.get("/api/accounts?groups=nope").status_code == 400

    # 搜索：昵称 / 抖音号 / sec_uid；空白忽略；% 按字面匹配（转义生效）
    assert set(_ids(client.get("/api/accounts?q=家装").json()["items"])) == {a1, a3}
    assert set(_ids(client.get("/api/accounts?q=dy_jz").json()["items"])) == {a1, a3}
    assert _ids(client.get("/api/accounts?q=pool_a2").json()["items"]) == [a2]
    assert client.get("/api/accounts?q=%25").json()["total"] == 0  # 搜索 "%" 不应匹配全部
    assert client.get("/api/accounts?q=不存在").json()["total"] == 0
    assert client.get(f"/api/accounts?q={'x' * 101}").status_code == 400

    # 组合筛选
    combined = client.get(
        f"/api/accounts?role=benchmark&status=active&size=growth&tags={tag_home['id']}&q=老王"
    ).json()
    assert _ids(combined["items"]) == [a1]

    # 排序：followers 默认降序、NULL 永远在后；asc 同样 NULL 在后；burst_rate 默认降序
    by_followers = _ids(client.get("/api/accounts?sort=followers").json()["items"])
    assert by_followers == [a4, a3, a1, a2, a5]
    by_followers_asc = _ids(client.get("/api/accounts?sort=followers&order=asc").json()["items"])
    assert by_followers_asc == [a2, a1, a3, a4, a5]
    by_burst = _ids(client.get("/api/accounts?sort=burst_rate_30d").json()["items"])
    assert by_burst[0] == a1 and set(by_burst[1:]) == {a2, a3, a4, a5}
    assert client.get("/api/accounts?sort=nickname").status_code == 200
    assert client.get("/api/accounts?sort=last_synced_at").json()["items"][0]["id"] == a1
    assert client.get("/api/accounts?sort=foo").status_code == 422
    assert client.get("/api/accounts?sort=followers&order=sideways").status_code == 422

    # 分页
    page1 = client.get("/api/accounts?page=1&page_size=2").json()
    assert page1["total"] == 5 and page1["pages"] == 3 and len(page1["items"]) == 2
    assert [item["id"] for item in page1["items"]] == [a5, a4]
    page3 = client.get("/api/accounts?page=3&page_size=2").json()
    assert [item["id"] for item in page3["items"]] == [a1]
    beyond = client.get("/api/accounts?page=4&page_size=2").json()
    assert beyond["items"] == [] and beyond["total"] == 5 and beyond["pages"] == 3
    assert client.get("/api/accounts?page=0").status_code == 422
    assert client.get("/api/accounts?page_size=0").status_code == 422
    assert client.get("/api/accounts?page_size=101").status_code == 422


# --------------------------------------------------------------------------- 批量操作


def test_batch_tags_groups_roles_pause_resume(conn, test_dsn):
    client = _client(test_dsn)
    accounts = [
        _insert_account(conn, f"batch_{i:02d}", nickname=f"批量账号{i:02d}", followers=50000 if i == 0 else 2000)
        for i in range(12)
    ]
    tag_a = tag_service.create_tag(conn, name="口播")
    tag_b = tag_service.create_tag(conn, name="家装")
    system_tag_id = conn.execute("SELECT id::text FROM tags WHERE name = '量级·成长'").fetchone()[0]

    # 1) 批量打标：12 个账号中选前 10 个 → 仅这 10 个获得标签
    add = client.post(
        "/api/accounts/batch",
        json={"account_ids": accounts[:10], "action": "add_tags", "tag_ids": [tag_a["id"]]},
    )
    assert add.status_code == 200
    body = add.json()
    assert body == {
        "action": "add_tags",
        "requested": 10,
        "matched": 10,
        "affected": 10,
        "skipped": [],
        "cancelled_jobs": 0,
        "demoted_me_account_id": None,
    }
    tagged = {
        row[0]
        for row in conn.execute(
            "SELECT account_id::text FROM account_tags WHERE tag_id = %s AND source = 'manual' AND confirmed",
            (tag_a["id"],),
        ).fetchall()
    }
    assert tagged == set(accounts[:10])

    # 幂等：重复打标 affected=0
    repeat = client.post(
        "/api/accounts/batch",
        json={"account_ids": accounts[:10], "action": "add_tags", "tag_ids": [tag_a["id"]]},
    ).json()
    assert repeat["affected"] == 0

    # 未勾选的账号 11 单独拥有该标签，用于验证批量移除不影响未选账号
    tag_service.attach_custom_tag(conn, accounts[11], tag_a["id"])
    removed = client.post(
        "/api/accounts/batch",
        json={"account_ids": accounts[:10], "action": "remove_tags", "tag_ids": [tag_a["id"]]},
    ).json()
    assert removed["affected"] == 10
    remaining = {
        row[0]
        for row in conn.execute("SELECT account_id::text FROM account_tags WHERE tag_id = %s", (tag_a["id"],)).fetchall()
    }
    assert remaining == {accounts[11]}

    # 一次批量打多个标签 + 重复 id 去重
    multi = client.post(
        "/api/accounts/batch",
        json={
            "account_ids": [accounts[0], accounts[1], accounts[0]],
            "action": "add_tags",
            "tag_ids": [tag_a["id"], tag_b["id"]],
        },
    ).json()
    assert multi["requested"] == 2 and multi["affected"] == 2
    for account_id in (accounts[0], accounts[1]):
        names = {
            row[0]
            for row in conn.execute(
                "SELECT tg.name FROM account_tags at JOIN tags tg ON tg.id = at.tag_id WHERE at.account_id = %s",
                (account_id,),
            ).fetchall()
        }
        assert {"口播", "家装"} <= names

    # 校验与原子性：系统标签不可批量打、未知资源 404 整批回滚、参数组合错误 400
    sys_resp = client.post(
        "/api/accounts/batch",
        json={"account_ids": [accounts[2]], "action": "add_tags", "tag_ids": [system_tag_id]},
    )
    assert sys_resp.status_code == 400
    missing_account = str(uuid.uuid4())
    before_links = conn.execute("SELECT count(*) FROM account_tags WHERE tag_id = %s", (tag_b["id"],)).fetchone()[0]
    unknown_account = client.post(
        "/api/accounts/batch",
        json={"account_ids": [accounts[2], missing_account], "action": "add_tags", "tag_ids": [tag_b["id"]]},
    )
    assert unknown_account.status_code == 404
    assert unknown_account.json()["error"]["details"] == {"resource": "account", "ids": [missing_account]}
    unknown_tag = client.post(
        "/api/accounts/batch",
        json={"account_ids": [accounts[2]], "action": "add_tags", "tag_ids": [str(uuid.uuid4())]},
    )
    assert unknown_tag.status_code == 404 and unknown_tag.json()["error"]["details"]["resource"] == "tag"
    assert conn.execute("SELECT count(*) FROM account_tags WHERE tag_id = %s", (tag_b["id"],)).fetchone()[0] == before_links
    assert client.post("/api/accounts/batch", json={"account_ids": [accounts[2]], "action": "add_tags"}).status_code == 400
    assert (
        client.post(
            "/api/accounts/batch",
            json={"account_ids": [accounts[2]], "action": "add_tags", "tag_ids": [tag_a["id"]], "role": "observe"},
        ).status_code
        == 400
    )
    assert client.post("/api/accounts/batch", json={"account_ids": [], "action": "pause"}).status_code == 422
    assert client.post("/api/accounts/batch", json={"account_ids": [accounts[2]], "action": "nuke"}).status_code == 422

    # 2) 批量入组/退组：静态组 + 智能组（规则成员被手动固定）
    g_static = group_service.create_group(conn, name="批量-核心")
    g_smart = group_service.create_group(
        conn,
        name="批量-腰部",
        kind="smart",
        rule={"conditions": [{"field": "followers", "op": "gte", "value": 10000}]},
    )
    assert accounts[0] in {
        row[0]
        for row in conn.execute("SELECT account_id::text FROM group_members WHERE group_id = %s", (g_smart["id"],))
    }
    join_static = client.post(
        "/api/accounts/batch",
        json={"account_ids": accounts[:3], "action": "add_to_groups", "group_ids": [g_static["id"]]},
    ).json()
    assert join_static["affected"] == 3
    join_smart = client.post(
        "/api/accounts/batch",
        json={"account_ids": accounts[:2], "action": "add_to_groups", "group_ids": [g_smart["id"]]},
    ).json()
    assert join_smart["affected"] == 2  # accounts[0] 由 rule 升级为 manual，accounts[1] 新增 manual
    rows = dict(
        conn.execute(
            "SELECT account_id::text, added_by FROM group_members WHERE group_id = %s", (g_smart["id"],)
        ).fetchall()
    )
    assert rows == {accounts[0]: "manual", accounts[1]: "manual"}
    group_service.recompute_group(conn, g_smart["id"])
    assert set(
        row[0]
        for row in conn.execute(
            "SELECT account_id::text FROM group_members WHERE group_id = %s", (g_smart["id"],)
        ).fetchall()
    ) == {accounts[0], accounts[1]}  # 手动固定成员在重算后保留
    leave = client.post(
        "/api/accounts/batch",
        json={"account_ids": accounts[:2], "action": "remove_from_groups", "group_ids": [g_static["id"]]},
    ).json()
    assert leave["affected"] == 2
    assert [
        row[0]
        for row in conn.execute("SELECT account_id::text FROM group_members WHERE group_id = %s", (g_static["id"],))
    ] == [accounts[2]]
    assert (
        client.post(
            "/api/accounts/batch",
            json={"account_ids": [accounts[0]], "action": "add_to_groups", "group_ids": [str(uuid.uuid4())]},
        ).status_code
        == 404
    )

    # 3) 批量改角色：me 唯一（多选拒绝；改选新 me 自动降级旧 me）；dropped 取消排队任务
    set_observe = client.post(
        "/api/accounts/batch",
        json={"account_ids": accounts[:2], "action": "set_role", "role": "observe"},
    ).json()
    assert set_observe["affected"] == 2
    assert (
        client.post(
            "/api/accounts/batch",
            json={"account_ids": accounts[:2], "action": "set_role", "role": "me"},
        ).status_code
        == 400
    )
    me1 = client.post(
        "/api/accounts/batch", json={"account_ids": [accounts[2]], "action": "set_role", "role": "me"}
    ).json()
    assert me1["affected"] == 1 and me1["demoted_me_account_id"] is None
    me2 = client.post(
        "/api/accounts/batch", json={"account_ids": [accounts[3]], "action": "set_role", "role": "me"}
    ).json()
    assert me2["affected"] == 1 and me2["demoted_me_account_id"] == accounts[2]
    me_rows = {
        row[0]
        for row in conn.execute("SELECT id::text FROM accounts WHERE role = 'me'").fetchall()
    }
    assert me_rows == {accounts[3]}

    # 为 accounts[0]/[1] 造排队任务（账号任务 + 作品任务）后批量改 dropped → 全部取消
    work_ids = _add_works(conn, accounts[0], "batch_w0", 2)
    job_account = queue.enqueue(
        conn,
        job_type=queue.JOB_ACCOUNT_SYNC,
        target_type="account",
        target_id=accounts[1],
        dedupe_key=f"account_sync:{accounts[1]}",
        priority=5,
        now=NOW,
    )
    job_work = queue.enqueue(
        conn,
        job_type=queue.JOB_WORK_SNAPSHOT,
        target_type="work",
        target_id=work_ids[0],
        dedupe_key=f"work_snapshot:{work_ids[0]}",
        priority=7,
        now=NOW,
        payload={"account_id": accounts[0]},
    )
    drop = client.post(
        "/api/accounts/batch",
        json={"account_ids": [accounts[0], accounts[1]], "action": "set_role", "role": "dropped"},
    ).json()
    assert drop["affected"] == 2 and drop["cancelled_jobs"] == 2
    for job_id in (job_account, job_work):
        row = conn.execute(
            "SELECT status, last_error FROM collection_jobs WHERE id = %s", (job_id,)
        ).fetchone()
        assert row[0] == "failed" and row[1].startswith("account_dropped:")
    assert conn.execute("SELECT count(*) FROM accounts WHERE id = ANY(%s::uuid[])", ([accounts[0], accounts[1]],)).fetchone()[0] == 2

    # 4) 批量暂停 / 恢复：暂停 active 取消排队任务；异常态与 dropped 记入 skipped
    assert client.post("/api/accounts/batch", json={"account_ids": [accounts[7]], "action": "pause"}).json()["affected"] == 1
    conn.execute("UPDATE accounts SET status = 'login_required' WHERE id = %s", (accounts[9],))
    pending_job = queue.enqueue(
        conn,
        job_type=queue.JOB_ACCOUNT_SYNC,
        target_type="account",
        target_id=accounts[4],
        dedupe_key=f"account_sync:{accounts[4]}",
        priority=5,
        now=NOW,
    )
    pause = client.post(
        "/api/accounts/batch",
        json={"account_ids": [accounts[4], accounts[7], accounts[0], accounts[9]], "action": "pause"},
    ).json()
    assert pause["affected"] == 1 and pause["cancelled_jobs"] == 1
    assert pause["skipped"] == [
        {"account_id": accounts[0], "reason": "dropped"},
        {"account_id": accounts[9], "reason": "status_login_required"},
    ]
    job_row = conn.execute("SELECT status, last_error FROM collection_jobs WHERE id = %s", (pending_job,)).fetchone()
    assert job_row[0] == "failed" and job_row[1].startswith("account_paused:")
    statuses = dict(
        conn.execute(
            "SELECT id::text, status FROM accounts WHERE id = ANY(%s::uuid[])",
            ([accounts[4], accounts[7], accounts[0], accounts[9]],),
        ).fetchall()
    )
    assert statuses == {
        accounts[4]: "paused",
        accounts[7]: "paused",
        accounts[0]: "active",  # dropped 账号状态不变
        accounts[9]: "login_required",
    }

    resume = client.post(
        "/api/accounts/batch",
        json={"account_ids": [accounts[4], accounts[7], accounts[0], accounts[9]], "action": "resume"},
    ).json()
    assert resume["affected"] == 2
    # 批量恢复只处理 paused；login_required 必须走 /resume 人工确认，不能被批量绕过
    assert resume["skipped"] == [
        {"account_id": accounts[0], "reason": "dropped"},
        {"account_id": accounts[9], "reason": "status_login_required"},
    ]
    assert (
        conn.execute("SELECT status FROM accounts WHERE id = %s", (accounts[9],)).fetchone()[0]
        == "login_required"
    )
    statuses = dict(
        conn.execute(
            "SELECT id::text, status FROM accounts WHERE id = ANY(%s::uuid[])",
            ([accounts[4], accounts[7], accounts[0], accounts[9]],),
        ).fetchall()
    )
    assert statuses == {
        accounts[4]: "active",
        accounts[7]: "active",
        accounts[0]: "active",
        accounts[9]: "login_required",  # 批量恢复不绕过重新登录确认
    }


# --------------------------------------------------------------------------- 导出


def test_export_csv_matches_list_filters_and_sanitizes(conn, test_dsn):
    client = _client(test_dsn)
    a1 = _insert_account(
        conn, "exp_a1", nickname="=HYPERLINK(\"http://evil\")", douyin_id="dy_exp1", followers=25000,
        role="benchmark", status="active", verified=True, note="+cmd|' /C calc'!A0",
        created_at=NOW - timedelta(hours=3),
    )
    a2 = _insert_account(
        conn, "exp_a2", nickname="导出二号", douyin_id="dy_exp2", followers=3000, role="cross",
        status="paused", created_at=NOW - timedelta(hours=2),
    )
    a3 = _insert_account(
        conn, "exp_a3", nickname="导出三号", douyin_id="dy_exp3", followers=None, role="benchmark",
        status="active", created_at=NOW - timedelta(hours=1),
    )
    _add_works(conn, a1, "exp_w1", 6, viral=3)
    tag = tag_service.create_tag(conn, name="家装赛道")
    tag_service.attach_custom_tag(conn, a1, tag["id"])
    group = group_service.create_group(conn, name="导出组")
    group_service.add_group_member(conn, group["id"], a1)

    # 无筛选导出：路由未被 /{account_id} 吞掉；UTF-8 BOM + CSV 头 + 行数与表一致
    resp = client.get("/api/accounts/export")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert "attachment" in resp.headers["content-disposition"]
    assert resp.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))
    assert rows[0] == accounts_pool.EXPORT_HEADERS
    data = {row[0]: dict(zip(rows[0], row)) for row in rows[1:]}
    assert set(data) == {a1, a2, a3}
    # 公式注入防护：=、+ 开头的文本单元格加前导单引号
    assert data[a1]["昵称"].startswith("'=HYPERLINK")
    assert data[a1]["备注"].startswith("'+cmd")
    # 字段与数据库一致
    row1 = data[a1]
    assert row1["sec_uid"] == "exp_a1" and row1["抖音号"] == "dy_exp1"
    assert row1["认证"] == "是" and row1["角色"] == "benchmark" and row1["采集状态"] == "active"
    assert row1["粉丝数"] == "25000" and row1["量级"] == "成长"
    assert row1["近30天发布数"] == "6" and row1["周均更新"] == "1.4"
    assert row1["近30天爆款率(%)"] == "50.0" and row1["爆款率分层"] == "高"
    assert row1["标签"] == "家装赛道" and row1["分组"] == "导出组"
    assert data[a2]["建档状态"] == "ready" and data[a3]["量级"] == ""
    assert data[a2]["简介"] == "简介" and data[a2]["备注"] == ""

    # 筛选与列表一致：role=benchmark + size=growth + tag + q + sort=followers desc
    query = f"role=benchmark&size=growth&tags={tag['id']}&q=exp_a1&sort=followers&order=desc"
    listed = client.get(f"/api/accounts?{query}").json()
    export_resp = client.get(f"/api/accounts/export?{query}")
    assert export_resp.status_code == 200
    exported_rows = list(csv.reader(io.StringIO(export_resp.content.decode("utf-8-sig"))))
    exported_ids = [row[0] for row in exported_rows[1:]]
    assert exported_ids == _ids(listed["items"]) == [a1]
    assert listed["total"] == len(exported_ids)

    # 多筛选 + 排序：与列表（取满整页）一致
    query2 = "role=benchmark,cross&sort=followers&order=asc"
    listed2 = client.get(f"/api/accounts?{query2}&page_size=100").json()
    rows2 = list(csv.reader(io.StringIO(client.get(f"/api/accounts/export?{query2}").content.decode("utf-8-sig"))))
    assert [row[0] for row in rows2[1:]] == _ids(listed2["items"]) == [a2, a1, a3]  # a3 followers NULL 排最后
    assert client.get("/api/accounts/export?role=ceo").status_code == 400
    assert client.get("/api/accounts/export?size=huge").status_code == 400


# --------------------------------------------------------------------------- 100 账号首屏性能


def test_account_pool_100_accounts_first_page_within_one_second(conn, test_dsn):
    client = _client(test_dsn)
    tag = tag_service.create_tag(conn, name="性能标签")
    account_ids: list[str] = []
    for i in range(100):
        role = ("benchmark", "cross", "observe", "me")[i % 4]
        status = "active" if i % 9 else "paused"
        followers = [5000, 25000, 150000, 1500000][i % 4]
        account_id = _insert_account(
            conn,
            f"perf_{i:03d}",
            nickname=f"性能账号{i:03d}",
            douyin_id=f"dy_perf_{i:03d}",
            followers=followers,
            role=role,
            status=status,
            last_synced_at=NOW - timedelta(minutes=i),
            created_at=NOW - timedelta(days=1, minutes=i),
        )
        account_ids.append(account_id)
        _add_works(conn, account_id, f"perf_w{i:03d}", 3, viral=i % 3)
        if i % 5 == 0:
            tag_service.attach_custom_tag(conn, account_id, tag["id"])

    started = time.perf_counter()
    first = client.get("/api/accounts?page=1&page_size=20")
    elapsed = time.perf_counter() - started
    assert first.status_code == 200
    body = first.json()
    assert body["total"] == 100 and len(body["items"]) == 20 and body["pages"] == 5
    assert elapsed < 1.0, f"100 accounts first page took {elapsed:.3f}s (> 1s)"

    started_filtered = time.perf_counter()
    filtered = client.get(
        f"/api/accounts?role=benchmark,cross&status=active&size=growth,mid&tags={tag['id']}&sort=burst_rate_30d&page=1&page_size=20"
    )
    filtered_elapsed = time.perf_counter() - started_filtered
    assert filtered.status_code == 200
    assert filtered_elapsed < 1.0, f"filtered first page took {filtered_elapsed:.3f}s (> 1s)"
    for item in filtered.json()["items"]:
        assert item["role"] in ("benchmark", "cross") and item["status"] == "active"
        assert item["size_label"] in ("成长", "腰部")
        assert "性能标签" in [t["name"] for t in item["tags"]]

    # 导出 100 个账号也保持可用（行数完整）
    export_resp = client.get("/api/accounts/export")
    assert export_resp.status_code == 200
    exported = list(csv.reader(io.StringIO(export_resp.content.decode("utf-8-sig"))))
    assert len(exported) == 101 and {row[0] for row in exported[1:]} == set(account_ids)
