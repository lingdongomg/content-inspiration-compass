"""采集请求频控（T1-F4）：全局令牌桶 + 随机请求间隔 + 单账号串行 + 审计日志。

- RateLimiter：线程安全的节拍器；guard(account_key) 先拿账号互斥锁，再申请时隙；
- RateLimitedHttpClient：包装任意 JsonHttpClient，在每次请求前经过 RateLimiter；
- account_scope(account_key)：上下文变量传递当前任务所属账号（单账号串行 / 日志用）。
"""

from __future__ import annotations

import logging
import random
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Iterator, Mapping

from app.collectors.http import JsonHttpClient, HttpResponse

logger = logging.getLogger("collector.pacing")

account_key_var: ContextVar[str | None] = ContextVar("collector_account_key", default=None)


@contextmanager
def account_scope(account_key: str | None) -> Iterator[None]:
    """在 with 块内将当前请求归属到指定账号（用于单账号串行与审计日志）。"""
    token = account_key_var.set(account_key)
    try:
        yield
    finally:
        account_key_var.reset(token)


def current_account_key() -> str | None:
    return account_key_var.get()


class RateLimiter:
    """全局令牌桶 + 相邻请求随机间隔；同一 account_key 的请求串行执行。"""

    def __init__(
        self,
        *,
        min_interval_sec: float = 2.0,
        max_interval_sec: float = 8.0,
        capacity: int = 3,
        refill_per_sec: float = 0.25,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        rng: Callable[[], float] = random.random,
    ) -> None:
        if min_interval_sec <= 0:
            raise ValueError("min_interval_sec must be > 0")
        if max_interval_sec < min_interval_sec:
            raise ValueError("max_interval_sec must be >= min_interval_sec")
        if capacity < 1:
            raise ValueError("capacity must be >= 1")
        if refill_per_sec <= 0:
            raise ValueError("refill_per_sec must be > 0")

        self.min_interval_sec = float(min_interval_sec)
        self.max_interval_sec = float(max_interval_sec)
        self.capacity = int(capacity)
        self.refill_per_sec = float(refill_per_sec)

        self._clock = clock
        self._sleep = sleep
        self._rng = rng
        self._tokens = float(capacity)
        self._last_refill = float(clock())
        self._last_grant_at: float | None = None

        self._state_lock = threading.Lock()
        self._locks_guard = threading.Lock()
        self._account_locks: dict[str, threading.Lock] = {}

    def _lock_for(self, account_key: str | None) -> threading.Lock:
        key = account_key or "__global__"
        with self._locks_guard:
            lock = self._account_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._account_locks[key] = lock
            return lock

    def _next_interval(self) -> float:
        ratio = min(max(float(self._rng()), 0.0), 1.0)
        return self.min_interval_sec + (self.max_interval_sec - self.min_interval_sec) * ratio

    def _acquire_slot(self) -> tuple[float, float]:
        """申请一个全局发送时隙；返回 (等待秒数, 本次随机间隔秒数)。"""
        with self._state_lock:
            now = self._clock()
            if now > self._last_refill:
                self._tokens = min(self.capacity, self._tokens + (now - self._last_refill) * self.refill_per_sec)
                self._last_refill = now

            waited_token = 0.0
            if self._tokens < 1.0:
                waited_token = (1.0 - self._tokens) / self.refill_per_sec
                now += waited_token
                self._tokens = 1.0
                self._last_refill = now  # 等待令牌期间不再重复累计补充
            self._tokens -= 1.0

            interval = self._next_interval()
            wait_interval = 0.0
            if self._last_grant_at is not None:
                wait_interval = max(0.0, self._last_grant_at + interval - now)

            grant_at = now + wait_interval
            self._last_grant_at = grant_at
            return waited_token + wait_interval, interval

    @contextmanager
    def guard(self, account_key: str | None = None) -> Iterator[float]:
        """获取账号锁并申请时隙；with 块结束时释放账号锁。yield 本次等待秒数。"""
        lock = self._lock_for(account_key)
        with lock:
            waited, interval = self._acquire_slot()
            if waited > 0:
                self._sleep(waited)
            logger.info(
                "collector.rate_limit.grant",
                extra={
                    "event": "collector_rate_limit_grant",
                    "account_key": account_key or "global",
                    "interval_ms": round(interval * 1000, 1),
                    "waited_ms": round(waited * 1000, 1),
                },
            )
            yield waited


class RateLimitedHttpClient:
    """包装 JsonHttpClient，为每次上游请求施加频率控制（共享同一个 RateLimiter）。"""

    def __init__(self, inner: JsonHttpClient, limiter: RateLimiter) -> None:
        self._inner = inner
        self._limiter = limiter

    def get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = 45.0,
    ) -> HttpResponse:
        with self._limiter.guard(current_account_key()):
            return self._inner.get(url, params=params, headers=headers, timeout=timeout)

    def post(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        json_body: Mapping[str, Any] | None = None,
        timeout: float = 45.0,
    ) -> HttpResponse:
        with self._limiter.guard(current_account_key()):
            return self._inner.post(
                url,
                params=params,
                headers=headers,
                json_body=json_body,
                timeout=timeout,
            )
