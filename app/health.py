"""依赖健康检查（T0-F3 + P1-9）：PostgreSQL。

P1-9 审计修复：任务队列（collection_jobs）、任务调度（APScheduler 内存触发 + Postgres 落库）、
LLM 预算/记账（llm_usage）、缓存/向量全部在 PostgreSQL 内完成；Redis 已从运行时关键路径摘除，
健康检查只检查数据库，仅返回状态、耗时与异常类型名，不返回连接串、密码或堆栈。
"""

from __future__ import annotations

import time
from typing import Any

from app import db
from app.config import Settings


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


def check_database(settings: Settings) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        with db.connect(settings.database_url, connect_timeout=2) as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception as exc:  # noqa: BLE001 - 健康检查需要捕获全部连接错误
        return {"status": "error", "error": type(exc).__name__, "latency_ms": _elapsed_ms(started)}
    return {"status": "ok", "latency_ms": _elapsed_ms(started)}