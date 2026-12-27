"""T1-F3 单元测试（不依赖数据库）：退避公式、入参校验、HandlerRegistry、异常分类。"""

from __future__ import annotations

import pytest

from app.collectors import (
    CapabilityNotConfiguredError,
    CollectorConfigError,
    CollectorRequestError,
)
from app.jobs.handlers import (
    HandlerRegistry,
    HandlerResult,
    failure_info_from_exception,
)
from app.jobs.queue import (
    JOB_ACCOUNT_SYNC,
    JOB_HOT_SNAPSHOT,
    JOB_WORK_DISCOVER,
    compute_backoff_sec,
    validate_enqueue_args,
)


@pytest.mark.parametrize(
    ("attempts", "retry_after", "expected"),
    [
        (1, None, 10.0),
        (2, None, 20.0),
        (3, None, 40.0),
        (4, None, 80.0),
        (7, None, 600.0),   # 10 * 2^6 = 640 → cap 600
        (20, None, 600.0),  # 远高于上限仍为 600
        (1, 60, 60.0),      # 风控 retry_after 覆盖退避
        (3, 60, 60.0),      # 退避 40 < retry_after 60 → 取 60
        (5, 60, 160.0),     # 退避 160 > 60 → 取 160
        (1, 5, 10.0),       # retry_after 更小 → 仍按退避
        (1, 900, 900.0),    # retry_after 高于 cap 也尊重上游
    ],
)
def test_compute_backoff_sec(attempts, retry_after, expected):
    assert compute_backoff_sec(attempts, retry_after=retry_after) == expected


def test_compute_backoff_treats_non_positive_attempts_as_one():
    assert compute_backoff_sec(0) == 10.0
    assert compute_backoff_sec(-3) == 10.0


def test_validate_enqueue_args_accepts_valid_combinations():
    validate_enqueue_args(
        job_type=JOB_HOT_SNAPSHOT,
        target_type="hot_board",
        target_id="trending",
        priority=3,
        max_attempts=3,
    )
    validate_enqueue_args(
        job_type=JOB_ACCOUNT_SYNC,
        target_type="account",
        target_id="acc-1",
        priority=5,
        max_attempts=3,
    )
    validate_enqueue_args(
        job_type=JOB_WORK_DISCOVER,
        target_type="account",
        target_id="acc-1",
        priority=0,
        max_attempts=20,
    )


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"job_type": "not_a_job"}, "unknown job_type"),
        ({"job_type": JOB_HOT_SNAPSHOT, "target_type": "account"}, "requires target_type 'hot_board'"),
        ({"target_type": "work"}, "requires target_type 'hot_board'"),
        ({"target_id": "  "}, "target_id"),
        ({"priority": -1}, "priority"),
        ({"priority": 101}, "priority"),
        ({"priority": True}, "priority"),
        ({"max_attempts": 0}, "max_attempts"),
        ({"max_attempts": 21}, "max_attempts"),
    ],
)
def test_validate_enqueue_args_rejects_invalid(overrides, fragment):
    args = {
        "job_type": JOB_HOT_SNAPSHOT,
        "target_type": "hot_board",
        "target_id": "trending",
        "priority": 3,
        "max_attempts": 3,
    }
    args.update(overrides)
    with pytest.raises(ValueError, match=fragment):
        validate_enqueue_args(**args)


def test_handler_registry_register_get_and_duplicate_guard():
    registry = HandlerRegistry()
    handler = lambda job: HandlerResult()  # noqa: E731
    assert registry.get("hot_snapshot") is None
    assert "hot_snapshot" not in registry

    registry.register("hot_snapshot", handler)
    assert registry.get("hot_snapshot") is handler
    assert "hot_snapshot" in registry
    assert registry.job_types() == frozenset({"hot_snapshot"})

    with pytest.raises(ValueError, match="already registered"):
        registry.register("hot_snapshot", handler)
    with pytest.raises(ValueError, match="unknown job_type"):
        registry.register("nope", handler)
    with pytest.raises(ValueError, match="callable"):
        registry.register("account_sync", "not-callable")  # type: ignore[arg-type]


def test_failure_info_for_collector_request_error_preserves_retry_fields():
    exc = CollectorRequestError(
        "flagged as automated traffic",
        status=502,
        upstream_code="UPSTREAM_RISK_CONTROL",
        retryable=True,
        retry_after=60,
    )
    info = failure_info_from_exception(exc)
    assert info.error == "UPSTREAM_RISK_CONTROL: flagged as automated traffic"
    assert info.retryable is True
    assert info.retry_after == 60.0
    assert info.http_status == 502


def test_failure_info_for_non_retryable_collector_errors():
    for exc in (CollectorConfigError("api key missing"), CapabilityNotConfiguredError("no capability")):
        info = failure_info_from_exception(exc)
        assert info.retryable is False
        assert info.retry_after is None
        assert info.http_status is None
        assert info.error.startswith(exc.code)


def test_failure_info_for_unknown_exception_is_retryable_and_truncated():
    info = failure_info_from_exception(ValueError("boom " + "x" * 5000))
    assert info.retryable is True
    assert info.error.startswith("ValueError: boom")
    assert len(info.error) <= 2000
