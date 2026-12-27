"""账号登录态失效判定与熔断（T1-F4）。

- is_login_invalid_signal：判断采集异常是否属于「平台登录态/验证码/风控」信号；
- is_collector_auth_error：采集器自身 API Key/作用域错误（非账号问题，不误伤账号状态）；
- account_id_for_job：解析任务归属账号（account 任务直接取 target_id；work 任务查 works.account_id）；
- mark_account_login_required：账号置 login_required 并取消该账号全部排队任务（单事务）；
- resume_account：人工确认重新登录后恢复账号为 active（dropped 不可恢复）。
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from app.collectors import CollectorRequestError
from app.jobs.queue import JobRow, ensure_utc

logger = logging.getLogger("tracklens.circuit")

#: 平台/身份侧错误码 → 账号需重新登录（或等待后由用户重新确认）
LOGIN_INVALID_CODES = frozenset(
    {
        "IDENTITY_LOGIN_REQUIRED",
        "IDENTITY_POOL_EXHAUSTED",
    }
)
# 注：UPSTREAM_RISK_CONTROL 若文案不带验证码/captcha，视为可自动恢复的风控冷却
#（由 T1-F3 退避/retry_after 重试），不将账号置为 login_required。
#: 采集器自身凭据/权限问题（不是平台账号登录态问题）
COLLECTOR_AUTH_CODES = frozenset({"UNAUTHENTICATED", "FORBIDDEN_SCOPE"})
_CAPTCHA_HINTS = ("验证码", "captcha")


def is_collector_auth_error(exc: BaseException) -> bool:
    if not isinstance(exc, CollectorRequestError):
        return False
    return (exc.upstream_code or "").upper() in COLLECTOR_AUTH_CODES


def is_login_invalid_signal(exc: BaseException) -> bool:
    """登录失效/验证码/平台 403 信号 → True；采集器凭据错误与普通错误 → False。"""
    if not isinstance(exc, CollectorRequestError):
        return False
    code = (exc.upstream_code or "").upper()
    if code in COLLECTOR_AUTH_CODES:
        return False
    if code in LOGIN_INVALID_CODES:
        return True
    message = (exc.message or "").lower()
    if any(hint in message for hint in _CAPTCHA_HINTS):
        return True
    if exc.status in (401, 403):
        return True
    return False


def account_id_for_job(conn: Any, job: JobRow) -> str | None:
    """解析任务归属账号 id（字符串 uuid）；取不到返回 None（如全局 hot_snapshot）。"""
    if job.target_type == "account":
        return job.target_id

    payload_account = None
    if isinstance(job.payload, dict):
        raw = job.payload.get("account_id")
        if isinstance(raw, str) and raw.strip():
            payload_account = raw.strip()

    if job.target_type == "work":
        try:
            uuid.UUID(str(job.target_id))
        except (ValueError, AttributeError, TypeError):
            return payload_account
        row = conn.execute(
            "SELECT account_id::text FROM works WHERE id = %s",
            (job.target_id,),
        ).fetchone()
        if row:
            return row[0]
        return payload_account
    return payload_account


def mark_account_login_required(
    conn: Any,
    account_id: str,
    *,
    now: datetime | None = None,
    reason: str = "login_required",
) -> int:
    """把账号置为 login_required 并取消该账号的排队任务；返回被取消的任务数。

    - 只影响该账号：account 目标任务 + work 目标任务（payload.account_id 或作品归属该账号）；
    - 全局任务（如 hot_snapshot）不受影响；dropped 账号不修改；
    - 单事务执行。
    """
    current = ensure_utc(now)
    cancel_error = f"account_login_required: {reason}"[:2000]

    with conn.transaction():
        updated = conn.execute(
            "UPDATE accounts SET status = 'login_required' WHERE id = %s AND role <> 'dropped' RETURNING id",
            (account_id,),
        ).fetchone()
        if updated is None:
            return 0
        result = conn.execute(
            """
            UPDATE collection_jobs
            SET status = 'failed', finished_at = %s, last_error = %s, scheduled_for = NULL
            WHERE status = 'queued'
              AND (
                    (target_type = 'account' AND target_id = %s)
                 OR (target_type = 'work' AND (
                        payload->>'account_id' = %s
                     OR target_id IN (SELECT id::text FROM works WHERE account_id = %s)
                    ))
              )
            """,
            (current, cancel_error, account_id, account_id, account_id),
        )
        cancelled = int(result.rowcount or 0)

    logger.warning(
        "account.login_required",
        extra={
            "event": "account_login_required",
            "account_id": account_id,
            "cancelled_jobs": cancelled,
            "reason": reason[:200],
        },
    )
    return cancelled


def resume_account(conn: Any, account_id: str) -> str | None:
    """人工确认重新登录后恢复账号采集：login_required / error / paused → active。

    返回恢复后的状态；账号不存在返回 None；role='dropped' 的账号保持原状态（调用方按 droppped 处理）。
    """
    existing = conn.execute("SELECT status, role FROM accounts WHERE id = %s", (account_id,)).fetchone()
    if existing is None:
        return None
    status, role = str(existing[0]), str(existing[1])
    if role == "dropped":
        return status
    if status in ("login_required", "error", "paused"):
        conn.execute(
            "UPDATE accounts SET status = 'active' WHERE id = %s",
            (account_id,),
        )
        logger.info("account.resumed", extra={"event": "account_resumed", "account_id": account_id})
        return "active"
    return status
