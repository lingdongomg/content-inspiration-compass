"""T1-F4 频控单元测试：随机间隔、令牌桶、审计日志、参数校验、单账号串行与 Settings。"""

from __future__ import annotations

import logging
import threading
import time

import pytest
from pydantic import ValidationError

from app.collectors.http import UrllibJsonClient
from app.collectors.pacing import (
    RateLimitedHttpClient,
    RateLimiter,
    account_scope,
    current_account_key,
)
from app.config import Settings
from tests.collector_fakes import FakeCollectorServer


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = float(start)

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += float(seconds)


def _limiter(
    clock: FakeClock,
    *,
    min_interval: float = 0.5,
    max_interval: float = 2.0,
    capacity: int = 100,
    refill: float = 100.0,
    rng: float = 0.5,
) -> RateLimiter:
    return RateLimiter(
        min_interval_sec=min_interval,
        max_interval_sec=max_interval,
        capacity=capacity,
        refill_per_sec=refill,
        clock=clock.clock,
        sleep=clock.sleep,
        rng=lambda: rng,
    )


def test_random_interval_and_audit_log(caplog):
    caplog.set_level(logging.INFO, logger="collector.pacing")
    clock = FakeClock(1000.0)
    limiter = _limiter(clock, min_interval=0.5, max_interval=2.0, rng=0.5)  # 0.5 + 1.5*0.5 = 1.25

    stamps = []
    for _ in range(3):
        with limiter.guard("acct-1"):
            stamps.append(clock.now)

    assert stamps[0] == pytest.approx(1000.0)
    assert stamps[1] == pytest.approx(1001.25)
    assert stamps[2] == pytest.approx(1002.5)

    records = [r for r in caplog.records if getattr(r, "event", None) == "collector_rate_limit_grant"]
    assert len(records) == 3
    assert [r.interval_ms for r in records] == [1250.0, 1250.0, 1250.0]
    assert records[0].waited_ms == 0.0
    assert records[1].waited_ms == 1250.0
    assert records[0].account_key == "acct-1"


def test_rng_bounds_map_to_min_and_max_interval():
    clock_min = FakeClock(0.0)
    limiter_min = _limiter(clock_min, min_interval=0.5, max_interval=2.0, rng=0.0)
    stamps = []
    for _ in range(2):
        with limiter_min.guard():
            stamps.append(clock_min.now)
    assert stamps[1] - stamps[0] == pytest.approx(0.5)

    clock_max = FakeClock(0.0)
    limiter_max = _limiter(clock_max, min_interval=0.5, max_interval=2.0, rng=1.0)
    stamps = []
    for _ in range(2):
        with limiter_max.guard():
            stamps.append(clock_max.now)
    assert stamps[1] - stamps[0] == pytest.approx(2.0)
    # rng 越界也按 [0,1] 截断
    clock_over = FakeClock(0.0)
    limiter_over = _limiter(clock_over, min_interval=0.5, max_interval=2.0, rng=9.0)
    stamps = []
    for _ in range(2):
        with limiter_over.guard():
            stamps.append(clock_over.now)
    assert stamps[1] - stamps[0] == pytest.approx(2.0)


def test_token_bucket_waits_when_empty():
    clock = FakeClock(0.0)
    limiter = RateLimiter(
        min_interval_sec=0.01,
        max_interval_sec=0.01,
        capacity=1,
        refill_per_sec=10.0,
        clock=clock.clock,
        sleep=clock.sleep,
        rng=lambda: 0.0,
    )
    stamps = []
    for _ in range(3):
        with limiter.guard():
            stamps.append(clock.now)
    assert stamps[0] == pytest.approx(0.0)
    assert stamps[1] == pytest.approx(0.1)  # 令牌耗尽：等 1/10 秒
    assert stamps[2] == pytest.approx(0.2)


def test_interval_dominates_when_longer_than_token_wait():
    clock = FakeClock(0.0)
    limiter = RateLimiter(
        min_interval_sec=0.5,
        max_interval_sec=0.5,
        capacity=1,
        refill_per_sec=10.0,
        clock=clock.clock,
        sleep=clock.sleep,
        rng=lambda: 0.0,
    )
    stamps = []
    for _ in range(2):
        with limiter.guard():
            stamps.append(clock.now)
    assert stamps[1] - stamps[0] == pytest.approx(0.5)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"min_interval_sec": 0},
        {"min_interval_sec": -1},
        {"min_interval_sec": 2.0, "max_interval_sec": 1.0},
        {"capacity": 0},
        {"refill_per_sec": 0},
    ],
)
def test_invalid_limiter_config_rejected(kwargs):
    with pytest.raises(ValueError):
        RateLimiter(**kwargs)


def test_account_scope_context_var():
    assert current_account_key() is None
    with account_scope("acc-1"):
        assert current_account_key() == "acc-1"
        with account_scope(None):
            assert current_account_key() is None
        assert current_account_key() == "acc-1"
    assert current_account_key() is None


def test_http_client_serializes_requests_for_same_account():
    state = {"active": 0, "max_active": 0}
    state_lock = threading.Lock()

    def responder(req):
        with state_lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
        time.sleep(0.05)
        with state_lock:
            state["active"] -= 1
        return 200, {"success": True, "data": {}, "error": None}

    limiter = RateLimiter(
        min_interval_sec=0.001,
        max_interval_sec=0.001,
        capacity=100,
        refill_per_sec=1000.0,
        rng=lambda: 0.0,
    )
    client = RateLimitedHttpClient(UrllibJsonClient(), limiter)

    with FakeCollectorServer({"/api/v1/douyin/user": responder}) as server:
        def call():
            with account_scope("acct-A"):
                client.get(
                    f"{server.base_url}/api/v1/douyin/user",
                    params={"sec_user_id": "x"},
                    headers={"Accept": "application/json"},
                    timeout=5,
                )

        threads = [threading.Thread(target=call) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        assert len(server.requests) == 3

    assert state["max_active"] == 1  # 同账号请求不并发


def test_paced_http_client_real_time_gaps_and_audit(caplog):
    caplog.set_level(logging.INFO, logger="collector.pacing")
    stamps: list[float] = []

    def responder(req):
        stamps.append(time.monotonic())
        return 200, {"success": True, "data": {}, "error": None}

    limiter = RateLimiter(
        min_interval_sec=0.06,
        max_interval_sec=0.07,
        capacity=10,
        refill_per_sec=100.0,
        rng=lambda: 0.0,
    )
    client = RateLimitedHttpClient(UrllibJsonClient(), limiter)
    with FakeCollectorServer({"/api/v1/douyin/trending": responder}) as server:
        for _ in range(3):
            resp = client.get(f"{server.base_url}/api/v1/douyin/trending", timeout=5)
            assert resp.status == 200

    assert len(stamps) == 3
    # 服务端到达时间包含首包连接建立抖动（首个请求比放行时刻晚数十毫秒），故这里只做宽松下界断言；
    # 精确的节拍由审计日志（签发时计算出的 interval_ms ≥ 最小间隔）与确定性假时钟测试保证。
    assert stamps[1] - stamps[0] >= 0.02
    assert stamps[2] - stamps[1] >= 0.02
    records = [r for r in caplog.records if getattr(r, "event", None) == "collector_rate_limit_grant"]
    assert len(records) == 3
    assert all(r.interval_ms >= 60.0 for r in records)  # ≥ 最小间隔 0.06s
    assert records[1].waited_ms > 0 and records[2].waited_ms > 0


def test_settings_rate_limit_defaults_env_override_and_validation(monkeypatch):
    defaults = Settings()
    assert defaults.collector_min_interval_sec == 2.0
    assert defaults.collector_max_interval_sec == 8.0
    assert defaults.collector_burst_capacity == 3
    assert defaults.collector_refill_per_sec == 0.25

    with pytest.raises(ValidationError):
        Settings(collector_min_interval_sec=9.0, collector_max_interval_sec=8.0)
    with pytest.raises(ValidationError):
        Settings(collector_burst_capacity=0)

    monkeypatch.setenv("COLLECTOR_MIN_INTERVAL_SEC", "6")
    monkeypatch.setenv("COLLECTOR_MAX_INTERVAL_SEC", "10")
    overridden = Settings()
    assert overridden.collector_min_interval_sec == 6.0
    assert overridden.collector_max_interval_sec == 10.0
