"""P1-F5 AI 脚本大纲测试：生成/查询/编辑/覆盖确认、LLM 预算与未配置、输出校验。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from app.analysis import budget
from app.config import Settings
from app.main import create_app
from app.topics import script as script_service

VALID_DRAFT = {
    "hooks": ["装修预算总是超？先看这 3 个坑", "5 万装完 100 平，我做对了什么", "别急着签合同，预算表先这么列"],
    "outline": [
        {"part": "开场钩子", "content": "用超支痛点开场，3 秒抛出反差数字"},
        {"part": "干货拆解", "content": "拆 3 个预算分配比例，配表格 B-roll"},
        {"part": "结尾引导", "content": "引导评论区留面积，领取预算模板"},
    ],
    "script": "装修预算总是超？今天用 3 分钟告诉你怎么把钱花在刀刃上……（完整口播稿）",
    "title_variants": ["装修预算不超支的 3 个方法", "5 万装完 100 平预算表"],
    "shooting_notes": ["开场用近景口播，字幕加大数字", "拆解段落配预算表截图"],
}


def _client(test_dsn: str, **overrides) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING", **overrides)))


def _create_topic(client: TestClient) -> str:
    resp = client.post(
        "/api/topics",
        json={
            "title_candidates": ["装修预算避坑指南"],
            "angle": "教新手列装修预算",
            "audience": "首次装修的年轻人",
            "expected_highlight": "3 个超支坑",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_validate_script_draft_unit():
    draft = script_service.validate_script_draft(VALID_DRAFT)
    assert draft["hooks"] == VALID_DRAFT["hooks"] and len(draft["outline"]) == 3
    assert draft["shooting_notes"] == VALID_DRAFT["shooting_notes"]

    # shooting_notes 可缺省；hooks/outline/script/title_variants 必填
    minimal = {"hooks": ["钩子"], "outline": [{"part": "开场", "content": "内容"}], "script": "口播", "title_variants": ["标题"]}
    cleaned = script_service.validate_script_draft(minimal)
    assert cleaned["shooting_notes"] == []

    # 截断与上限
    noisy = {
        "hooks": ["长" * 500, "  ", "有效"] + [f"钩子{i}" for i in range(10)],
        "outline": [{"part": "段" * 200, "content": "内" * 900} for _ in range(20)],
        "script": "稿" * 9000,
        "title_variants": ["标" * 300] + [f"标题{i}" for i in range(20)],
        "shooting_notes": ["提" * 400] * 20,
    }
    result = script_service.validate_script_draft(noisy)
    assert len(result["hooks"]) == script_service.MAX_HOOKS and len(result["hooks"][0]) == script_service.HOOK_MAX_LEN
    assert result["hooks"][0] == "长" * 200  # 空项被剔除后仍取到有效内容
    assert len(result["outline"]) == script_service.MAX_OUTLINE_ITEMS
    assert len(result["outline"][0]["part"]) == script_service.OUTLINE_PART_MAX_LEN
    assert len(result["outline"][0]["content"]) == script_service.OUTLINE_CONTENT_MAX_LEN
    assert len(result["script"]) == script_service.SCRIPT_MAX_LEN
    assert len(result["title_variants"]) == script_service.MAX_TITLE_VARIANTS
    assert len(result["title_variants"][0]) == script_service.TITLE_VARIANT_MAX_LEN
    assert len(result["shooting_notes"]) == script_service.MAX_SHOOTING_NOTES
    assert len(result["shooting_notes"][0]) == script_service.SHOOTING_NOTE_MAX_LEN

    import pytest

    for bad in (
        "not-a-dict",
        {**VALID_DRAFT, "hooks": []},
        {**VALID_DRAFT, "hooks": "not-list"},
        {**VALID_DRAFT, "outline": []},
        {**VALID_DRAFT, "outline": [{"part": "只有段落名"}]},
        {**VALID_DRAFT, "script": "   "},
        {**VALID_DRAFT, "title_variants": []},
        {**VALID_DRAFT, "shooting_notes": "not-list"},
    ):
        with pytest.raises(script_service.ScriptOutputError):
            script_service.validate_script_draft(bad)


def test_script_generate_edit_and_overwrite_confirm(conn, test_dsn, monkeypatch):
    client = _client(test_dsn)
    topic_id = _create_topic(client)

    empty = client.get(f"/api/topics/{topic_id}/script")
    assert empty.status_code == 200, empty.text
    assert empty.json()["status"] == "none" and empty.json()["draft"] is None

    # 不存在的选题 → 404
    assert client.get(f"/api/topics/{uuid4()}/script").status_code == 404
    assert client.post(f"/api/topics/{uuid4()}/script/generate", json={}).status_code == 404
    assert client.put(f"/api/topics/{uuid4()}/script", json={"draft": VALID_DRAFT}).status_code == 404
    assert client.get("/api/topics/not-a-uuid/script").status_code == 404

    calls: list[dict] = []

    def fake_guard(conn_arg, messages, **kwargs):
        calls.append({"messages": messages, **kwargs})
        return SimpleNamespace(content=json.dumps(VALID_DRAFT, ensure_ascii=False), model="stub-model")

    monkeypatch.setattr(script_service.budget, "guarded_chat_completion", fake_guard)

    generated = client.post(
        f"/api/topics/{topic_id}/script/generate",
        json={"requirements": "口语化一点，多用短句", "duration_sec": 90},
    )
    assert generated.status_code == 200, generated.text
    body = generated.json()
    assert body["status"] == "draft" and body["edited_by_user"] is False
    assert body["draft"] == VALID_DRAFT and body["ai_original"] == VALID_DRAFT
    assert body["requirements"] == "口语化一点，多用短句" and body["duration_sec"] == 90
    assert body["model"] == "stub-model" and body["prompt_version"] == "topic_script_v1"
    assert body["generated_at"] is not None
    assert len(calls) == 1
    assert calls[0]["purpose"] == "topic_script" and calls[0]["json_mode"] is True
    system_prompt, user_prompt = calls[0]["messages"][0]["content"], calls[0]["messages"][1]["content"]
    assert "topic_script_v1" in system_prompt
    assert "装修预算避坑指南" in user_prompt and "口语化一点，多用短句" in user_prompt and "90" in user_prompt

    fetched = client.get(f"/api/topics/{topic_id}/script").json()
    assert fetched["status"] == "draft" and fetched["draft"]["script"] == VALID_DRAFT["script"]

    # 人工编辑保存：保留 ai_original，status=edited
    edited_draft = {**VALID_DRAFT, "script": "人工改写后的口播稿……", "hooks": ["人工改写的钩子"]}
    saved = client.put(f"/api/topics/{topic_id}/script", json={"draft": edited_draft})
    assert saved.status_code == 200, saved.text
    saved_body = saved.json()
    assert saved_body["status"] == "edited" and saved_body["edited_by_user"] is True
    assert saved_body["draft"]["script"] == "人工改写后的口播稿……"
    assert saved_body["ai_original"]["script"] == VALID_DRAFT["script"]  # 保留上次 AI 输出

    # 未确认覆盖 → 409，原草稿不变
    conflict = client.post(f"/api/topics/{topic_id}/script/generate", json={})
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"]["code"] == "SCRIPT_OVERWRITE_CONFIRM"
    still = client.get(f"/api/topics/{topic_id}/script").json()
    assert still["status"] == "edited" and still["draft"]["script"] == "人工改写后的口播稿……"
    assert len(calls) == 1  # 未调用 LLM

    # 输出非法 JSON → 422 LLM_INVALID_OUTPUT 且不改已有草稿
    monkeypatch.setattr(
        script_service.budget,
        "guarded_chat_completion",
        lambda *a, **k: SimpleNamespace(content="这不是 JSON", model="stub-model"),
    )
    invalid = client.post(f"/api/topics/{topic_id}/script/generate", json={"confirm": True})
    assert invalid.status_code == 422, invalid.text
    assert invalid.json()["error"]["code"] == "LLM_INVALID_OUTPUT"
    unchanged = client.get(f"/api/topics/{topic_id}/script").json()
    assert unchanged["status"] == "edited" and unchanged["draft"]["script"] == "人工改写后的口播稿……"

    # 结构不合法（hooks 为空）→ 422
    monkeypatch.setattr(
        script_service.budget,
        "guarded_chat_completion",
        lambda *a, **k: SimpleNamespace(content=json.dumps({**VALID_DRAFT, "hooks": []}), model="stub-model"),
    )
    assert client.post(f"/api/topics/{topic_id}/script/generate", json={"confirm": True}).status_code == 422

    # 带 confirm 成功覆盖，ai_original 更新为新 AI 输出
    new_draft = {**VALID_DRAFT, "script": "新一轮 AI 生成的口播稿。"}
    monkeypatch.setattr(
        script_service.budget,
        "guarded_chat_completion",
        lambda *a, **k: SimpleNamespace(content="```json\n" + json.dumps(new_draft, ensure_ascii=False) + "\n```", model="stub-model-2"),
    )
    regenerated = client.post(
        f"/api/topics/{topic_id}/script/generate",
        json={"confirm": True, "duration_sec": 60},
    )
    assert regenerated.status_code == 200, regenerated.text
    regen = regenerated.json()
    assert regen["status"] == "draft" and regen["edited_by_user"] is False
    assert regen["draft"]["script"] == "新一轮 AI 生成的口播稿。"
    assert regen["ai_original"]["script"] == "新一轮 AI 生成的口播稿。"
    assert regen["model"] == "stub-model-2" and regen["duration_sec"] == 60


def test_script_input_validation_and_put_errors(conn, test_dsn, monkeypatch):
    client = _client(test_dsn)
    topic_id = _create_topic(client)
    monkeypatch.setattr(
        script_service.budget,
        "guarded_chat_completion",
        lambda *a, **k: SimpleNamespace(content=json.dumps(VALID_DRAFT), model="stub-model"),
    )
    # 输入不合法 → 400 SCRIPT_INVALID_INPUT
    too_long = client.post(f"/api/topics/{topic_id}/script/generate", json={"requirements": "长" * 2001})
    assert too_long.status_code == 400 and too_long.json()["error"]["code"] == "SCRIPT_INVALID_INPUT"
    assert client.post(f"/api/topics/{topic_id}/script/generate", json={"duration_sec": 10}).status_code == 400
    assert client.post(f"/api/topics/{topic_id}/script/generate", json={"duration_sec": 601}).status_code == 400
    assert client.post(f"/api/topics/{topic_id}/script/generate", json={"duration_sec": "abc"}).status_code == 400
    assert conn.execute("SELECT count(*) FROM topic_scripts").fetchone()[0] == 0

    # PUT 错误：缺 draft → 400；结构非法 → 422
    assert client.put(f"/api/topics/{topic_id}/script", json={}).status_code == 400
    bad_put = client.put(f"/api/topics/{topic_id}/script", json={"draft": {**VALID_DRAFT, "outline": []}})
    assert bad_put.status_code == 422 and bad_put.json()["error"]["code"] == "LLM_INVALID_OUTPUT"
    assert conn.execute("SELECT count(*) FROM topic_scripts").fetchone()[0] == 0

    # 无草稿时直接 PUT 保存也能创建 edited 草稿，ai_original 采用该内容
    created = client.put(f"/api/topics/{topic_id}/script", json={"draft": VALID_DRAFT})
    assert created.status_code == 200, created.text
    assert created.json()["status"] == "edited" and created.json()["ai_original"] == VALID_DRAFT


def test_script_llm_not_configured_and_budget_exceeded(conn, test_dsn):
    unconfigured = _client(test_dsn, llm_api_key="")
    topic_id = _create_topic(unconfigured)
    resp = unconfigured.post(f"/api/topics/{topic_id}/script/generate", json={})
    assert resp.status_code == 503, resp.text
    assert resp.json()["error"]["code"] == "LLM_NOT_CONFIGURED"
    assert conn.execute("SELECT count(*) FROM topic_scripts").fetchone()[0] == 0

    # 当日已用 token 超出上限 → 429，不调用上游、不产生草稿
    conn.execute(
        """
        INSERT INTO llm_usage (usage_date, provider, model, purpose, prompt_tokens, completion_tokens, status)
        VALUES (%s, 'openai_compatible', 'deepseek-chat', 'test', 1000, 0, 'ok')
        """,
        (budget.today_shanghai(),),
    )
    limited = _client(test_dsn, llm_api_key="test-key", llm_daily_token_limit=100)
    exceeded = limited.post(f"/api/topics/{topic_id}/script/generate", json={})
    assert exceeded.status_code == 429, exceeded.text
    assert exceeded.json()["error"]["code"] == "LLM_BUDGET_EXCEEDED"
    assert conn.execute("SELECT count(*) FROM topic_scripts").fetchone()[0] == 0

    # service 层 llm_call 抛 LLMCallError → 502；非法输出 → 422，均不落草稿
    import pytest

    from app.llm import LLMCallError

    with pytest.raises(script_service.ScriptLLMCallFailed):
        script_service.generate_script(
            conn, topic_id, llm_call=lambda messages: (_ for _ in ()).throw(LLMCallError("upstream down")), settings=Settings(database_url=test_dsn)
        )
    with pytest.raises(script_service.ScriptOutputError):
        script_service.generate_script(
            conn, topic_id, llm_call=lambda messages: SimpleNamespace(content="{}"), settings=Settings(database_url=test_dsn)
        )
    assert conn.execute("SELECT count(*) FROM topic_scripts").fetchone()[0] == 0