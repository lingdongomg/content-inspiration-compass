"""热榜看板路由（T4-F1）：槽位总览、批次条目与缺采补采入队。"""

from __future__ import annotations

from typing import Literal

from datetime import date as date_cls

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field

from app import db
from app.errors import bad_request, not_found
from app.exports import tabular_response
from app.jobs import queue
from app.trends import service as trends_service

router = APIRouter(prefix="/api/hot-boards", tags=["hot-boards"])


class HotBackfillRequest(BaseModel):
    board_type: str = Field(default="trending", max_length=40)
    date: str | None = Field(default=None, description="YYYY-MM-DD；缺省按最近 24 小时缺失槽位补采")


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


@router.get("")
def get_hot_boards(
    request: Request,
    board_type: str = Query(default="trending", description="榜单类型，如 trending"),
    date: str | None = Query(default=None, description="本地日 YYYY-MM-DD（Asia/Shanghai），缺省为今天"),
) -> dict:
    """某榜单某日的槽位总览：48 个半小时候选槽位（今天截至当前槽位）、已采/缺采、最近快照时间。"""
    with _connect(request) as conn:
        try:
            return trends_service.get_hot_board_overview(conn, board_type=board_type, date=date)
        except trends_service.HotBoardQueryError as exc:
            raise bad_request(str(exc)) from None


@router.get("/export")
def export_hot_boards(
    request: Request,
    board_type: str = Query(default="trending"),
    date: str | None = Query(default=None, description="本地日 YYYY-MM-DD；缺省为今天"),
    format: Literal["csv", "xlsx"] = Query(default="csv"),
) -> Response:
    """按平台热榜看板导出某榜单某日全部已采批次条目（CSV/Excel）。"""
    with _connect(request) as conn:
        try:
            overview = trends_service.get_hot_board_overview(conn, board_type=board_type, date=date)
            rows: list[list[object]] = []
            for slot in overview.get("slots", []):
                if not slot.get("filled"):
                    continue
                batch = trends_service.get_hot_board_items(conn, board_type=board_type, snapshot_at=slot["snapshot_at"])
                if not batch:
                    continue
                for item in batch["items"]:
                    rows.append([
                        overview["label"], slot["snapshot_at"], item["rank"], item["title"], item["heat"],
                        item["category"], item["matched_keyword"], item["item_url"],
                    ])
        except trends_service.HotBoardQueryError as exc:
            raise bad_request(str(exc)) from None
    headers = ["榜单", "批次时间", "排名", "标题", "热度", "分类", "命中关键词", "原文链接"]
    return tabular_response(headers=headers, rows=rows, filename_base=f"tracklens-hotboard-{overview['date']}", fmt=format)


@router.get("/items")
def get_hot_board_items(
    request: Request,
    snapshot_at: str = Query(..., description="槽位时间（ISO 8601，UTC 或带时区）"),
    board_type: str = Query(default="trending"),
) -> dict:
    """某个快照批次的条目（按 rank 升序）；批次缺失返回 404。"""
    with _connect(request) as conn:
        try:
            result = trends_service.get_hot_board_items(conn, board_type=board_type, snapshot_at=snapshot_at)
        except trends_service.HotBoardQueryError as exc:
            raise bad_request(str(exc)) from None
    if result is None:
        raise not_found("hot_board_batch", snapshot_at)
    return result


@router.post("/backfill", status_code=202)
def enqueue_hot_backfill(payload: HotBackfillRequest, request: Request) -> dict:
    """入队一条补采任务：按槽位清单为缺失批次入队 hot_snapshot（数据为补采时刻的当前榜单）。"""
    try:
        board_type = trends_service._validate_board_type(payload.board_type)
    except trends_service.HotBoardQueryError as exc:
        raise bad_request(str(exc)) from None
    day: str | None = None
    if payload.date:
        try:
            if len(payload.date.strip()) != 10:
                raise ValueError
            parsed = date_cls.fromisoformat(payload.date.strip())
        except ValueError:
            raise bad_request(f"date 不是合法日期（YYYY-MM-DD）：{payload.date!r}") from None
        if parsed > trends_service.shanghai_today():
            raise bad_request("date 不能晚于今天")
        day = parsed.isoformat()
    payload_body: dict[str, str] = {"board_type": board_type}
    if day:
        payload_body["date"] = day
    dedupe_key = f"hot_backfill:{board_type}:{day or 'recent'}"
    with _connect(request) as conn:
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_HOT_BACKFILL,
            target_type="all",
            target_id="*",
            dedupe_key=dedupe_key,
            priority=queue.JOB_PRIORITIES[queue.JOB_HOT_BACKFILL],
            payload=payload_body,
        )
    return {"job_id": job_id, "created": job_id is not None, "dedupe_key": dedupe_key}
