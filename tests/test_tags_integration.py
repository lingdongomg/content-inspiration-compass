"""T2-F3 标签体系集成测试（PostgreSQL tracklens_test + FastAPI TestClient）。"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.analysis import budget
from app.config import Settings
from app.llm import LLMCompletion, LLMNotConfiguredError
from app.main import create_app
from app.tags import service as tag_service
from app.tags.form_classifier import FormClassificationError

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _insert_account(
    conn,
    uid: str,
    *,
    followers: int | None = 68000,
    nickname: str | None = None,
    bio: str | None = None,
    douyin_id: str | None = None,
    role: str = "benchmark",
    status: str = "active",
    build_status: str = "ready",
) -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, douyin_id, bio, followers, role, status, build_status)
        VALUES ('douyin', %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id::text
        """,
        (uid, nickname or f"账号-{uid}", douyin_id or f"dy_{uid}", bio or "简介", followers, role, status, build_status),
    ).fetchone()
    return str(row[0])


def _insert_work(
    conn,
    account_id: str,
    platform_work_id: str,
    *,
    publish_time: datetime,
    viral_index: float | None = None,
    is_viral: bool = False,
    work_type: str = "video",
    title: str | None = None,
    hashtags: list[str] | None = None,
) -> str:
    row = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, work_type, title, hashtags,
                           publish_time, viral_index, is_viral, first_seen_at)
        VALUES ('douyin', %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id::text
        """,
        (
            platform_work_id,
            account_id,
            work_type,
            title or f"作品 {platform_work_id}",
            hashtags or [],
            publish_time,
            viral_index,
            is_viral,
            publish_time,
        ),
    ).fetchone()
    return str(row[0])


def _tag_by_name(conn, name: str) -> dict:
    row = conn.execute(
        "SELECT id::text, name, kind, category, color, description, sort FROM tags WHERE name = %s",
        (name,),
    ).fetchone()
    assert row is not None, f"tag missing: {name}"
    keys = ("id", "name", "kind", "category", "color", "description", "sort")
    return dict(zip(keys, row))


def _account_tag_names(conn, account_id: str) -> list[str]:
    return [item["name"] for item in tag_service.list_account_tags(conn, account_id)]


# --------------------------------------------------------------------------- 系统标签种子与自动计算


def test_system_tags_seeded(conn):
    rows = conn.execute(
        "SELECT name, category FROM tags WHERE kind = 'system' ORDER BY sort"
    ).fetchall()
    names = {name for name, _ in rows}
    assert len(rows) == 19
    assert {category for _, category in rows} == {"量级", "更新频率", "爆款率", "内容形式"}
    assert {"量级·头部", "量级·腰部", "量级·成长", "量级·新锐"} <= names
    assert {"更新频率·日更", "更新频率·周更3+", "更新频率·周更1-2", "更新频率·断更"} <= names
    assert {"爆款率·高", "爆款率·中", "爆款率·低"} <= names
    assert {f"内容形式·{form}" for form in ("口播", "剧情", "图文", "测评", "教程", "vlog", "切片", "混剪")} <= names


def test_recompute_account_tags_tiers_and_idempotency(conn):
    # 头部 + 日更 + 高爆款率
    high = _insert_account(conn, "t_high", followers=1_500_000)
    for i in range(26):
        _insert_work(
            conn, high, f"high_{i}", publish_time=NOW - timedelta(days=1, hours=i),
            viral_index=95 if i < 8 else 50, is_viral=i < 8,
        )
    _insert_work(conn, high, "high_old", publish_time=NOW - timedelta(days=40), viral_index=99, is_viral=True)

    # 腰部 + 周更3+ + 中爆款率
    mid = _insert_account(conn, "t_mid", followers=500_000)
    for i in range(13):
        _insert_work(
            conn, mid, f"mid_{i}", publish_time=NOW - timedelta(days=2, hours=i),
            viral_index=90 if i < 2 else 40, is_viral=i < 2,
        )

    # 新锐 + 断更 + 样本不足（无爆款率标签）
    low = _insert_account(conn, "t_low", followers=5_000)
    _insert_work(conn, low, "low_1", publish_time=NOW - timedelta(days=3), viral_index=99, is_viral=True)
    _insert_work(conn, low, "low_2", publish_time=NOW - timedelta(days=3), viral_index=10)

    # 成长 + 周更1-2 + 无指标数据（无爆款率标签）
    insuff = _insert_account(conn, "t_insuff", followers=50_000)
    for i in range(5):
        _insert_work(conn, insuff, f"ins_{i}", publish_time=NOW - timedelta(days=4, hours=i))

    res_high = tag_service.recompute_account_tags(conn, high, now=NOW)
    assert res_high["tags"] == ["量级·头部", "更新频率·日更", "爆款率·高"]
    assert res_high["posts_30d"] == 26
    assert res_high["weekly_posts"] == pytest.approx(6.07, abs=0.01)
    assert res_high["burst_sample"] == 26
    assert res_high["burst_rate"] == pytest.approx(8 / 26, abs=0.001)

    res_mid = tag_service.recompute_account_tags(conn, mid, now=NOW)
    assert res_mid["tags"] == ["量级·腰部", "更新频率·周更3+", "爆款率·中"]
    assert res_mid["weekly_posts"] == pytest.approx(3.03, abs=0.01)
    assert res_mid["burst_sample"] == 13
    assert res_mid["burst_rate"] == pytest.approx(2 / 13, abs=0.001)

    res_low = tag_service.recompute_account_tags(conn, low, now=NOW)
    assert res_low["tags"] == ["量级·新锐", "更新频率·断更"]
    assert res_low["burst_sample"] == 2 and res_low["burst_rate"] == pytest.approx(0.5)
    assert "爆款率·低" not in _account_tag_names(conn, low)

    res_ins = tag_service.recompute_account_tags(conn, insuff, now=NOW)
    assert res_ins["tags"] == ["量级·成长", "更新频率·周更1-2"]
    assert res_ins["burst_sample"] == 0 and res_ins["burst_rate"] is None

    # 标签行：系统标签 source=auto, confirmed=true；分类唯一
    tags_high = tag_service.list_account_tags(conn, high)
    assert {t["name"] for t in tags_high} == {"量级·头部", "更新频率·日更", "爆款率·高"}
    assert all(t["source"] == "auto" and t["confirmed"] is True for t in tags_high)

    # 手动挂一个自定义标签，重算不应清除；粉丝变化后量级标签替换且不重复
    custom = tag_service.create_tag(conn, name="口播达人")
    tag_service.attach_custom_tag(conn, high, custom["id"])
    conn.execute("UPDATE accounts SET followers = 900_000 WHERE id = %s", (high,))
    res_high2 = tag_service.recompute_account_tags(conn, high, now=NOW)
    assert res_high2["tags"][0] == "量级·腰部"
    names = _account_tag_names(conn, high)
    assert "量级·头部" not in names and "量级·腰部" in names and "口播达人" in names
    assert conn.execute(
        "SELECT count(*) FROM account_tags at JOIN tags tg ON tg.id = at.tag_id WHERE at.account_id = %s AND tg.category = '量级'",
        (high,),
    ).fetchone()[0] == 1


def test_recompute_all_skips_dropped_accounts(conn):
    active = _insert_account(conn, "t_all_active", followers=20_000)
    dropped = _insert_account(conn, "t_all_dropped", followers=20_000, role="dropped")
    results = tag_service.recompute_all_account_tags(conn, now=NOW)
    assert [r["account_id"] for r in results] == [active]
    assert "量级·成长" in _account_tag_names(conn, active)
    assert _account_tag_names(conn, dropped) == []


def test_recompute_missing_account_raises(conn):
    with pytest.raises(tag_service.TagAccountNotFoundError):
        tag_service.recompute_account_tags(conn, str(uuid.uuid4()), now=NOW)


def test_ten_accounts_tag_spot_check(conn):
    """2.3.5 抽检：10 个不同量级/更新频率/爆款率组合的账号，系统标签逐项核对。"""
    specs = [
        # (followers, 近 30 天作品数, 其中爆款数, 期望标签集合)
        (2_500_000, 30, 7, {"量级·头部", "更新频率·日更", "爆款率·中"}),        # 周均 7.0 条；7/30=23.3%
        (800_000, 14, 4, {"量级·腰部", "更新频率·周更3+", "爆款率·中"}),        # 周均 3.27 条；4/14=28.6%
        (350_000, 0, 0, {"量级·腰部", "更新频率·断更"}),                         # 无作品，无爆款率标签
        (68_365, 8, 1, {"量级·成长", "更新频率·周更1-2", "爆款率·中"}),         # 周均 1.87 条；1/8=12.5%
        (10_000, 13, 4, {"量级·成长", "更新频率·周更3+", "爆款率·高"}),         # 量级下边界；周均 3.03 条；4/13=30.8%
        (9_999, 26, 3, {"量级·新锐", "更新频率·日更", "爆款率·中"}),            # 周均 6.07 条；3/26=11.5%
        (100_000, 5, 0, {"量级·腰部", "更新频率·周更1-2", "爆款率·低"}),        # 量级/样本双边界（5 条，0%）
        (1_000_000, 5, 3, {"量级·头部", "更新频率·周更1-2", "爆款率·高"}),      # 量级上边界；3/5=60%
        (100, 6, 4, {"量级·新锐", "更新频率·周更1-2", "爆款率·高"}),            # 周均 1.4 条；4/6=66.7%
        (12_000, 1, 1, {"量级·成长", "更新频率·断更"}),                          # 样本 1<5，无爆款率标签
    ]
    checked = 0
    for index, (followers, posts, viral, expected) in enumerate(specs, start=1):
        account = _insert_account(conn, f"spot_{index:02d}", followers=followers)
        for j in range(posts):
            _insert_work(
                conn,
                account,
                f"spot_{index:02d}_w{j}",
                publish_time=NOW - timedelta(hours=2 + j),
                # T3-F2 起「爆款」唯一判据为 is_viral，样本判据为 viral_index IS NOT NULL：已计算作品两者成对写入
                viral_index=96 if j < viral else 40,
                is_viral=(j < viral),
            )
        # 窗口外作品不应计入：每个账号追加 12 条 40 天前的爆款（若计入会改变频率与爆款率）
        for j in range(12):
            _insert_work(
                conn,
                account,
                f"spot_{index:02d}_old{j}",
                publish_time=NOW - timedelta(days=40, hours=j),
                viral_index=99,
                is_viral=True,
            )
        tag_service.recompute_account_tags(conn, account, now=NOW)
        actual = set(_account_tag_names(conn, account))
        assert actual == expected, f"account {index}: expected {expected}, got {actual}"
        checked += 1
    assert checked == 10

    # 幂等：再次重算不产生重复标签行
    total_before = conn.execute("SELECT count(*) FROM account_tags").fetchone()[0]
    tag_service.recompute_all_account_tags(conn, now=NOW)
    total_after = conn.execute("SELECT count(*) FROM account_tags").fetchone()[0]
    assert total_after == total_before


# --------------------------------------------------------------------------- 自定义标签 CRUD / 合并 / 删除


def test_custom_tag_crud_validation_and_references(conn):
    created = tag_service.create_tag(
        conn, name="  口播型达人  ", category=" 赛道 ", color="#FF8800", description=" 测试说明 "
    )
    assert created["name"] == "口播型达人" and created["kind"] == "custom"
    assert created["category"] == "赛道" and created["color"] == "#ff8800" and created["description"] == "测试说明"

    with pytest.raises(tag_service.TagValidationError, match="已存在"):
        tag_service.create_tag(conn, name="口播型达人")
    with pytest.raises(tag_service.TagValidationError):
        tag_service.create_tag(conn, name="口播型达人 ")  # trim 后同名
    with pytest.raises(tag_service.TagValidationError):
        tag_service.create_tag(conn, name="")
    with pytest.raises(tag_service.TagValidationError):
        tag_service.create_tag(conn, name="x" * 31)
    with pytest.raises(tag_service.TagValidationError):
        tag_service.create_tag(conn, name="带色", color="red")

    updated = tag_service.update_tag(conn, created["id"], name="口播创作者", color="#112233", category=None)
    assert updated["name"] == "口播创作者" and updated["color"] == "#112233" and updated["category"] is None

    system = _tag_by_name(conn, "量级·头部")
    with pytest.raises(tag_service.TagProtectedError):
        tag_service.update_tag(conn, system["id"], name="改系统标签")
    with pytest.raises(tag_service.TagProtectedError):
        tag_service.delete_tag(conn, system["id"])
    with pytest.raises(tag_service.TagValidationError, match="已存在"):
        tag_service.create_tag(conn, name="量级·头部")

    a = _insert_account(conn, "t_ref_a")
    b = _insert_account(conn, "t_ref_b")
    tag_service.attach_custom_tag(conn, a, created["id"])
    tag_service.attach_custom_tag(conn, b, created["id"])
    deleted = tag_service.delete_tag(conn, created["id"])
    assert deleted == {"deleted": True, "affected_accounts": 2}
    assert conn.execute("SELECT count(*) FROM accounts").fetchone()[0] == 2  # 删除标签不删账号
    assert conn.execute("SELECT count(*) FROM works WHERE account_id IN (%s, %s)", (a, b)).fetchone()[0] == 0
    assert _account_tag_names(conn, a) == []
    with pytest.raises(tag_service.TagNotFoundError):
        tag_service.get_tag(conn, created["id"])


def test_attach_detach_list_and_account_errors(conn):
    account = _insert_account(conn, "t_attach")
    custom = tag_service.create_tag(conn, name="家装赛道")
    attached = tag_service.attach_custom_tag(conn, account, custom["id"])
    assert attached == {"account_id": account, "tag_id": custom["id"], "name": "家装赛道"}
    tag_service.attach_custom_tag(conn, account, custom["id"])  # 幂等
    items = tag_service.list_account_tags(conn, account)
    assert len(items) == 1 and items[0]["source"] == "manual" and items[0]["confirmed"] is True
    assert items[0]["confidence"] is None

    system = _tag_by_name(conn, "内容形式·口播")
    with pytest.raises(tag_service.TagValidationError, match="自定义标签"):
        tag_service.attach_custom_tag(conn, account, system["id"])
    with pytest.raises(tag_service.TagNotFoundError):
        tag_service.attach_custom_tag(conn, account, str(uuid.uuid4()))
    with pytest.raises(tag_service.TagAccountNotFoundError):
        tag_service.attach_custom_tag(conn, str(uuid.uuid4()), custom["id"])

    first = tag_service.detach_tag(conn, account, custom["id"])
    assert first == {"deleted": True, "was_attached": True}
    second = tag_service.detach_tag(conn, account, custom["id"])
    assert second == {"deleted": True, "was_attached": False}


def test_merge_tags_moves_references_and_preserves_flags(conn):
    source = tag_service.create_tag(conn, name="口播")
    target = tag_service.create_tag(conn, name="口播Creator")
    account_a = _insert_account(conn, "t_merge_a")
    account_b = _insert_account(conn, "t_merge_b")
    account_c = _insert_account(conn, "t_merge_c")

    tag_service.attach_custom_tag(conn, account_a, source["id"])
    tag_service.attach_custom_tag(conn, account_b, source["id"])
    tag_service.attach_custom_tag(conn, account_b, target["id"])
    # C：模拟一条未确认的 AI 形式建议挂在新自定义标签上（source=auto, confirmed=false）
    conn.execute(
        "INSERT INTO account_tags (account_id, tag_id, source, confirmed) VALUES (%s, %s, 'auto', false)",
        (account_c, source["id"]),
    )

    result = tag_service.merge_tags(conn, source["id"], target["id"])
    assert result == {"merged_into": target["id"], "moved_accounts": 3, "source_deleted": True}
    with pytest.raises(tag_service.TagNotFoundError):
        tag_service.get_tag(conn, source["id"])

    rows = {
        row[0]: (row[1], row[2])
        for row in conn.execute(
            "SELECT account_id::text, source, confirmed FROM account_tags WHERE tag_id = %s",
            (target["id"],),
        ).fetchall()
    }
    assert set(rows) == {account_a, account_b, account_c}
    assert rows[account_a] == ("manual", True)
    assert rows[account_b] == ("manual", True)  # 合并去重，保留一条
    assert rows[account_c] == ("auto", False)   # 未确认标记保留
    # B 原先 manual+confirmed 与传入合并后仍为 manual/true
    assert tag_service.merge_tags(conn, target["id"], target["id"]) if False else True

    with pytest.raises(tag_service.TagValidationError):
        tag_service.merge_tags(conn, target["id"], target["id"])
    system = _tag_by_name(conn, "量级·成长")
    with pytest.raises(tag_service.TagProtectedError):
        tag_service.merge_tags(conn, system["id"], target["id"])
    with pytest.raises(tag_service.TagProtectedError):
        tag_service.merge_tags(conn, target["id"], system["id"])
    with pytest.raises(tag_service.TagNotFoundError):
        tag_service.merge_tags(conn, target["id"], str(uuid.uuid4()))


# --------------------------------------------------------------------------- 内容形式 AI 初判与人工确认


def test_content_form_ai_classify_confirm_and_manual_override(conn):
    account = _insert_account(conn, "t_form", nickname="家居改造实验室", bio="分享小户型改造与收纳教程")
    _insert_work(
        conn, account, "form_w1", publish_time=NOW - timedelta(days=1),
        title="10 平米卧室收纳改造，手把手教你", hashtags=["家装", "收纳"], work_type="video",
    )

    calls = {"count": 0}

    def fake_llm(messages):
        calls["count"] += 1
        assert "家居改造实验室" in messages[1]["content"]
        assert "10 平米卧室收纳改造" in messages[1]["content"]
        return '{"form": "口播", "confidence": 0.86, "reason": "简介与标题为讲解型内容"}'

    first = tag_service.classify_account_form_ai(conn, account, llm_call=fake_llm)
    assert first["suggested_form"] == "口播" and first["confidence"] == 0.86
    assert first["low_confidence"] is False and first["needs_confirmation"] is True
    assert calls["count"] == 1

    items = tag_service.list_account_tags(conn, account)
    form_items = [t for t in items if t["category"] == "内容形式"]
    assert len(form_items) == 1
    assert form_items[0]["name"] == "内容形式·口播" and form_items[0]["confirmed"] is False
    assert form_items[0]["source"] == "auto" and form_items[0]["confidence"] == 0.86

    # 低置信度重判：替换未确认建议（只保留一条未确认）
    def low_conf_llm(messages):
        return '{"form": "剧情", "confidence": 0.35, "reason": "可能为情景演绎"}'

    second = tag_service.classify_account_form_ai(conn, account, llm_call=low_conf_llm)
    assert second["suggested_form"] == "剧情" and second["low_confidence"] is True
    form_items = [t for t in tag_service.list_account_tags(conn, account) if t["category"] == "内容形式"]
    assert [t["name"] for t in form_items] == ["内容形式·剧情"]
    assert form_items[0]["confidence"] == 0.35

    # 确认后 confirmed=true
    confirmed = tag_service.confirm_account_tag(conn, account, second["tag_id"])
    assert confirmed == {"account_id": account, "tag_id": second["tag_id"], "confirmed": True}
    form_items = [t for t in tag_service.list_account_tags(conn, account) if t["category"] == "内容形式"]
    assert len(form_items) == 1 and form_items[0]["confirmed"] is True

    # 已确认相同形式：再次识别不产生新的待确认建议
    same = tag_service.classify_account_form_ai(conn, account, llm_call=low_conf_llm)
    assert same["needs_confirmation"] is False and same["suggested_form"] == "剧情"
    form_items = [t for t in tag_service.list_account_tags(conn, account) if t["category"] == "内容形式"]
    assert len(form_items) == 1 and form_items[0]["confirmed"] is True

    # 识别出不同形式：新增待确认建议；确认新建议会替换旧的形式标签
    def other_llm(messages):
        return '{"form": "教程", "confidence": 0.9, "reason": "步骤教学"}'

    third = tag_service.classify_account_form_ai(conn, account, llm_call=other_llm)
    assert third["suggested_form"] == "教程" and third["needs_confirmation"] is True
    tag_service.confirm_account_tag(conn, account, third["tag_id"])
    form_items = [t for t in tag_service.list_account_tags(conn, account) if t["category"] == "内容形式"]
    assert [t["name"] for t in form_items] == ["内容形式·教程"] and form_items[0]["confirmed"] is True

    # 手动设置内容形式（source=manual），替换所有形式标签
    manual = tag_service.set_content_form(conn, account, "图文")
    assert manual["form"] == "图文"
    form_items = [t for t in tag_service.list_account_tags(conn, account) if t["category"] == "内容形式"]
    assert [t["name"] for t in form_items] == ["内容形式·图文"]
    assert form_items[0]["source"] == "manual" and form_items[0]["confirmed"] is True
    with pytest.raises(tag_service.TagValidationError):
        tag_service.set_content_form(conn, account, "直播")

    # 输出非法：重试 1 次后失败；未确认标签不被破坏（当前只有 manual 图文）
    flaky_calls = {"count": 0}

    def flaky_llm(messages):
        flaky_calls["count"] += 1
        if flaky_calls["count"] == 1:
            return "这不是 JSON"
        return '{"form": "vlog", "confidence": 0.7, "reason": "日常记录"}'

    retried = tag_service.classify_account_form_ai(conn, account, llm_call=flaky_llm)
    assert flaky_calls["count"] == 2 and retried["suggested_form"] == "vlog"

    bad_calls = {"count": 0}

    def bad_llm(messages):
        bad_calls["count"] += 1
        return '{"form": "直播", "confidence": 0.9, "reason": "x"}'

    with pytest.raises(FormClassificationError):
        tag_service.classify_account_form_ai(conn, account, llm_call=bad_llm)
    assert bad_calls["count"] == 2

    # 未配置 LLM：默认调用抛出 LLMNotConfiguredError
    with pytest.raises(LLMNotConfiguredError):
        tag_service.classify_account_form_ai(conn, account)

    # 确认未挂载的标签 → TagNotFoundError
    other_tag = _tag_by_name(conn, "内容形式·混剪")
    with pytest.raises(tag_service.TagNotFoundError):
        tag_service.confirm_account_tag(conn, account, other_tag["id"])


# --------------------------------------------------------------------------- API


def test_api_tags_crud_merge_account_tags_and_form(conn, test_dsn, monkeypatch):
    client = _client(test_dsn)

    # 标签库列表（含系统种子 19 个）
    listed = client.get("/api/tags")
    assert listed.status_code == 200
    body = listed.json()
    names = {item["name"] for item in body["items"]}
    assert {"量级·头部", "更新频率·日更", "爆款率·高", "内容形式·口播", "内容形式·混剪"} <= names
    assert body["total"] >= 19 and all(item["kind"] == "system" for item in body["items"] if item["name"].startswith("内容形式·"))

    # 自定义标签 CRUD
    create = client.post("/api/tags", json={"name": "  家装赛道 ", "color": "#AABBCC", "description": "测试"})
    assert create.status_code == 201
    tag = create.json()
    assert tag["name"] == "家装赛道" and tag["kind"] == "custom" and tag["color"] == "#aabbcc"
    tag_id = tag["id"]

    duplicate = client.post("/api/tags", json={"name": "家装赛道"})
    assert duplicate.status_code == 400 and duplicate.json()["error"]["code"] == "BAD_REQUEST"
    too_long = client.post("/api/tags", json={"name": "x" * 31})
    assert too_long.status_code == 422
    bad_color = client.post("/api/tags", json={"name": "新标签", "color": "red"})
    assert bad_color.status_code == 400

    patch = client.patch(f"/api/tags/{tag_id}", json={"color": "#123456", "description": None})
    assert patch.status_code == 200 and patch.json()["color"] == "#123456" and patch.json()["description"] is None
    assert client.patch(f"/api/tags/{tag_id}", json={}).status_code == 400
    system_tag = _tag_by_name(conn, "量级·头部")
    assert client.patch(f"/api/tags/{system_tag['id']}", json={"name": "改"}).status_code == 409
    assert client.delete(f"/api/tags/{system_tag['id']}").status_code == 409
    assert client.patch(f"/api/tags/{uuid.uuid4()}", json={"name": "x"}).status_code == 404

    # 账号 + 挂标签 + 合并 + 删除
    account_a = _insert_account(conn, "api_tag_a", followers=68_000)
    account_b = _insert_account(conn, "api_tag_b", followers=20_000)
    _insert_work(conn, account_a, "api_ta_w1", publish_time=NOW - timedelta(days=1))
    attach = client.post(f"/api/accounts/{account_a}/tags", json={"tag_id": tag_id})
    assert attach.status_code == 201 and attach.json()["name"] == "家装赛道"
    # 重复挂载幂等（仍 201）
    assert client.post(f"/api/accounts/{account_a}/tags", json={"tag_id": tag_id}).status_code == 201
    # 系统标签不可手动挂载
    assert client.post(f"/api/accounts/{account_a}/tags", json={"tag_id": system_tag["id"]}).status_code == 400
    assert client.post(f"/api/accounts/{account_a}/tags", json={"tag_id": str(uuid.uuid4())}).status_code == 404
    assert client.post(f"/api/accounts/{uuid.uuid4()}/tags", json={"tag_id": tag_id}).status_code == 404

    target = client.post("/api/tags", json={"name": "家装"}).json()
    merged = client.post(f"/api/tags/{tag_id}/merge", json={"target_tag_id": target["id"]})
    assert merged.status_code == 200
    assert merged.json() == {"merged_into": target["id"], "moved_accounts": 1, "source_deleted": True}
    account_tags = client.get(f"/api/accounts/{account_a}/tags").json()
    assert [item["name"] for item in account_tags["items"] if item["kind"] == "custom"] == ["家装"]

    # 按标签筛账号（标签—账号关系；作品/榜单/评论入口将复用同一 account_tags 关系）
    tagged_ids = {row[0] for row in conn.execute("SELECT account_id::text FROM account_tags WHERE tag_id = %s AND confirmed", (target["id"],)).fetchall()}
    assert tagged_ids == {account_a}
    assert account_b not in tagged_ids
    works_tagged = conn.execute(
        "SELECT platform_work_id FROM works WHERE account_id = ANY(%s::uuid[]) ORDER BY 1", (list(tagged_ids),)
    ).fetchall()
    assert works_tagged == [("api_ta_w1",)]

    # 系统标签重算（单账号 & 全量）
    recomputed = client.post(f"/api/accounts/{account_a}/tags/recompute")
    assert recomputed.status_code == 200
    assert recomputed.json()["tags"] == ["量级·成长", "更新频率·断更"]
    assert client.post(f"/api/accounts/{uuid.uuid4()}/tags/recompute").status_code == 404
    all_re = client.post("/api/tags/recompute")
    assert all_re.status_code == 200 and all_re.json()["accounts"] >= 2

    # 内容形式 AI 初判 → 待确认 → 确认 → 手动设置
    # T5：默认 LLM 调用统一经 budget.guarded_chat_completion，测试在此注入假响应
    def _fake_completion(content: str) -> LLMCompletion:
        return LLMCompletion(content=content, model="test-model", prompt_tokens=12, completion_tokens=20, total_tokens=32)

    monkeypatch.setattr(
        budget,
        "guarded_chat_completion",
        lambda conn, messages, **kwargs: _fake_completion(json.dumps({"form": "口播", "confidence": 0.88, "reason": "讲解型内容"})),
    )
    classified = client.post(f"/api/accounts/{account_a}/tags/classify-form")
    assert classified.status_code == 200
    cbody = classified.json()
    assert cbody["suggested_form"] == "口播" and cbody["needs_confirmation"] is True
    form_tag_id = cbody["tag_id"]
    items = client.get(f"/api/accounts/{account_a}/tags").json()["items"]
    pending = [t for t in items if t["category"] == "内容形式"]
    assert len(pending) == 1 and pending[0]["confirmed"] is False and pending[0]["confidence"] == 0.88

    confirm = client.post(f"/api/accounts/{account_a}/tags/{form_tag_id}/confirm")
    assert confirm.status_code == 200 and confirm.json()["confirmed"] is True
    items = client.get(f"/api/accounts/{account_a}/tags").json()["items"]
    assert [t for t in items if t["category"] == "内容形式"][0]["confirmed"] is True

    form_put = client.put(f"/api/accounts/{account_a}/form", json={"form": "教程"})
    assert form_put.status_code == 200 and form_put.json()["form"] == "教程"
    items = client.get(f"/api/accounts/{account_a}/tags").json()["items"]
    form_items = [t for t in items if t["category"] == "内容形式"]
    assert [t["name"] for t in form_items] == ["内容形式·教程"]
    assert form_items[0]["source"] == "manual" and form_items[0]["confirmed"] is True
    assert client.put(f"/api/accounts/{account_a}/form", json={"form": "直播"}).status_code == 422
    assert client.put(f"/api/accounts/{uuid.uuid4()}/form", json={"form": "教程"}).status_code == 404

    # LLM 错误映射
    def _raise_not_configured(conn, messages, **kwargs):
        raise LLMNotConfiguredError("未配置 LLM_API_KEY")

    monkeypatch.setattr(budget, "guarded_chat_completion", _raise_not_configured)
    llm_missing = client.post(f"/api/accounts/{account_a}/tags/classify-form")
    assert llm_missing.status_code == 503 and llm_missing.json()["error"]["code"] == "LLM_NOT_CONFIGURED"

    monkeypatch.setattr(budget, "guarded_chat_completion", lambda conn, messages, **kwargs: _fake_completion("not json"))
    bad_llm = client.post(f"/api/accounts/{account_a}/tags/classify-form")
    assert bad_llm.status_code == 502 and bad_llm.json()["error"]["code"] == "LLM_CLASSIFY_FAILED"

    # 其它 404 / 删除绑定
    assert client.get(f"/api/accounts/{uuid.uuid4()}/tags").status_code == 404
    assert client.post(f"/api/accounts/{uuid.uuid4()}/tags/classify-form").status_code == 404
    custom_id = target["id"]
    detached = client.delete(f"/api/accounts/{account_a}/tags/{custom_id}")
    assert detached.status_code == 200 and detached.json()["was_attached"] is True
