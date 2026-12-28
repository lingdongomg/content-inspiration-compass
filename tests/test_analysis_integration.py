"""T5 文案转写 / 爆款拆解 / 人工修订 / 要点转灵感集成测试（真实 PostgreSQL tracklens_test + TestClient）。"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app import llm as llm_module
from app.analysis import breakdown, budget
from app.analysis.transcription import (
    TranscriptResult,
    TranscriptionError,
    run_work_transcript,
    update_transcript_text,
)
from app.config import Settings
from app.jobs import queue
from app.jobs.handlers import HandlerRegistry, PermanentJobError, register_default_handlers
from app.main import create_app

NOW = datetime(2026, 12, 28, 1, 0, 0, tzinfo=timezone.utc)


def _client(test_dsn: str, **overrides) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING", **overrides)))


def _insert_account(conn, uid: str = "t5_acc") -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, status, build_status)
        VALUES ('douyin', %s, %s, 30000, 'benchmark', 'active', 'ready')
        RETURNING id::text
        """,
        (uid, f"账号-{uid}"),
    ).fetchone()
    return str(row[0])


def _insert_work(conn, account_id: str, pid: str = "t5_work", **fields) -> str:
    title = fields.get("title", "装修避坑指南：预算翻倍的五个细节")
    description = fields.get("description", "三个常见增项，看完少花五万")
    hashtags = fields.get("hashtags", ["家装", "装修避坑"])
    row = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, title, description, hashtags,
                           publish_time, share_url, digg, comment_count, collect_count, share_count)
        VALUES ('douyin', %s, %s, %s, %s, %s, %s, %s, 1200, 80, 300, 40)
        RETURNING id::text
        """,
        (pid, account_id, title, description, hashtags, NOW, "https://www.douyin.com/video/1"),
    ).fetchone()
    return str(row[0])


def _job(job_type: str, target_id: str, payload: dict | None = None) -> queue.JobRow:
    return queue.JobRow(
        id=str(uuid.uuid4()),
        job_type=job_type,
        target_type="work",
        target_id=target_id,
        dedupe_key=None,
        priority=queue.JOB_PRIORITIES[job_type],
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


def _valid_report(**overrides) -> dict:
    report = {
        "topic_type": "家装避坑",
        "audience": "预算敏感的年轻业主",
        "hook": "装修多花 5 万的 3 个坑，第 2 个几乎人人都踩",
        "structure": [
            {"part": "开头钩子", "content": "先报损失金额，制造继续看的动机"},
            {"part": "方案展示", "content": "逐条展示避坑做法与对比画面"},
        ],
        "emotion": "焦虑 → 共鸣 → 信任 → 行动",
        "golden_lines": ["预算不是省出来的，是规划出来的", "别等装完才后悔"],
        "playbook": ["先抛损失再给方案，让用户愿意看完"],
        "risks": ["避免绝对化承诺"],
    }
    report.update(overrides)
    return report


class _FakeDetail:
    def __init__(self, media_url: str | None, duration_ms: int | None = 42000) -> None:
        self.media_url = media_url
        self.duration_ms = duration_ms


class _FakeAdapter:
    name = "fake-t5-collector"

    def __init__(self, detail: _FakeDetail) -> None:
        self.detail = detail
        self.calls = 0

    def fetch_work(self, platform_work_id: str) -> _FakeDetail:
        self.calls += 1
        return self.detail


class _FakeTranscriber:
    def __init__(self, result: TranscriptResult | None = None) -> None:
        self.result = result or TranscriptResult(
            text="今天聊聊装修最容易多花钱的三个地方，第一是水电改造。",
            language="zh",
            duration_sec=41,
            model="faster-whisper-small",
        )
        self.calls: list[str] = []

    def transcribe(self, media_path: str) -> TranscriptResult:
        self.calls.append(media_path)
        return self.result


# --------------------------------------------------------------------------- T5-F1 转写任务与缓存


def test_transcript_job_records_cache_hit_force_and_failure_retry(conn, tmp_path):
    account = _insert_account(conn)
    work_id = _insert_work(conn, account)
    media_file = tmp_path / "video.media"
    media_file.write_bytes(b"fake-media")

    adapter = _FakeAdapter(_FakeDetail("https://cdn.example.com/video.mp4"))
    transcriber = _FakeTranscriber()
    kwargs = {
        "adapter": adapter,
        "transcriber": transcriber,
        "fetch_media": lambda url: str(media_file),
        "now": NOW,
    }

    # 首次转写：落库 + 状态 done
    result = run_work_transcript(conn, _job(queue.JOB_WORK_TRANSCRIPT, work_id), **kwargs)
    assert result.items_count == 1
    assert result.request_info["work_transcript"]["cached"] is False
    assert result.request_info["work_transcript"]["chars"] == len(transcriber.result.text)
    row = conn.execute(
        "SELECT transcript, language, model, duration_sec, media_fingerprint FROM work_transcripts WHERE work_id = %s",
        (work_id,),
    ).fetchone()
    assert row[0] == transcriber.result.text
    assert row[1] == "zh" and row[2] == "faster-whisper-small" and row[3] == 41
    assert row[4] and len(row[4]) == 32
    status, error = conn.execute("SELECT transcript_status, transcript_error FROM works WHERE id = %s", (work_id,)).fetchone()
    assert status == "done" and error is None
    assert len(transcriber.calls) == 1 and transcriber.calls[0] == str(media_file)

    # 二次触发（相同媒体指纹）：命中缓存，不调用转写器，记录数不变
    cached = run_work_transcript(conn, _job(queue.JOB_WORK_TRANSCRIPT, work_id), **kwargs)
    assert cached.request_info["work_transcript"]["cached"] is True
    assert len(transcriber.calls) == 1
    assert conn.execute("SELECT count(*) FROM work_transcripts WHERE work_id = %s", (work_id,)).fetchone()[0] == 1
    assert adapter.calls == 2  # 仍需拉取最新 media_url 以校验指纹

    # force=true：忽略缓存重新转写，仍保持每作品一行
    transcriber.result = TranscriptResult(text="强制重转后的文案", language="zh", duration_sec=40, model="faster-whisper-small")
    forced = run_work_transcript(conn, _job(queue.JOB_WORK_TRANSCRIPT, work_id, {"force": True}), **kwargs)
    assert forced.request_info["work_transcript"]["cached"] is False
    assert len(transcriber.calls) == 2
    assert conn.execute("SELECT count(*) FROM work_transcripts WHERE work_id = %s", (work_id,)).fetchone()[0] == 1
    assert conn.execute("SELECT transcript FROM work_transcripts WHERE work_id = %s", (work_id,)).fetchone()[0] == "强制重转后的文案"

    # 失败（无媒体地址）→ failed + 原因；重试成功 → done 且原因清空
    work_no_media = _insert_work(conn, account, "t5_work_no_media")
    with pytest.raises(PermanentJobError) as excinfo:
        run_work_transcript(
            conn,
            _job(queue.JOB_WORK_TRANSCRIPT, work_no_media),
            adapter=_FakeAdapter(_FakeDetail(None)),
            transcriber=transcriber,
            fetch_media=lambda url: str(media_file),
            now=NOW,
        )
    assert "视频流" in str(excinfo.value)
    status, error = conn.execute("SELECT transcript_status, transcript_error FROM works WHERE id = %s", (work_no_media,)).fetchone()
    assert status == "failed" and "视频流" in error
    assert conn.execute("SELECT count(*) FROM work_transcripts WHERE work_id = %s", (work_no_media,)).fetchone()[0] == 0

    retry = run_work_transcript(
        conn,
        _job(queue.JOB_WORK_TRANSCRIPT, work_no_media),
        adapter=_FakeAdapter(_FakeDetail("https://cdn.example.com/retry.mp4")),
        transcriber=_FakeTranscriber(),
        fetch_media=lambda url: str(media_file),
        now=NOW,
    )
    assert retry.request_info["work_transcript"]["cached"] is False
    status, error = conn.execute("SELECT transcript_status, transcript_error FROM works WHERE id = %s", (work_no_media,)).fetchone()
    assert status == "done" and error is None

    # 空转写结果视为失败
    work_empty = _insert_work(conn, account, "t5_work_empty")
    with pytest.raises(PermanentJobError) as empty_exc:
        run_work_transcript(
            conn,
            _job(queue.JOB_WORK_TRANSCRIPT, work_empty),
            adapter=_FakeAdapter(_FakeDetail("https://cdn.example.com/e.mp4")),
            transcriber=_FakeTranscriber(TranscriptResult(text="   ", model="m")),
            fetch_media=lambda url: str(media_file),
            now=NOW,
        )
    assert "为空" in str(empty_exc.value)
    assert conn.execute("SELECT transcript_status FROM works WHERE id = %s", (work_empty,)).fetchone()[0] == "failed"

    # 非法 target / 不存在的作品 → PermanentJobError
    with pytest.raises(PermanentJobError):
        run_work_transcript(conn, _job(queue.JOB_WORK_TRANSCRIPT, "not-a-uuid"), **kwargs)
    with pytest.raises(PermanentJobError) as missing:
        run_work_transcript(conn, _job(queue.JOB_WORK_TRANSCRIPT, str(uuid.uuid4())), **kwargs)
    assert "work not found" in str(missing.value)


def test_transcript_api_trigger_poll_cache_edit_and_errors(conn, test_dsn, tmp_path):
    client = _client(test_dsn)
    account = _insert_account(conn)
    work_id = _insert_work(conn, account)
    other_work = _insert_work(conn, account, "t5_work_other")

    # GET 初始：none，无转写内容
    initial = client.get(f"/api/works/{work_id}/transcript")
    assert initial.status_code == 200
    assert initial.json() == {"work_id": work_id, "status": "none", "error": None, "transcript": None}

    # POST 触发：202 + 入队 + works.transcript_status=pending
    triggered = client.post(f"/api/works/{work_id}/transcript")
    assert triggered.status_code == 202, triggered.text
    body = triggered.json()
    assert body["status"] == "pending" and body["cached"] is False and body["already_running"] is False and body["job_id"]
    job = conn.execute(
        "SELECT job_type, target_type, target_id, status, payload, dedupe_key FROM collection_jobs WHERE id = %s",
        (body["job_id"],),
    ).fetchone()
    assert job[0] == "work_transcript" and job[1] == "work" and job[2] == work_id and job[3] == "queued"
    assert job[4] == {"force": False} and job[5] == f"work_transcript:{work_id}"
    assert conn.execute("SELECT transcript_status FROM works WHERE id = %s", (work_id,)).fetchone()[0] == "pending"
    assert client.get(f"/api/works/{work_id}/transcript").json()["status"] == "pending"

    # 入队中重复触发：去重，不新建任务
    again = client.post(f"/api/works/{work_id}/transcript")
    assert again.status_code == 202
    assert again.json()["already_running"] is True and again.json()["job_id"] is None
    assert conn.execute("SELECT count(*) FROM collection_jobs WHERE target_id = %s", (work_id,)).fetchone()[0] == 1

    # 模拟 worker 完成转写（任务本身标记为 succeeded，释放去重键）
    conn.execute("UPDATE collection_jobs SET status = 'succeeded', finished_at = now() WHERE target_id = %s", (work_id,))
    media_file = tmp_path / "v.media"
    media_file.write_bytes(b"media")
    run_work_transcript(
        conn,
        _job(queue.JOB_WORK_TRANSCRIPT, work_id),
        adapter=_FakeAdapter(_FakeDetail("https://cdn.example.com/v.mp4")),
        transcriber=_FakeTranscriber(),
        fetch_media=lambda url: str(media_file),
        now=NOW,
    )
    done = client.get(f"/api/works/{work_id}/transcript").json()
    assert done["status"] == "done" and done["error"] is None
    assert done["transcript"]["transcript"].startswith("今天聊聊装修")
    assert done["transcript"]["language"] == "zh" and done["transcript"]["model"] == "faster-whisper-small"
    assert done["transcript"]["duration_sec"] == 41 and done["transcript"]["media_fingerprint"]
    assert done["transcript"]["created_at"] and done["transcript"]["updated_at"]

    # 已转写再次触发：200 命中缓存，不新建任务
    cached = client.post(f"/api/works/{work_id}/transcript")
    assert cached.status_code == 200
    assert cached.json()["cached"] is True and cached.json()["job_id"] is None
    assert conn.execute("SELECT count(*) FROM collection_jobs WHERE target_id = %s", (work_id,)).fetchone()[0] == 1

    # 人工编辑转写文本（可编辑文案）
    edited = client.put(f"/api/works/{work_id}/transcript", json={"transcript": "  人工修订后的口播文案  "})
    assert edited.status_code == 200, edited.text
    assert edited.json()["transcript"]["transcript"] == "人工修订后的口播文案"
    assert client.get(f"/api/works/{work_id}/transcript").json()["transcript"]["transcript"] == "人工修订后的口播文案"
    # 编辑保留原指纹与模型信息
    kept = conn.execute("SELECT model, media_fingerprint FROM work_transcripts WHERE work_id = %s", (work_id,)).fetchone()
    assert kept[0] == "faster-whisper-small" and kept[1]

    # 空白编辑 → 400 BAD_REQUEST
    blank_edit = client.put(f"/api/works/{work_id}/transcript", json={"transcript": "   "})
    assert blank_edit.status_code == 400 and blank_edit.json()["error"]["code"] == "BAD_REQUEST"
    # 无转写记录的作品 → 404 TRANSCRIPT_NOT_FOUND
    empty_edit = client.put(f"/api/works/{other_work}/transcript", json={"transcript": "x"})
    assert empty_edit.status_code == 404 and empty_edit.json()["error"]["code"] == "TRANSCRIPT_NOT_FOUND"

    # force=true 已完成后重新入队
    forced = client.post(f"/api/works/{work_id}/transcript?force=true")
    assert forced.status_code == 202 and forced.json()["job_id"]
    assert conn.execute("SELECT count(*) FROM collection_jobs WHERE target_id = %s", (work_id,)).fetchone()[0] == 2

    # 错误：非法 UUID / 不存在作品
    assert client.get("/api/works/not-a-uuid/transcript").status_code == 404
    assert client.post(f"/api/works/{uuid.uuid4()}/transcript").status_code == 404
    assert client.get(f"/api/works/{uuid.uuid4()}/transcript").status_code == 404
    # 直接调用编辑函数的边界
    with pytest.raises(ValueError):
        update_transcript_text(conn, work_id, "   ")
    with pytest.raises(ValueError):
        update_transcript_text(conn, work_id, "x" * 20001)
    assert update_transcript_text(conn, str(uuid.uuid4()), "x") is False


def test_transcript_handler_registered_and_download_failure_marks_failed(conn, test_dsn, monkeypatch):
    registry = HandlerRegistry()
    register_default_handlers(registry)
    assert "work_transcript" in registry.job_types() and "work_analysis" in registry.job_types()
    assert queue.JOB_TARGET_TYPES[queue.JOB_WORK_TRANSCRIPT] == "work"
    assert queue.JOB_TARGET_TYPES[queue.JOB_WORK_ANALYSIS] == "work"

    account = _insert_account(conn)
    work_id = _insert_work(conn, account)
    with pytest.raises(PermanentJobError) as excinfo:
        run_work_transcript(
            conn,
            _job(queue.JOB_WORK_TRANSCRIPT, work_id),
            adapter=_FakeAdapter(_FakeDetail("https://cdn.example.com/v.mp4")),
            transcriber=_FakeTranscriber(),
            fetch_media=lambda url: (_ for _ in ()).throw(TranscriptionError("媒体下载失败：URLError")),
            now=NOW,
        )
    assert "媒体下载失败" in str(excinfo.value)
    status, error = conn.execute("SELECT transcript_status, transcript_error FROM works WHERE id = %s", (work_id,)).fetchone()
    assert status == "failed" and "媒体下载失败" in error


# --------------------------------------------------------------------------- T5-F2 拆解任务、重试与预算


def test_analysis_job_success_invalid_retry_and_failure_states(conn, tmp_path):
    account = _insert_account(conn)
    work_id = _insert_work(conn, account)
    conn.execute(
        "INSERT INTO work_transcripts (work_id, transcript, language, model, media_fingerprint) VALUES (%s, %s, 'zh', 'm', 'fp')",
        (work_id, "口播原句：装修多花的钱都在增项里。"),
    )

    # 成功：draft 落库、status done、记录 model/prompt_version
    calls: list[list[dict]] = []

    def good_llm(messages):
        calls.append(messages)
        return "```json\n" + json.dumps(_valid_report(), ensure_ascii=False) + "\n```"

    from app.analysis.breakdown import run_work_analysis

    result = run_work_analysis(conn, _job(queue.JOB_WORK_ANALYSIS, work_id), llm_call=good_llm, now=NOW)
    assert result.items_count == 1
    assert result.request_info["work_analysis"]["attempts"] == 1
    assert result.request_info["work_analysis"]["prompt_version"] == "breakdown_v1"
    assert len(calls) == 1
    # Prompt 中带入了转写内容
    assert "口播原句：装修多花的钱都在增项里。" in calls[0][1]["content"]

    row = conn.execute(
        "SELECT status, report, ai_report_original, model, prompt_version, edited_by_user FROM work_analyses WHERE work_id = %s",
        (work_id,),
    ).fetchone()
    assert row[0] == "draft" and row[2] == row[1]
    assert row[1]["hook"] == _valid_report()["hook"] and len(row[1]["structure"]) == 2
    assert row[3] == "injected-llm" and row[4] == "breakdown_v1" and row[5] is False
    status, error = conn.execute("SELECT analysis_status, analysis_error FROM works WHERE id = %s", (work_id,)).fetchone()
    assert status == "done" and error is None

    # 首次非法、第二次合法 → 自动重试一次并成功
    work_retry = _insert_work(conn, account, "t5_work_retry")
    outputs = iter(["这不是 JSON", json.dumps(_valid_report(hook="重试后的钩子"), ensure_ascii=False)])
    attempts: list[str] = []

    def flaky_llm(messages):
        value = next(outputs)
        attempts.append(value)
        return value

    retried = run_work_analysis(conn, _job(queue.JOB_WORK_ANALYSIS, work_retry), llm_call=flaky_llm, now=NOW)
    assert retried.request_info["work_analysis"]["attempts"] == 2
    assert len(attempts) == 2
    report = conn.execute("SELECT report FROM work_analyses WHERE work_id = %s", (work_retry,)).fetchone()[0]
    assert report["hook"] == "重试后的钩子"

    # 连续两次非法 → failed + 原因，不保存半成品
    work_bad = _insert_work(conn, account, "t5_work_bad")
    bad_calls: list[str] = []

    def bad_llm(messages):
        bad_calls.append("call")
        partial = _valid_report()
        partial.pop("hook")
        return json.dumps(partial, ensure_ascii=False)

    with pytest.raises(PermanentJobError) as bad_exc:
        run_work_analysis(conn, _job(queue.JOB_WORK_ANALYSIS, work_bad), llm_call=bad_llm, now=NOW)
    assert "invalid_output" in str(bad_exc.value) and len(bad_calls) == 2
    status, error = conn.execute("SELECT analysis_status, analysis_error FROM works WHERE id = %s", (work_bad,)).fetchone()
    assert status == "failed" and error.startswith("invalid_output:")
    assert conn.execute("SELECT count(*) FROM work_analyses WHERE work_id = %s", (work_bad,)).fetchone()[0] == 0

    # LLM 未配置 / 预算超限 / 调用失败 → failed 且原因可区分
    def raise_not_configured(messages):
        raise llm_module.LLMNotConfiguredError("未配置 LLM_API_KEY")

    def raise_budget(messages):
        raise budget.BudgetExceededError(used=100, limit=100, day="2026-12-28")

    def raise_call_error(messages):
        raise llm_module.LLMCallError("LLM 请求失败（HTTP 500）")

    for idx, (fn, prefix) in enumerate(
        [
            (raise_not_configured, "llm_not_configured:"),
            (raise_budget, "llm_budget_exceeded:"),
            (raise_call_error, "llm_call_failed:"),
        ]
    ):
        target = _insert_work(conn, account, f"t5_work_err_{idx}")
        with pytest.raises(PermanentJobError):
            run_work_analysis(conn, _job(queue.JOB_WORK_ANALYSIS, target), llm_call=fn, now=NOW)
        status, error = conn.execute("SELECT analysis_status, analysis_error FROM works WHERE id = %s", (target,)).fetchone()
        assert status == "failed" and error.startswith(prefix)

    # 非法 target / 不存在的作品
    with pytest.raises(PermanentJobError):
        run_work_analysis(conn, _job(queue.JOB_WORK_ANALYSIS, "bad-id"), llm_call=good_llm, now=NOW)
    with pytest.raises(PermanentJobError) as missing:
        run_work_analysis(conn, _job(queue.JOB_WORK_ANALYSIS, str(uuid.uuid4())), llm_call=good_llm, now=NOW)
    assert "work not found" in str(missing.value)


class _FakeHttpResponse:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return json.dumps(self._payload, ensure_ascii=False).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_llm_budget_guard_and_usage_accounting(conn, test_dsn):
    settings = Settings(llm_api_key="sk-test-key", llm_daily_token_limit=100, llm_model="deepseek-chat")
    # 清理当日可能残留（其他用例也可能写 llm_usage；本用例先删）
    conn.execute("DELETE FROM llm_usage")

    summary = budget.get_usage_summary(conn, settings=settings)
    assert summary["limit"] == 100 and summary["limit_source"] == "env" and summary["used_tokens"] == 0
    assert summary["remaining"] == 100 and summary["exceeded"] is False and summary["calls_ok"] == 0

    # 预估超过上限 → BudgetExceededError
    with pytest.raises(budget.BudgetExceededError) as over:
        budget.check_budget(conn, settings=settings, estimated_tokens=101)
    assert over.value.limit == 100

    # 正常调用：解析 usage、写 llm_usage(ok)
    response = {
        "model": "deepseek-chat",
        "choices": [{"message": {"content": "{\"ok\": true}"}}],
        "usage": {"prompt_tokens": 30, "completion_tokens": 20, "total_tokens": 50},
    }
    completion = budget.guarded_chat_completion(
        conn,
        [{"role": "user", "content": "你好"}],
        purpose="work_analysis",
        settings=settings,
        opener=lambda request, timeout=0: _FakeHttpResponse(response),
    )
    assert completion.content == "{\"ok\": true}"
    assert (completion.prompt_tokens, completion.completion_tokens, completion.total_tokens) == (30, 20, 50)
    assert completion.model == "deepseek-chat"
    # 请求带 json_mode / Authorization，不落日志
    summary = budget.get_usage_summary(conn, settings=settings)
    assert summary["used_tokens"] == 50 and summary["calls_ok"] == 1 and summary["remaining"] == 50
    row = conn.execute(
        "SELECT provider, model, purpose, prompt_tokens, completion_tokens, status, error, duration_ms FROM llm_usage ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row[0] == "deepseek" and row[1] == "deepseek-chat" and row[2] == "work_analysis"
    assert row[3] == 30 and row[4] == 20 and row[5] == "ok" and row[6] is None and row[7] is not None

    # 失败调用也记账（status=error，记录预估 prompt tokens 与原因）
    def failing_opener(request, timeout=0):
        raise OSError("network down")

    with pytest.raises(llm_module.LLMCallError):
        budget.guarded_chat_completion(
            conn,
            [{"role": "user", "content": "这次会失败"}],
            purpose="work_analysis",
            settings=settings,
            opener=failing_opener,
        )
    summary = budget.get_usage_summary(conn, settings=settings)
    assert summary["calls_ok"] == 1 and summary["calls_error"] == 1
    assert summary["used_tokens"] > 50
    err_row = conn.execute(
        "SELECT status, error, prompt_tokens, completion_tokens FROM llm_usage WHERE status = 'error' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert err_row[0] == "error" and "LLM 请求失败" in err_row[1] and err_row[2] > 0 and err_row[3] == 0

    # 预算不足：调用前拦截，opener 不被调用
    called = {"count": 0}

    def should_not_call(request, timeout=0):
        called["count"] += 1
        return _FakeHttpResponse(response)

    conn.execute("UPDATE llm_usage SET prompt_tokens = 90, completion_tokens = 10 WHERE status = 'ok'")
    with pytest.raises(budget.BudgetExceededError):
        budget.guarded_chat_completion(
            conn, [{"role": "user", "content": "超额"}], purpose="work_analysis", settings=settings, opener=should_not_call
        )
    assert called["count"] == 0
    assert budget.get_usage_summary(conn, settings=settings)["exceeded"] is True

    # 未配置 Key → precheck 抛 LLMNotConfiguredError
    with pytest.raises(llm_module.LLMNotConfiguredError):
        budget.precheck_llm(conn, settings=Settings(llm_api_key=""))
    assert Settings(llm_api_key="sk-x").llm_api_key.get_secret_value() == "sk-x"

    # app_settings 回落：env 未显式设置时读取 llm.daily_token_limit
    original = conn.execute("SELECT value FROM app_settings WHERE key = 'llm.daily_token_limit'").fetchone()
    try:
        conn.execute("UPDATE app_settings SET value = '60'::jsonb WHERE key = 'llm.daily_token_limit'")
        db_settings = Settings(llm_daily_token_limit=None, database_url=test_dsn)
        summary_db = budget.get_usage_summary(conn, settings=db_settings)
        assert summary_db["limit"] == 60 and summary_db["limit_source"] == "db"
        assert summary_db["exceeded"] is True
    finally:
        if original is not None:
            conn.execute(
                "UPDATE app_settings SET value = %s::jsonb WHERE key = 'llm.daily_token_limit'", (json.dumps(original[0]),)
            )


# --------------------------------------------------------------------------- T5-F3/F4 接口、人工修订与要点转灵感


def test_analysis_api_generate_edit_regenerate_and_point_inspirations(conn, test_dsn, monkeypatch):
    client = _client(test_dsn, llm_api_key="sk-test-key")
    account = _insert_account(conn)
    work_id = _insert_work(conn, account)

    # 初始状态：status none，无 analysis
    initial = client.get(f"/api/works/{work_id}/analysis")
    assert initial.status_code == 200
    assert initial.json()["status"] == "none" and initial.json()["analysis"] is None and initial.json()["error"] is None

    # 未配置 Key 的客户端 → 503 LLM_NOT_CONFIGURED（precheck）
    no_key_client = _client(test_dsn, llm_api_key="")
    blocked = no_key_client.post(f"/api/works/{work_id}/analysis")
    assert blocked.status_code == 503 and blocked.json()["error"]["code"] == "LLM_NOT_CONFIGURED"
    assert conn.execute("SELECT count(*) FROM collection_jobs WHERE target_id = %s", (work_id,)).fetchone()[0] == 0

    # 发起拆解 → 202 入队 pending
    created = client.post(f"/api/works/{work_id}/analysis")
    assert created.status_code == 202, created.text
    body = created.json()
    assert body["status"] == "pending" and body["job_id"] and body["already_running"] is False
    job = conn.execute(
        "SELECT job_type, status, payload, priority FROM collection_jobs WHERE id = %s", (body["job_id"],)
    ).fetchone()
    assert job[0] == "work_analysis" and job[1] == "queued" and job[3] == queue.JOB_PRIORITIES[queue.JOB_WORK_ANALYSIS]
    assert conn.execute("SELECT analysis_status FROM works WHERE id = %s", (work_id,)).fetchone()[0] == "pending"

    # 运行中重复发起 → 去重
    dup = client.post(f"/api/works/{work_id}/analysis")
    assert dup.status_code == 202 and dup.json()["already_running"] is True and dup.json()["job_id"] is None
    assert conn.execute("SELECT count(*) FROM collection_jobs WHERE target_id = %s", (work_id,)).fetchone()[0] == 1

    # 模拟 worker 生成报告（同时把任务标记为 succeeded，释放去重键）
    conn.execute("UPDATE collection_jobs SET status = 'succeeded', finished_at = now() WHERE target_id = %s", (work_id,))
    original_report = _valid_report()
    from app.analysis.breakdown import run_work_analysis

    run_work_analysis(
        conn,
        _job(queue.JOB_WORK_ANALYSIS, work_id),
        llm_call=lambda messages: json.dumps(original_report, ensure_ascii=False),
        now=NOW,
    )

    fetched = client.get(f"/api/works/{work_id}/analysis").json()
    assert fetched["status"] == "done" and fetched["error"] is None
    analysis = fetched["analysis"]
    assert analysis["status"] == "draft" and analysis["edited_by_user"] is False
    assert analysis["prompt_version"] == "breakdown_v1" and analysis["model"] == "injected-llm"
    assert analysis["report"]["hook"] == original_report["hook"]
    assert analysis["ai_report_original"]["hook"] == original_report["hook"]

    # 已有报告再直接生成 → 409 需走重新生成
    conflict = client.post(f"/api/works/{work_id}/analysis")
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "CONFLICT"

    # 人工修订（修改钩子）→ status final、edited_by_user=true、保留 AI 原文
    edited_report = _valid_report(hook="你绝对想不到，装修公司最怕你知道这一点")
    put = client.put(f"/api/works/{work_id}/analysis", json={"report": edited_report})
    assert put.status_code == 200, put.text
    saved = put.json()["analysis"]
    assert saved["status"] == "final" and saved["edited_by_user"] is True
    assert saved["report"]["hook"] == "你绝对想不到，装修公司最怕你知道这一点"
    assert saved["ai_report_original"]["hook"] == original_report["hook"]
    refreshed = client.get(f"/api/works/{work_id}/analysis").json()
    assert refreshed["analysis"]["report"]["hook"] == "你绝对想不到，装修公司最怕你知道这一点"
    assert refreshed["analysis"]["ai_report_original"]["hook"] == original_report["hook"]

    # 非法修订 → 400 + errors 明细，不覆盖已保存内容
    bad_put = client.put(f"/api/works/{work_id}/analysis", json={"report": {"topic_type": "缺少其余字段"}})
    assert bad_put.status_code == 400
    assert bad_put.json()["error"]["code"] == "BAD_REQUEST" and bad_put.json()["error"]["details"]["errors"]
    assert client.get(f"/api/works/{work_id}/analysis").json()["analysis"]["report"]["hook"] == edited_report["hook"]

    # 重新生成未确认 → 409，报告不变
    unconfirmed = client.post(f"/api/works/{work_id}/analysis/regenerate", json={})
    assert unconfirmed.status_code == 409
    assert unconfirmed.json()["error"]["details"]["requires_confirm"] is True
    assert client.get(f"/api/works/{work_id}/analysis").json()["analysis"]["report"]["hook"] == edited_report["hook"]

    # 重新生成确认 → 202 入队，旧报告在新报告成功前保留
    confirmed = client.post(f"/api/works/{work_id}/analysis/regenerate", json={"confirm": True})
    assert confirmed.status_code == 202 and confirmed.json()["job_id"]
    regen_job = conn.execute(
        "SELECT payload FROM collection_jobs WHERE id = %s", (confirmed.json()["job_id"],)
    ).fetchone()
    assert regen_job[0] == {"regenerate": True}
    assert conn.execute("SELECT analysis_status FROM works WHERE id = %s", (work_id,)).fetchone()[0] == "pending"
    still_there = client.get(f"/api/works/{work_id}/analysis").json()
    assert still_there["analysis"]["report"]["hook"] == edited_report["hook"]

    # 新报告成功覆盖：draft、edited_by_user 重置为 false、AI 原文更新
    run_work_analysis(
        conn,
        _job(queue.JOB_WORK_ANALYSIS, work_id, {"regenerate": True}),
        llm_call=lambda messages: json.dumps(_valid_report(hook="重新生成后的钩子"), ensure_ascii=False),
        now=NOW,
    )
    regenerated = client.get(f"/api/works/{work_id}/analysis").json()["analysis"]
    assert regenerated["status"] == "draft" and regenerated["edited_by_user"] is False
    assert regenerated["report"]["hook"] == "重新生成后的钩子"
    assert regenerated["ai_report_original"]["hook"] == "重新生成后的钩子"

    # 预算超限时 precheck → 429 LLM_BUDGET_EXCEEDED
    conn.execute("DELETE FROM llm_usage")
    conn.execute(
        "INSERT INTO llm_usage (usage_date, provider, model, purpose, prompt_tokens, completion_tokens) "
        "VALUES ((now() AT TIME ZONE 'Asia/Shanghai')::date, 'deepseek', 'deepseek-chat', 'work_analysis', 1000001, 0)"
    )
    budget_blocked = client.post(f"/api/works/{work_id}/analysis/regenerate", json={"confirm": True})
    assert budget_blocked.status_code == 429 and budget_blocked.json()["error"]["code"] == "LLM_BUDGET_EXCEEDED"
    conn.execute("DELETE FROM llm_usage")

    # 不存在的作品 / 非法 ID
    assert client.get(f"/api/works/{uuid.uuid4()}/analysis").status_code == 404
    assert client.post(f"/api/works/{uuid.uuid4()}/analysis").status_code == 404
    assert client.put(f"/api/works/{uuid.uuid4()}/analysis", json={"report": _valid_report()}).status_code == 404
    assert client.post(f"/api/works/{uuid.uuid4()}/analysis/regenerate", json={"confirm": True}).status_code == 404
    assert client.get("/api/works/bad-id/analysis").status_code == 404
    assert client.put(f"/api/works/{work_id}/analysis", json={"report": "not-an-object"}).status_code == 422

    # 尚无报告的作品：保存修订 → 404 ANALYSIS_NOT_FOUND
    bare_work = _insert_work(conn, account, "t5_work_bare")
    assert client.put(f"/api/works/{bare_work}/analysis", json={"report": _valid_report()}).status_code == 404
    assert client.put(f"/api/works/{bare_work}/analysis", json={"report": _valid_report()}).json()["error"]["code"] == "ANALYSIS_NOT_FOUND"

    # ---------- T5-F4 四类要点转灵感 ----------
    report = regenerated["report"]
    hook_card = client.post(f"/api/works/{work_id}/analysis/inspiration", json={"point": "hook"})
    assert hook_card.status_code == 201, hook_card.text
    hc = hook_card.json()
    assert hc["insight_type"] == "hook" and hc["excerpt"] == report["hook"]
    assert hc["source_type"] == "work" and hc["source_id"] == work_id
    assert hc["source_url"] == "https://www.douyin.com/video/1"
    assert hc["created"] is True and hc["duplicate"] is False
    assert hc["work_marks"]["analysis_mark"] == "referenced"

    # 重复转卡 → 200 返回已有卡，不新增行
    hook_again = client.post(f"/api/works/{work_id}/analysis/inspiration", json={"point": "hook"})
    assert hook_again.status_code == 200 and hook_again.json()["id"] == hc["id"] and hook_again.json()["duplicate"] is True

    structure_card = client.post(
        f"/api/works/{work_id}/analysis/inspiration", json={"point": "structure", "index": 1, "my_judgment": "对比画面可复用"}
    )
    assert structure_card.status_code == 201
    sc = structure_card.json()
    assert sc["insight_type"] == "structure"
    assert sc["excerpt"] == "方案展示：逐条展示避坑做法与对比画面"
    assert sc["my_judgment"] == "对比画面可复用"

    golden_card = client.post(f"/api/works/{work_id}/analysis/inspiration", json={"point": "golden_line", "index": 0})
    assert golden_card.status_code == 201
    gc = golden_card.json()
    assert gc["insight_type"] == "golden_line" and gc["excerpt"] == "预算不是省出来的，是规划出来的"
    # 同类型另一条金句也会命中同类型去重（提示已存在，不产生同作品同类型第二张卡）
    golden_again = client.post(f"/api/works/{work_id}/analysis/inspiration", json={"point": "golden_line", "index": 1})
    assert golden_again.status_code == 200 and golden_again.json()["id"] == gc["id"] and golden_again.json()["duplicate"] is True

    risk_card = client.post(f"/api/works/{work_id}/analysis/inspiration", json={"point": "risk", "index": 0})
    assert risk_card.status_code == 201
    rc = risk_card.json()
    assert rc["insight_type"] == "counter_example" and rc["excerpt"] == "避免绝对化承诺"

    cards = conn.execute(
        "SELECT insight_type, excerpt FROM inspirations WHERE source_type = 'work' AND source_id = %s ORDER BY created_at, insight_type",
        (work_id,),
    ).fetchall()
    assert sorted(row[0] for row in cards) == ["counter_example", "golden_line", "hook", "structure"]
    assert conn.execute("SELECT analysis_mark FROM works WHERE id = %s", (work_id,)).fetchone()[0] == "referenced"

    # 边界：越界 index / 未知 point / 不存在作品 / 无报告作品
    assert client.post(f"/api/works/{work_id}/analysis/inspiration", json={"point": "structure", "index": 9}).status_code == 400
    assert client.post(f"/api/works/{work_id}/analysis/inspiration", json={"point": "golden_line", "index": 9}).status_code == 400
    assert client.post(f"/api/works/{work_id}/analysis/inspiration", json={"point": "risk", "index": 9}).status_code == 400
    assert client.post(f"/api/works/{work_id}/analysis/inspiration", json={"point": "other"}).status_code == 422
    assert client.post(f"/api/works/{work_id}/analysis/inspiration", json={"point": "hook", "index": -1}).status_code == 422
    assert client.post(f"/api/works/{uuid.uuid4()}/analysis/inspiration", json={"point": "hook"}).status_code == 404
    no_report = client.post(f"/api/works/{bare_work}/analysis/inspiration", json={"point": "hook"})
    assert no_report.status_code == 409

    # 不影响其他作品的已有灵感卡
    assert conn.execute("SELECT count(*) FROM inspirations").fetchone()[0] == 4
