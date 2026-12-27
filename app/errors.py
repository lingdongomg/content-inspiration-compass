"""统一错误模型（T0-F3）。

非 2xx 业务错误统一返回：
    {"error": {"code": "...", "message": "...", "details": {...}?}, "request_id": "..."}
健康检查（/api/health）503 为状态文档，不走错误信封。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.logging import request_id_var

logger = logging.getLogger("tracklens.errors")

_HTTP_ERROR_MAP: dict[int, tuple[str, str]] = {
    400: ("BAD_REQUEST", "请求无效"),
    401: ("UNAUTHORIZED", "未授权"),
    403: ("FORBIDDEN", "无权访问"),
    404: ("NOT_FOUND", "资源不存在"),
    405: ("METHOD_NOT_ALLOWED", "请求方法不允许"),
    409: ("CONFLICT", "资源冲突"),
    422: ("VALIDATION_ERROR", "请求参数校验失败"),
    429: ("RATE_LIMITED", "请求过于频繁"),
    502: ("UPSTREAM_ERROR", "上游服务错误"),
    503: ("SERVICE_UNAVAILABLE", "服务暂不可用"),
}


class AppError(Exception):
    """业务/领域错误基类；抛出后由统一处理器转换为错误信封。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: Any | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


def not_found(resource: str = "resource", identifier: object | None = None) -> AppError:
    details: dict[str, Any] = {"resource": resource}
    if identifier is not None:
        details["id"] = str(identifier)
    return AppError("NOT_FOUND", "资源不存在", status_code=404, details=details)


def conflict(message: str = "资源冲突", details: Any | None = None) -> AppError:
    return AppError("CONFLICT", message, status_code=409, details=details)


def bad_request(message: str = "请求无效", details: Any | None = None) -> AppError:
    return AppError("BAD_REQUEST", message, status_code=400, details=details)


def get_request_id(request: Request | None = None) -> str | None:
    if request is not None:
        rid = getattr(request.state, "request_id", None)
        if rid:
            return rid
    return request_id_var.get()


def error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    request_id: str | None = None,
    details: Any | None = None,
) -> JSONResponse:
    error: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    headers = {"X-Request-ID": request_id} if request_id else None
    return JSONResponse(
        status_code=status_code,
        content={"error": error, "request_id": request_id},
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """注册统一异常处理器（AppError / 校验错误 / HTTPException / 兜底）。"""

    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        return error_response(
            exc.status_code,
            exc.code,
            exc.message,
            request_id=get_request_id(request),
            details=exc.details,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {
                "loc": ".".join(str(part) for part in err.get("loc", ())),
                "msg": err.get("msg", ""),
                "type": err.get("type", ""),
            }
            for err in exc.errors()
        ]
        return error_response(
            422,
            "VALIDATION_ERROR",
            "请求参数校验失败",
            request_id=get_request_id(request),
            details={"errors": errors},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code, message = _HTTP_ERROR_MAP.get(exc.status_code, ("HTTP_ERROR", "请求失败"))
        return error_response(exc.status_code, code, message, request_id=get_request_id(request))

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:  # pragma: no cover
        # 正常情况下由 RequestContextMiddleware 兜底；此处作为最后防线
        logger.exception("unhandled_exception", extra={"event": "unhandled_exception"})
        return error_response(500, "INTERNAL_ERROR", "服务器内部错误", request_id=get_request_id(request))
