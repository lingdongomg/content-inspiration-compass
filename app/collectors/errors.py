"""采集器错误类型（T1-F2）。

统一约定：
- 所有采集层错误继承 CollectorError，带稳定的 code 字符串；
- retryable 标记是否值得重试（限流/风控/5xx/超时/连接失败为 True，参数与配置错误为 False）；
- retry_after 秒数来自上游（如风控 60s），供 T1-F4 冷却调度使用。
"""

from __future__ import annotations

from typing import Any, Mapping


class CollectorError(Exception):
    code = "COLLECTOR_ERROR"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        retryable: bool = False,
        retry_after: int | float | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        self.retryable = retryable
        self.retry_after = retry_after
        self.details = dict(details) if details else None


class CapabilityNotConfiguredError(CollectorError):
    """请求的能力未配置路由，或该后端未声明/未实现此能力。"""

    code = "CAPABILITY_NOT_CONFIGURED"


class CollectorConfigError(CollectorError):
    """采集器配置问题：文件缺失/JSON 非法、路由指向不存在的后端、环境变量缺失等。"""

    code = "COLLECTOR_CONFIG_ERROR"


class CollectorRequestError(CollectorError):
    """上游采集器返回非 2xx 业务错误；code 优先取上游 error.code。"""

    def __init__(
        self,
        message: str,
        *,
        status: int,
        upstream_code: str | None = None,
        retryable: bool = False,
        retry_after: int | float | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code=upstream_code or "COLLECTOR_REQUEST_ERROR",
            retryable=retryable,
            retry_after=retry_after,
            details=details,
        )
        self.status = status
        self.upstream_code = upstream_code


class CollectorTimeoutError(CollectorError):
    """同步等待窗口内任务未完成（上游返回 202 + task_id）。"""

    code = "COLLECTOR_TIMEOUT"

    def __init__(self, message: str, *, task_id: str | None = None) -> None:
        super().__init__(
            message,
            retryable=True,
            details={"task_id": task_id} if task_id else None,
        )
        self.task_id = task_id


class CollectorUnavailableError(CollectorError):
    """采集器不可达（连接拒绝、DNS、超时）或返回了非 JSON 内容。"""

    code = "COLLECTOR_UNAVAILABLE"


class CollectorResponseError(CollectorError):
    """响应信封或必要字段不符合预期（上游改版/异常数据）。"""

    code = "COLLECTOR_RESPONSE_ERROR"


def error_from_response(status: int, body: Any) -> CollectorError:
    """把采集器的 HTTP 错误响应转换为 CollectorError 家族。

    兼容两种形态：
    - 候选 A 信封：{"success": false, "error": {code, message, retryable?, retry_after?}}
    - 候选 B（FastAPI）：{"detail": "..."} 或字符串
    """
    upstream_code: str | None = None
    message: str | None = None
    retry_after: int | float | None = None
    retryable = False

    if isinstance(body, Mapping):
        err = body.get("error")
        if isinstance(err, Mapping):
            raw_code = err.get("code")
            upstream_code = str(raw_code) if raw_code else None
            raw_message = err.get("message")
            message = str(raw_message) if raw_message else None
            raw_retry_after = err.get("retry_after")
            if isinstance(raw_retry_after, (int, float)):
                retry_after = raw_retry_after
            retryable = bool(err.get("retryable"))
        elif isinstance(body.get("detail"), str):
            message = body["detail"]

    if message is None:
        message = f"collector request failed with HTTP {status}"
    if status in (429, 500, 502, 503, 504) or upstream_code == "UPSTREAM_RISK_CONTROL":
        retryable = True

    return CollectorRequestError(
        message,
        status=status,
        upstream_code=upstream_code,
        retryable=retryable,
        retry_after=retry_after,
    )
