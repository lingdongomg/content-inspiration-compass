"""依赖健康检查（T0-F3）：PostgreSQL 与 Redis。

只返回状态、耗时与异常类型名，不返回连接串、密码或堆栈。
"""

from __future__ import annotations

import time
from typing import Any

import redis as redis_lib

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


def check_redis(settings: Settings) -> dict[str, Any]:
    started = time.perf_counter()
    client: redis_lib.Redis | None = None
    try:
        client = redis_lib.Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        if not client.ping():
            return {"status": "error", "error": "PingFailed", "latency_ms": _elapsed_ms(started)}
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": type(exc).__name__, "latency_ms": _elapsed_ms(started)}
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001 - 关闭失败不影响健康结果
                pass
    return {"status": "ok", "latency_ms": _elapsed_ms(started)}
