"""T2-F4 静态分组与智能分组集成测试（PostgreSQL tracklens_test + FastAPI TestClient）。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.groups import service as group_service
from app.groups.handler import group_recompute_handler
from app.groups.rules import GroupRuleError
from app.jobs.handlers import HandlerRegistry, HandlerResult
from app.jobs.queue import get_job
from app.jobs.scheduler import build_scheduler, enqueue_group_recompute_tick
from app.jobs.worker import Worker
from app.main import create_app
from app.tags import service as tag_service

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
SPEC_RULE = {
    "version": 1,
    "match": "all",
    "conditions": [
        {"field": "followers", "op": "lt", "value": 50000},
        {"field": "burst_rate_30d", "op": "gte", "value": 0.2},
        {"field": "weekly_posts_30d", "op": "gte", "value": 2},
    ],
}


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _insert_account(
    conn,
    uid: str,
    *,
    followers: int | None = 30000,
    role: str = "benchmark",
    track_id: str | None = None,
    nickname: str | None = None,
) -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, status, build_status, track_id)
        VALUES ('douyin', %s, %s, %s, %s, 'active', 'ready', %s) RETURNING id::text
        """,
        (uid, nickname or f"账号-{uid}", followers, role, track_id),
    ).fetchone()
    return str(row[0])


def _insert_track(conn, name: str) -> str:
    row = conn.execute("INSERT INTO tracks (name) VALUES (%s) RETURNING id::text", (name,)).fetchone()
    return str(row[0])


def _add_works(
    conn,
    account_id: str,
    prefix: str,
    count: int,
    *,
    viral: int = 0,
    days_ago: float = 1.0,
) -> None:
    """插入 count 条作品，其中前 viral 条为爆款（交替使用 is_viral 与 viral_index>=90 两种口径）。"""
    for i in range(count):
        viral_this = i < viral
        if i % 2 == 0 and viral_this:
            viral_index = None
            is_viral = True
        else:
            viral_index = 95 if viral_this else 40
            is_viral = False
        publish_time = NOW - timedelta(days=days_ago, hours=i + 1)
        conn.execute(
            """
            INSERT INTO works (platform, platform_work_id, account_id, publish_time, viral_index, is_viral, first_seen_at)
            VALUES ('douyin', %s, %s, %s, %s, %s, %s)
            """,
            (f"{prefix}_{i}", account_id, publish_time, viral_index, is_viral, publish_time),
        )


def _member_ids(conn, group_id: str) -> dict[str, str]:
    rows = conn.execute(
        "SELECT account_id::text, added_by FROM group_members WHERE group_id = %s", (group_id,)
    ).fetchall()
    return {row[0]: row[1] for row in rows}


# --------------------------------------------------------------------------- 规则求值与边界语义


def test_evaluate_rule_spec_boundaries_and_null_semantics(conn):
    match = _insert_account(conn, "g_match", followers=30000)
    _add_works(conn, match, "g_match_w", 12, viral=3)
    _add_works(conn, match, "g_match_old", 5, viral=5, days_ago=40)  # 窗口外，不计入

    equal_followers = _insert_account(conn, "g_eq_followers", followers=50000)
    _add_works(conn, equal_followers, "g_eq_w", 12, viral=3)  # <50000 边界不含 50000

    low_weekly = _insert_account(conn, "g_low_weekly", followers=30000)
    _add_works(conn, low_weekly, "g_low_weekly_w", 8, viral=4)  # 周均 1.87 < 2

    weekly_ok = _insert_account(conn, "g_weekly_ok", followers=30000)
    _add_works(conn, weekly_ok, "g_weekly_ok_w", 9, viral=2)  # 周均 2.1，爆款率 22.2%

    null_followers = _insert_account(conn, "g_null_followers", followers=None)
    _add_works(conn, null_followers, "g_null_w", 12, viral=3)

    dropped = _insert_account(conn, "g_dropped", followers=30000, role="dropped")
    _add_works(conn, dropped, "g_dropped_w", 12, viral=12)

    low_sample = _insert_account(conn, "g_low_sample", followers=30000)
    _add_works(conn, low_sample, "g_low_sample_w", 4, viral=4)  # 样本 <5 → 爆款率为 NULL

    old_only = _insert_account(conn, "g_old_only", followers=30000)
    _add_works(conn, old_only, "g_old_only_w", 12, viral=3, days_ago=40)

    assert group_service.evaluate_rule(conn, SPEC_RULE, now=NOW) == sorted([match, weekly_ok])

    burst_only = {"conditions": [{"field": "burst_rate_30d", "op": "gte", "value": 0.2}]}
    burst_matched = set(group_service.evaluate_rule(conn, burst_only, now=NOW))
    assert {match, equal_followers, low_weekly, weekly_ok, null_followers} <= burst_matched
    assert low_sample not in burst_matched   # 样本不足 → NULL → 不匹配
    assert dropped not in burst_matched      # 已弃用账号始终不参与
    assert old_only not in burst_matched     # 窗口外作品不计入

    # match=any：空值账号可由其他条件命中
    me_account = _insert_account(conn, "g_me", followers=80000, role="me")
    any_rule = {
        "match": "any",
        "conditions": [
            {"field": "followers", "op": "lt", "value": 50000},
            {"field": "role", "op": "eq", "value": "me"},
        ],
    }
    any_matched = set(group_service.evaluate_rule(conn, any_rule, now=NOW))
    assert match in any_matched and me_account in any_matched
    assert null_followers not in any_matched
    assert equal_followers not in any_matched

    # 区间：粉丝 2w–4w
    range_rule = {
        "conditions": [
            {"field": "followers", "op": "gte", "value": 20000},
            {"field": "followers", "op": "lt", "value": 40000},
        ]
    }
    range_matched = set(group_service.evaluate_rule(conn, range_rule, now=NOW))
    assert {match, weekly_ok, low_weekly, low_sample} <= range_matched
    assert equal_followers not in range_matched and null_followers not in range_matched


def test_evaluate_rule_role_tag_track_conditions(conn):
    track_id = _insert_track(conn, "家装")
    other_track_id = _insert_track(conn, "美食")

    benchmark = _insert_account(conn, "g_cond_benchmark", followers=30000, role="benchmark", track_id=track_id)
    me = _insert_account(conn, "g_cond_me", followers=30000, role="me")
    tagged = _insert_account(conn, "g_cond_tagged", followers=30000, role="cross")
    pending = _insert_account(conn, "g_cond_pending", followers=30000, role="observe")
    other_track = _insert_account(conn, "g_cond_other_track", followers=30000, role="benchmark", track_id=other_track_id)

    tag = tag_service.create_tag(conn, name="家装赛道")
    tag_service.attach_custom_tag(conn, tagged, tag["id"])
    # 未确认的 AI 建议标签不参与分组
    conn.execute(
        "INSERT INTO account_tags (account_id, tag_id, source, confirmed) VALUES (%s, %s, 'auto', false)",
        (pending, tag["id"]),
    )

    role_rule = {"conditions": [{"field": "role", "op": "eq", "value": "benchmark"}]}
    assert set(group_service.evaluate_rule(conn, role_rule, now=NOW)) == {benchmark, other_track}

    role_in_rule = {"conditions": [{"field": "role", "op": "in", "value": ["me", "observe"]}]}
    assert set(group_service.evaluate_rule(conn, role_in_rule, now=NOW)) == {me, pending}

    tag_rule = {"conditions": [{"field": "tag_id", "op": "has", "value": tag["id"]}]}
    assert group_service.evaluate_rule(conn, tag_rule, now=NOW) == [tagged]

    track_rule = {"conditions": [{"field": "track_id", "op": "eq", "value": track_id}]}
    assert group_service.evaluate_rule(conn, track_rule, now=NOW) == [benchmark]

    combined = {
        "conditions": [
            {"field": "role", "op": "in", "value": ["benchmark", "cross"]},
            {"field": "tag_id", "op": "has", "value": tag["id"]},
        ]
    }
    assert group_service.evaluate_rule(conn, combined, now=NOW) == [tagged]

    with pytest.raises(GroupRuleError):
        group_service.evaluate_rule(conn, {"conditions": [{"field": "nope", "op": "eq", "value": 1}]})


# --------------------------------------------------------------------------- 智能分组生命周期


def test_smart_group_spec_rule_create_recompute_update_and_manual_pin(conn):
    low_viral = _insert_account(conn, "g_low_viral", followers=35000)
    _add_works(conn, low_viral, "g_low_viral_w", 12, viral=3)  # 25%
    low_stable = _insert_account(conn, "g_low_stable", followers=20000)
    _add_works(conn, low_stable, "g_low_stable_w", 12, viral=1)  # 8.3%
    big = _insert_account(conn, "g_big", followers=80000)
    _add_works(conn, big, "g_big_w", 12, viral=4)  # 33.3%
    manual = _insert_account(conn, "g_manual", followers=600000, nickname="手动置顶")

    group = group_service.create_group(
        conn, name="低粉爆款型", kind="smart", rule=SPEC_RULE, description="粉丝<5w 且 爆款率≥20% 且 周更≥2", now=NOW
    )
    gid = group["id"]
    assert group["kind"] == "smart" and group["member_count"] == 1 and group["rule_count"] == 1
    assert group["rule_json"] == {
        "version": 1,
        "match": "all",
        "conditions": SPEC_RULE["conditions"],
    }
    assert group["last_recomputed_at"] is not None
    assert _member_ids(conn, gid) == {low_viral: "rule"}

    detail = group_service.get_group(conn, gid)
    assert [m["account_id"] for m in detail["members"]] == [low_viral]
    assert detail["members"][0]["added_by"] == "rule"
    assert detail["stats"] == {
        "member_count": 1,
        "manual_count": 0,
        "rule_count": 1,
        "role_counts": {"me": 0, "benchmark": 1, "cross": 0, "observe": 0, "dropped": 0},
        "avg_followers": 35000.0,
        "total_followers": 35000,
    }

    # 手动加入不满足规则的账号 → 作为固定成员保留
    added = group_service.add_group_member(conn, gid, manual, now=NOW)
    assert added == {
        "group_id": gid,
        "group_kind": "smart",
        "account_id": manual,
        "added_by": "manual",
        "changed": True,
        "pinned": False,
    }
    again = group_service.add_group_member(conn, gid, manual, now=NOW)
    assert again["changed"] is False and again["pinned"] is False

    # 让 low_stable 的数据满足规则后再重算
    _add_works(conn, low_stable, "g_low_stable_more", 5, viral=4)  # 17 条中 5 爆款 → 29.4%，周均 3.97
    result = group_service.recompute_group(conn, gid, now=NOW + timedelta(minutes=5))
    assert result["matched"] == 2 and result["added"] == 1 and result["removed"] == 0
    assert result["manual_kept"] == 1 and result["member_count"] == 3
    assert _member_ids(conn, gid) == {low_viral: "rule", low_stable: "rule", manual: "manual"}

    # 把规则成员手动固定为 manual（置顶）→ 重算不再降回 rule
    pin = group_service.add_group_member(conn, gid, low_viral, now=NOW)
    assert pin["changed"] is True and pin["pinned"] is True
    result = group_service.recompute_group(conn, gid, now=NOW + timedelta(minutes=10))
    assert result["matched"] == 2 and result["added"] == 0 and result["removed"] == 0
    assert result["manual_kept"] == 2 and result["member_count"] == 3
    assert _member_ids(conn, gid) == {low_viral: "manual", low_stable: "rule", manual: "manual"}

    # 修改规则：放宽到粉丝 <10w（big 命中）→ 修改后立即重算生效
    wider = {
        "version": 1,
        "match": "all",
        "conditions": [
            {"field": "followers", "op": "lt", "value": 100000},
            {"field": "burst_rate_30d", "op": "gte", "value": 0.2},
            {"field": "weekly_posts_30d", "op": "gte", "value": 2},
        ],
    }
    updated = group_service.update_group(conn, gid, rule=wider, now=NOW + timedelta(minutes=15))
    assert updated["rule_json"]["conditions"][0]["value"] == 100000
    assert updated["recomputed"]["matched"] == 3
    assert updated["recomputed"]["added"] == 1
    assert updated["recomputed"]["removed"] == 0
    assert updated["recomputed"]["manual_kept"] == 2
    assert updated["member_count"] == 4
    assert _member_ids(conn, gid) == {
        low_viral: "manual",
        low_stable: "rule",
        big: "rule",
        manual: "manual",
    }
    assert updated["stats"]["manual_count"] == 2 and updated["stats"]["rule_count"] == 2
    assert updated["stats"]["avg_followers"] == round((35000 + 20000 + 80000 + 600000) / 4, 1)

    # 收窄规则到不可能命中的阈值 → 规则成员全部移除，manual（含置顶）保留
    narrow = {
        "conditions": [
            {"field": "followers", "op": "lt", "value": 100000},
            {"field": "burst_rate_30d", "op": "gte", "value": 0.9},
        ]
    }
    narrowed = group_service.update_group(conn, gid, rule=narrow, now=NOW + timedelta(minutes=20))
    assert narrowed["recomputed"]["matched"] == 0
    assert narrowed["recomputed"]["added"] == 0
    assert narrowed["recomputed"]["removed"] == 2
    assert narrowed["recomputed"]["manual_kept"] == 2
    assert narrowed["member_count"] == 2
    assert _member_ids(conn, gid) == {low_viral: "manual", manual: "manual"}

    # 直接重算（不修改规则）幂等
    idempotent = group_service.recompute_group(conn, gid, now=NOW + timedelta(minutes=25))
    assert idempotent["matched"] == 0 and idempotent["added"] == 0 and idempotent["removed"] == 0
    assert idempotent["member_count"] == 2


# --------------------------------------------------------------------------- 静态分组、多组归属与删除


def test_static_group_members_multiple_groups_and_delete_keeps_accounts(conn):
    account_a = _insert_account(conn, "g_static_a", followers=10000)
    account_b = _insert_account(conn, "g_static_b", followers=20000)
    _add_works(conn, account_a, "g_static_a_w", 3)
    tag = tag_service.create_tag(conn, name="核心对标")
    tag_service.attach_custom_tag(conn, account_a, tag["id"])

    core = group_service.create_group(conn, name="核心对标", kind="static", description="重点跟踪", color="#112233")
    cross = group_service.create_group(conn, name="跨界参考", kind="static")
    core_id, cross_id = core["id"], cross["id"]

    # 静态分组不能带规则 / 不能重算
    with pytest.raises(GroupRuleError):
        group_service.create_group(conn, name="错误分组", kind="static", rule=SPEC_RULE)
    with pytest.raises(group_service.GroupStateError):
        group_service.recompute_group(conn, core_id)
    with pytest.raises(group_service.GroupStateError):
        group_service.update_group(conn, core_id, rule=SPEC_RULE)

    # 同一账号属于多个分组
    group_service.add_group_member(conn, core_id, account_a)
    group_service.add_group_member(conn, cross_id, account_a)
    group_service.add_group_member(conn, core_id, account_b)
    rows = conn.execute(
        "SELECT group_id::text FROM group_members WHERE account_id = %s ORDER BY group_id::text", (account_a,)
    ).fetchall()
    assert {row[0] for row in rows} == {core_id, cross_id}
    assert _member_ids(conn, core_id) == {account_a: "manual", account_b: "manual"}
    assert _member_ids(conn, cross_id) == {account_a: "manual"}

    listed = {g["name"]: g for g in group_service.list_groups(conn)}
    assert listed["核心对标"]["member_count"] == 2
    assert listed["核心对标"]["manual_count"] == 2 and listed["核心对标"]["rule_count"] == 0
    assert listed["跨界参考"]["member_count"] == 1

    detail = group_service.get_group(conn, core_id)
    assert detail["member_count"] == 2 and detail["member_count"] == len(detail["members"])
    assert detail["stats"]["total_followers"] == 30000
    assert detail["stats"]["avg_followers"] == 15000.0
    assert detail["stats"]["role_counts"]["benchmark"] == 2

    # 移除成员幂等
    assert group_service.remove_group_member(conn, cross_id, account_a)["removed"] is True
    assert group_service.remove_group_member(conn, cross_id, account_a)["removed"] is False
    group_service.add_group_member(conn, cross_id, account_b)

    # 删除分组：只删除分组成员关系，不删账号/标签/作品，也不影响其他分组
    deleted = group_service.delete_group(conn, core_id)
    assert deleted == {"deleted": True, "removed_members": 2}
    assert conn.execute("SELECT count(*) FROM accounts WHERE id IN (%s, %s)", (account_a, account_b)).fetchone()[0] == 2
    assert conn.execute("SELECT count(*) FROM works WHERE account_id = %s", (account_a,)).fetchone()[0] == 3
    assert _member_ids(conn, cross_id) == {account_b: "manual"}
    assert [t["name"] for t in tag_service.list_account_tags(conn, account_a)] == ["核心对标"]
    with pytest.raises(group_service.GroupNotFoundError):
        group_service.get_group(conn, core_id)
    assert conn.execute("SELECT count(*) FROM groups").fetchone()[0] == 1


# --------------------------------------------------------------------------- 全量重算、任务与调度


def test_recompute_all_job_handler_and_scheduler(conn, test_dsn, monkeypatch):
    acc_low = _insert_account(conn, "g_job_low", followers=30000)
    _add_works(conn, acc_low, "g_job_low_w", 12, viral=3)
    acc_big = _insert_account(conn, "g_job_big", followers=80000)
    _add_works(conn, acc_big, "g_job_big_w", 12, viral=4)

    smart_low = group_service.create_group(conn, name="智能-低粉", kind="smart", rule=SPEC_RULE, now=NOW)
    smart_big = group_service.create_group(
        conn,
        name="智能-腰部",
        kind="smart",
        rule={"conditions": [{"field": "followers", "op": "gte", "value": 50000}]},
        now=NOW,
    )
    group_service.create_group(conn, name="静态-忽略", kind="static", now=NOW)
    assert _member_ids(conn, smart_low["id"]) == {acc_low: "rule"}
    assert _member_ids(conn, smart_big["id"]) == {acc_big: "rule"}

    # 入队 group_recompute 任务：活跃期去重，target_type=all，priority=8
    job_id = enqueue_group_recompute_tick(conn, now=NOW)
    assert job_id is not None
    assert enqueue_group_recompute_tick(conn, now=NOW) is None
    job = get_job(conn, job_id)
    assert job is not None
    assert job.job_type == "group_recompute" and job.target_type == "all" and job.target_id == "*"
    assert job.priority == 8 and job.dedupe_key == "group_recompute:all"

    # 执行 handler：写入 attempt 记账（items_count = 智能分组数），更新 last_recomputed_at
    monkeypatch.setattr(
        "app.groups.handler.get_settings",
        lambda: Settings(database_url=test_dsn, log_level="WARNING"),
    )
    registry = HandlerRegistry()
    registry.register("group_recompute", group_recompute_handler)
    worker = Worker(database_url=test_dsn, handlers=registry)
    assert worker.run_once(now=NOW + timedelta(minutes=1)) is True

    done = get_job(conn, job_id)
    assert done is not None and done.status == "succeeded" and done.attempts == 1
    attempt = conn.execute(
        "SELECT ok, items_count FROM collection_attempts WHERE job_id = %s", (job_id,)
    ).fetchone()
    assert attempt == (True, 2)
    row = conn.execute(
        "SELECT last_recomputed_at FROM groups WHERE id = %s", (smart_low["id"],)
    ).fetchone()
    assert row[0] is not None

    # 规则变化后，全量重算服务更新两个智能分组的成员
    conn.execute("UPDATE accounts SET followers = 90000 WHERE id = %s", (acc_low,))
    later = datetime.now(timezone.utc) + timedelta(minutes=5)
    results = group_service.recompute_all_smart_groups(conn, now=later)
    assert [r["group_id"] for r in results] == [smart_low["id"], smart_big["id"]]
    assert results[0]["matched"] == 0 and results[0]["removed"] == 1
    assert results[1]["matched"] == 2 and results[1]["added"] == 1

    # 调度器：仅当注册了 group_recompute handler 才挂载 tick_group_recompute，6 小时一次（每小时 25 分）
    scheduler = build_scheduler(test_dsn, registry)
    try:
        scheduler.start(paused=True)
        jobs = {j.id: j for j in scheduler.get_jobs()}
        assert set(jobs) == {"tick_group_recompute"}
        trigger = str(jobs["tick_group_recompute"].trigger)
        assert "hour='*/6'" in trigger and "minute='25'" in trigger
        job_obj = jobs["tick_group_recompute"]
        job_obj.func(*job_obj.args)
        assert conn.execute(
            "SELECT count(*) FROM collection_jobs WHERE job_type = 'group_recompute'"
        ).fetchone()[0] == 2
    finally:
        scheduler.shutdown(wait=False)

    # 未注册 handler 时不挂载该 tick
    empty_scheduler = build_scheduler(test_dsn, HandlerRegistry())
    try:
        empty_scheduler.start(paused=True)
        assert empty_scheduler.get_jobs() == []
    finally:
        empty_scheduler.shutdown(wait=False)


# --------------------------------------------------------------------------- API


def test_api_groups_crud_members_recompute_and_errors(conn, test_dsn):
    client = _client(test_dsn)

    match = _insert_account(conn, "api_g_match", followers=30000)
    _add_works(conn, match, "api_g_match_w", 12, viral=3)
    other = _insert_account(conn, "api_g_other", followers=80000)
    _add_works(conn, other, "api_g_other_w", 12, viral=4)
    manual = _insert_account(conn, "api_g_manual", followers=600000, nickname="手动成员")

    listed = client.get("/api/groups")
    assert listed.status_code == 200 and listed.json() == {"items": [], "total": 0}

    # 创建静态分组
    created = client.post(
        "/api/groups",
        json={"name": "  核心对标 ", "kind": "static", "description": "重点跟踪", "color": "#AABBCC"},
    )
    assert created.status_code == 201
    static_group = created.json()
    assert static_group["name"] == "核心对标" and static_group["kind"] == "static"
    assert static_group["color"] == "#aabbcc" and static_group["rule_json"] is None
    assert static_group["member_count"] == 0 and static_group["last_recomputed_at"] is None
    static_id = static_group["id"]

    duplicate = client.post("/api/groups", json={"name": "核心对标", "kind": "static"})
    assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "CONFLICT"
    assert client.post("/api/groups", json={"name": "x" * 41}).status_code == 422

    # 规则校验错误
    no_rule = client.post("/api/groups", json={"name": "智能无规则", "kind": "smart"})
    assert no_rule.status_code == 400 and no_rule.json()["error"]["code"] == "BAD_REQUEST"
    static_with_rule = client.post("/api/groups", json={"name": "静态带规则", "kind": "static", "rule": SPEC_RULE})
    assert static_with_rule.status_code == 400
    bad_rule = client.post(
        "/api/groups",
        json={"name": "非法规则", "kind": "smart", "rule": {"conditions": [{"field": "foo", "op": "eq", "value": 1}]}},
    )
    assert bad_rule.status_code == 400
    bad_color = client.post("/api/groups", json={"name": "坏颜色", "kind": "static", "color": "red"})
    assert bad_color.status_code == 400

    # 创建智能分组：立即按规则生成成员快照
    smart_created = client.post(
        "/api/groups", json={"name": "低粉爆款型", "kind": "smart", "rule": SPEC_RULE}
    )
    assert smart_created.status_code == 201
    smart = smart_created.json()
    smart_id = smart["id"]
    assert smart["kind"] == "smart" and smart["member_count"] == 1 and smart["rule_count"] == 1
    assert smart["rule_json"]["version"] == 1 and smart["rule_json"]["match"] == "all"
    assert smart["last_recomputed_at"] is not None

    listing = client.get("/api/groups").json()
    assert listing["total"] == 2
    assert {item["name"]: item["member_count"] for item in listing["items"]} == {
        "低粉爆款型": 1,
        "核心对标": 0,
    }

    detail = client.get(f"/api/groups/{smart_id}")
    assert detail.status_code == 200
    dbody = detail.json()
    assert [m["account_id"] for m in dbody["members"]] == [match]
    assert dbody["members"][0]["added_by"] == "rule"
    assert dbody["stats"]["member_count"] == 1
    assert dbody["stats"]["avg_followers"] == 30000.0
    assert dbody["stats"]["role_counts"]["benchmark"] == 1
    assert dbody["stats"]["total_followers"] == 30000
    assert client.get(f"/api/groups/{uuid.uuid4()}").status_code == 404
    assert client.get("/api/groups/not-a-uuid").status_code == 404

    # 静态分组成员管理
    added = client.post(f"/api/groups/{static_id}/members", json={"account_id": match})
    assert added.status_code == 201 and added.json() == {
        "group_id": static_id,
        "group_kind": "static",
        "account_id": match,
        "added_by": "manual",
        "changed": True,
        "pinned": False,
    }
    added_again = client.post(f"/api/groups/{static_id}/members", json={"account_id": match})
    assert added_again.status_code == 201 and added_again.json()["changed"] is False
    assert client.post(f"/api/groups/{uuid.uuid4()}/members", json={"account_id": match}).status_code == 404
    assert client.post(f"/api/groups/{static_id}/members", json={"account_id": str(uuid.uuid4())}).status_code == 404
    assert client.post(f"/api/groups/{static_id}/members", json={"account_id": "not-a-uuid"}).status_code == 422

    # 智能分组手动加入固定成员 + 重算
    pinned = client.post(f"/api/groups/{smart_id}/members", json={"account_id": manual})
    assert pinned.status_code == 201 and pinned.json()["group_kind"] == "smart"
    recomputed = client.post(f"/api/groups/{smart_id}/recompute")
    assert recomputed.status_code == 200
    rbody = recomputed.json()
    assert rbody["matched"] == 1 and rbody["added"] == 0 and rbody["removed"] == 0
    assert rbody["manual_kept"] == 1 and rbody["member_count"] == 2
    assert rbody["recomputed_at"] is not None

    # 修改规则 → 立即重算生效（扩大粉丝上限使 other 命中）
    wider = {
        "version": 1,
        "match": "all",
        "conditions": [
            {"field": "followers", "op": "lt", "value": 100000},
            {"field": "burst_rate_30d", "op": "gte", "value": 0.2},
            {"field": "weekly_posts_30d", "op": "gte", "value": 2},
        ],
    }
    patched = client.patch(f"/api/groups/{smart_id}", json={"rule": wider})
    assert patched.status_code == 200
    pbody = patched.json()
    assert pbody["rule_json"]["conditions"][0]["value"] == 100000
    assert pbody["recomputed"]["matched"] == 2 and pbody["recomputed"]["added"] == 1
    assert pbody["member_count"] == 3 and pbody["stats"]["manual_count"] == 1
    assert {m["account_id"]: m["added_by"] for m in pbody["members"]} == {
        match: "rule",
        other: "rule",
        manual: "manual",
    }

    # PATCH 其它字段与错误路径
    renamed = client.patch(
        f"/api/groups/{static_id}",
        json={"name": "核心对标池", "description": None, "color": None},
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "核心对标池" and renamed.json()["description"] is None
    assert renamed.json()["color"] is None
    assert client.patch(f"/api/groups/{static_id}", json={}).status_code == 400
    assert client.patch(f"/api/groups/{uuid.uuid4()}", json={"name": "x"}).status_code == 404
    assert client.patch(f"/api/groups/{static_id}", json={"rule": SPEC_RULE}).status_code == 409
    assert client.patch(f"/api/groups/{smart_id}", json={"rule": None}).status_code == 400
    assert client.patch(f"/api/groups/{smart_id}", json={"name": "核心对标池"}).status_code == 409
    assert client.patch(f"/api/groups/{smart_id}", json={"rule": {"conditions": []}}).status_code == 400

    # 重算错误路径与全量重算
    assert client.post(f"/api/groups/{static_id}/recompute").status_code == 409
    assert client.post(f"/api/groups/{uuid.uuid4()}/recompute").status_code == 404
    all_recomputed = client.post("/api/groups/recompute")
    assert all_recomputed.status_code == 200
    assert all_recomputed.json()["groups"] == 1
    assert all_recomputed.json()["results"][0]["group_id"] == smart_id

    # 标签数据存在，用于验证删除分组不删账号与标签
    custom_tag = client.post("/api/tags", json={"name": "家装赛道"}).json()
    assert client.post(f"/api/accounts/{match}/tags", json={"tag_id": custom_tag["id"]}).status_code == 201

    # 移除成员
    removed = client.delete(f"/api/groups/{static_id}/members/{match}")
    assert removed.status_code == 200 and removed.json() == {
        "group_id": static_id,
        "account_id": match,
        "removed": True,
    }
    removed_again = client.delete(f"/api/groups/{static_id}/members/{match}")
    assert removed_again.status_code == 200 and removed_again.json()["removed"] is False
    assert client.delete(f"/api/groups/{uuid.uuid4()}/members/{match}").status_code == 404

    # 删除分组：不删账号、作品、标签
    deleted_static = client.delete(f"/api/groups/{static_id}")
    assert deleted_static.status_code == 200 and deleted_static.json() == {
        "deleted": True,
        "removed_members": 0,
    }
    deleted_smart = client.delete(f"/api/groups/{smart_id}")
    assert deleted_smart.status_code == 200 and deleted_smart.json() == {
        "deleted": True,
        "removed_members": 3,
    }
    assert client.delete(f"/api/groups/{uuid.uuid4()}").status_code == 404
    assert client.get(f"/api/groups/{smart_id}").status_code == 404
    assert conn.execute("SELECT count(*) FROM group_members").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM accounts").fetchone()[0] == 3
    assert conn.execute("SELECT count(*) FROM works WHERE account_id = %s", (match,)).fetchone()[0] == 12
    account_detail = client.get(f"/api/accounts/{match}")
    assert account_detail.status_code == 200 and account_detail.json()["nickname"] == "账号-api_g_match"
    account_tags = client.get(f"/api/accounts/{match}/tags")
    assert account_tags.status_code == 200
    assert [t["name"] for t in account_tags.json()["items"]] == ["家装赛道"]
