"""T1-F4 信号分类单元测试（不依赖数据库）。"""

from __future__ import annotations

import pytest

from app.collectors import CollectorRequestError, CollectorTimeoutError
from app.jobs import circuit


def _err(status: int = 500, code: str | None = None, message: str = "error") -> CollectorRequestError:
    return CollectorRequestError(message, status=status, upstream_code=code, retryable=False)


@pytest.mark.parametrize(
    ("exc", "expected", "reason"),
    [
        (_err(403, None, "forbidden"), True, "平台 403（无上游码）"),
        (_err(401, None, "unauthorized"), True, "平台 401（无上游码）"),
        (_err(403, "FORBIDDEN", "forbidden by platform"), True, "通用 FORBIDDEN 码"),
        (_err(400, "INVALID_PARAM", "触发验证码校验，请稍后重试"), True, "文案含验证码"),
        (_err(400, "INVALID_PARAM", "Captcha required"), True, "文案含 captcha"),
        (_err(502, "UPSTREAM_RISK_CONTROL", "请完成验证码校验"), True, "风控文案含验证码"),
        (_err(502, "UPSTREAM_RISK_CONTROL", "flagged as automated traffic"), False, "风控冷却（自动退避，不改账号）"),
        (_err(503, "IDENTITY_LOGIN_REQUIRED", "login required"), True, "登录墙"),
        (_err(503, "IDENTITY_POOL_EXHAUSTED", "no identity"), True, "无可用身份"),
        (_err(401, "UNAUTHENTICATED", "invalid api key"), False, "采集器 API Key 错误"),
        (_err(403, "FORBIDDEN_SCOPE", "missing scope douyin:read"), False, "采集器 Key 作用域不足"),
        (_err(429, "RATE_LIMITED", "slow down"), False, "限流（普通可重试）"),
        (_err(404, "NOT_FOUND", "not found"), False, "资源不存在"),
        (_err(500, None, "internal error"), False, "普通 5xx"),
    ],
)
def test_is_login_invalid_signal(exc, expected, reason):
    assert circuit.is_login_invalid_signal(exc) is expected, reason


def test_non_request_errors_are_not_login_signals():
    assert circuit.is_login_invalid_signal(CollectorTimeoutError("async")) is False
    assert circuit.is_login_invalid_signal(RuntimeError("boom")) is False


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (_err(401, "UNAUTHENTICATED", "invalid api key"), True),
        (_err(403, "FORBIDDEN_SCOPE", "missing scope"), True),
        (_err(403, None, "forbidden"), False),
        (_err(403, "FORBIDDEN", "forbidden"), False),
    ],
)
def test_is_collector_auth_error(exc, expected):
    assert circuit.is_collector_auth_error(exc) is expected
    assert circuit.is_collector_auth_error(CollectorTimeoutError("async")) is False
