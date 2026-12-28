"""P1-F4 周报路由：生成 / 列表 / 详情 / 推送。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from app import db
from app.errors import AppError, not_found
from app.reports import service as report_service

router = APIRouter(prefix="/api/reports", tags=["reports"])


class WeeklyGenerateRequest(BaseModel):
    week_start: str | None = Field(default=None, max_length=32)


class WeeklyPushRequest(BaseModel):
    channels: list[str] | None = None


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


def _handle_error(exc: Exception) -> Exception:
    if isinstance(exc, report_service.ReportNotFound):
        return not_found("weekly_report", str(exc))
    if isinstance(exc, report_service.ReportValidationError):
        return AppError("BAD_REQUEST", str(exc), status_code=400)
    return exc


@router.get("/weekly")
def get_weekly_reports(request: Request, limit: int = 52) -> dict[str, Any]:
    with _connect(request) as conn:
        items = report_service.list_weekly_reports(conn, limit=limit)
    return {"items": items, "total": len(items)}


@router.post("/weekly/generate")
def post_generate_weekly_report(
    request: Request,
    response: Response,
    body: WeeklyGenerateRequest | None = None,
) -> dict[str, Any]:
    week_start = body.week_start if body else None
    try:
        with _connect(request) as conn:
            report, created = report_service.generate_weekly_report(conn, week_start=week_start)
    except Exception as exc:  # noqa: BLE001
        raise _handle_error(exc) from exc
    response.status_code = 201 if created else 200
    return {**report, "created": created}


@router.get("/weekly/{week_start}")
def get_weekly_report_detail(request: Request, week_start: str) -> dict[str, Any]:
    try:
        with _connect(request) as conn:
            report = report_service.get_weekly_report(conn, week_start)
    except Exception as exc:  # noqa: BLE001
        raise _handle_error(exc) from exc
    if report is None:
        raise not_found("weekly_report", week_start)
    return report


@router.post("/weekly/{week_start}/push")
def post_push_weekly_report(
    request: Request,
    week_start: str,
    body: WeeklyPushRequest | None = None,
) -> dict[str, Any]:
    channels = body.channels if body else None
    try:
        with _connect(request) as conn:
            return report_service.push_weekly_report(conn, week_start, channels=channels)
    except Exception as exc:  # noqa: BLE001
        raise _handle_error(exc) from exc