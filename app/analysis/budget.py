"""LLM 预算守卫与用量记账（design.md D5 / T5 前置）。

- 日额度：`llm.daily_token_limit`（优先级 env `LLM_DAILY_TOKEN_LIMIT` > `app_settings` > 默认 1,000,000），
  按 `usage_date`（Asia/Shanghai 自然日）汇总 `llm_usage.prompt_tokens + completion_tokens`；
- 调用前 `check_budget`（或 `precheck_llm`）校验：当日已用 + 预估 > 上限（或已用 ≥ 上限）→ `BudgetExceededError`；
- 调用后记账：成功写实际 usage（上游未返回 usage 时由 llm 层按字符估算），失败也写一条 `status='error'` 并记录
  预估 prompt tokens 与错误原因（可追溯、计入当日消耗）；
- `guarded_chat_completion` 是唯一带预算守卫的 LLM 调用入口；入队/请求前可用 `precheck_llm` 做前置检查（双重检查）。
"""

from __future__ import annotations

import logging
import time
from datetime import date as date_cls
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from app.config import Settings, get_settings, resolve_llm_daily_token_limit
from app.llm import (
    LLMCallError,
    LLMCompletion,
    LLMNotConfiguredError,
    chat_completion_full,
    estimate_messages_tokens,
    llm_is_configured,
)

logger = logging.getLogger("tracklens.budget")
SHANGHAI = ZoneInfo("Asia/Shanghai")


class BudgetExceededError(RuntimeError):
    """当日 LLM token 用量已达上限。"""

    def __init__(self, *, used: int, limit: int, day: str) -> None:
        super().__init__(f"LLM 日 token 预算已用尽（{day}：已用 {used} / 上限 {limit}），请在设置中调整 llm.daily_token_limit 或次日重试")
        self.used = used
        self.limit = limit
        self.day = day


def today_shanghai(now: datetime | None = None) -> date_cls:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(SHANGHAI).date()


def provider_from_settings(settings: Settings) -> str:
    base = (settings.llm_api_base or "").lower()
    if "deepseek" in base:
        return "deepseek"
    return "openai_compatible"


def get_usage_summary(
    conn: Any,
    *,
    settings: Settings | None = None,
    day: date_cls | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """当日 LLM 用量与额度汇总；`remaining` 最大为 0，`exceeded` 表示已用 ≥ 上限。"""
    settings = settings or get_settings()
    usage_date = day or today_shanghai(now)
    limit, limit_source = resolve_llm_daily_token_limit(settings)
    row = conn.execute(
        """
        SELECT COALESCE(sum(prompt_tokens), 0)::bigint,
               COALESCE(sum(completion_tokens), 0)::bigint,
               count(*) FILTER (WHERE status = 'ok')::int,
               count(*) FILTER (WHERE status = 'error')::int
        FROM llm_usage WHERE usage_date = %s
        """,
        (usage_date,),
    ).fetchone()
    prompt_tokens = int(row[0] or 0)
    completion_tokens = int(row[1] or 0)
    used = prompt_tokens + completion_tokens
    return {
        "date": usage_date.isoformat(),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "used_tokens": used,
        "calls_ok": int(row[2] or 0),
        "calls_error": int(row[3] or 0),
        "limit": limit,
        "limit_source": limit_source,
        "remaining": max(0, limit - used),
        "exceeded": used >= limit,
    }


def check_budget(
    conn: Any,
    *,
    settings: Settings | None = None,
    estimated_tokens: int = 0,
    day: date_cls | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """预算校验：已用 + 预估超过上限（或已用达到上限）时抛 BudgetExceededError；否则返回用量汇总。"""
    summary = get_usage_summary(conn, settings=settings, day=day, now=now)
    estimate = max(0, int(estimated_tokens or 0))
    if summary["used_tokens"] + estimate > summary["limit"] or summary["used_tokens"] >= summary["limit"]:
        raise BudgetExceededError(used=summary["used_tokens"], limit=summary["limit"], day=summary["date"])
    return summary


def precheck_llm(conn: Any, *, settings: Settings | None = None, estimated_tokens: int = 0) -> dict[str, Any]:
    """入队/请求前的前置检查：未配置 Key 抛 LLMNotConfiguredError，预算不足抛 BudgetExceededError。"""
    settings = settings or get_settings()
    if not llm_is_configured(settings):
        raise LLMNotConfiguredError("未配置 LLM_API_KEY：请在 .env 中填写后重试。")
    return check_budget(conn, settings=settings, estimated_tokens=estimated_tokens)


def record_llm_usage(
    conn: Any,
    *,
    purpose: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    status: str = "ok",
    error: str | None = None,
    duration_ms: int | None = None,
    settings: Settings | None = None,
    usage_date: date_cls | None = None,
) -> int:
    """写入一条 llm_usage 记录；成功与失败调用都记账。"""
    settings = settings or get_settings()
    day = usage_date or today_shanghai()
    row = conn.execute(
        """
        INSERT INTO llm_usage
            (usage_date, provider, model, purpose, prompt_tokens, completion_tokens, cost_estimate,
             status, error, duration_ms)
        VALUES (%s, %s, %s, %s, %s, %s, NULL, %s, %s, %s)
        RETURNING id
        """,
        (
            day,
            provider_from_settings(settings),
            (model or settings.llm_model)[:100],
            purpose[:60],
            max(0, int(prompt_tokens or 0)),
            max(0, int(completion_tokens or 0)),
            "error" if status != "ok" else "ok",
            (error or "")[:500] if error else None,
            int(duration_ms) if duration_ms is not None else None,
        ),
    ).fetchone()
    return int(row[0])


def guarded_chat_completion(
    conn: Any,
    messages: list[dict[str, str]],
    *,
    purpose: str,
    settings: Settings | None = None,
    timeout: float | None = None,
    opener: Callable[..., Any] | None = None,
    temperature: float = 0.1,
    max_tokens: int | None = None,
    json_mode: bool = False,
    model: str | None = None,
    estimated_tokens: int = 0,
) -> LLMCompletion:
    """带预算守卫与记账的 LLM 调用：调用前检查额度，调用后记账（失败也记）。"""
    settings = settings or get_settings()
    if not llm_is_configured(settings):
        raise LLMNotConfiguredError("未配置 LLM_API_KEY：请在 .env 中填写后重试。")
    check_budget(conn, settings=settings, estimated_tokens=estimated_tokens)

    resolved_timeout = float(timeout) if timeout is not None else float(settings.llm_timeout_sec or 60.0)
    started = time.monotonic()
    try:
        completion = chat_completion_full(
            messages,
            settings=settings,
            timeout=resolved_timeout,
            opener=opener,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=json_mode,
            model=model,
        )
    except LLMCallError as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        try:
            record_llm_usage(
                conn,
                purpose=purpose,
                model=model or settings.llm_model,
                prompt_tokens=estimate_messages_tokens(messages),
                completion_tokens=0,
                status="error",
                error=str(exc),
                duration_ms=duration_ms,
                settings=settings,
            )
        except Exception:  # noqa: BLE001 - 记账失败不覆盖原始错误
            logger.exception("llm.usage_record_failed", extra={"event": "llm_usage_record_failed", "purpose": purpose})
        raise

    duration_ms = int((time.monotonic() - started) * 1000)
    try:
        record_llm_usage(
            conn,
            purpose=purpose,
            model=completion.model or model or settings.llm_model,
            prompt_tokens=completion.prompt_tokens,
            completion_tokens=completion.completion_tokens,
            status="ok",
            duration_ms=duration_ms,
            settings=settings,
        )
    except Exception:  # noqa: BLE001 - 记账失败不影响已完成的 LLM 结果
        logger.exception("llm.usage_record_failed", extra={"event": "llm_usage_record_failed", "purpose": purpose})
    return completion


__all__ = [
    "BudgetExceededError",
    "today_shanghai",
    "provider_from_settings",
    "get_usage_summary",
    "check_budget",
    "precheck_llm",
    "record_llm_usage",
    "guarded_chat_completion",
]
