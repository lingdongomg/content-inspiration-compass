"""请求上下文中间件（T0-F3）：X-Request-ID、访问日志、未捕获异常兜底。"""

from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.errors import error_response
from app.logging import request_id_var

access_logger = logging.getLogger("tracklens.access")
error_logger = logging.getLogger("tracklens.errors")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def sanitize_request_id(value: str | None) -> str:
    """接受合法的上游 X-Request-ID，否则生成新的 32 位 hex。"""
    if value and _REQUEST_ID_RE.match(value):
        return value
    return uuid.uuid4().hex


class RequestContextMiddleware(BaseHTTPMiddleware):
    """为每个请求建立 request_id 上下文、记录访问日志，并兜底未捕获异常。"""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = sanitize_request_id(request.headers.get("x-request-id"))
        token = request_id_var.set(request_id)
        request.state.request_id = request_id
        started = time.perf_counter()
        try:
            try:
                response = await call_next(request)
            except Exception:  # noqa: BLE001 - 最外层兜底：未捕获异常统一转为 500 错误信封
                error_logger.exception("unhandled_exception", extra={"event": "unhandled_exception"})
                response = error_response(500, "INTERNAL_ERROR", "服务器内部错误", request_id=request_id)

            response.headers["X-Request-ID"] = request_id
            duration_ms = round((time.perf_counter() - started) * 1000, 1)
            access_logger.info(
                "http_request",
                extra={
                    "event": "http_request",
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": duration_ms,
                },
            )
            return response
        finally:
            request_id_var.reset(token)
