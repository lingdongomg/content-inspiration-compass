"""赛道热词周报路由（T4-F3）：查询某赛道某周热词、入队重算。"""

from __future__ import annotations

from typing import Literal

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field

from app import db
from app.errors import bad_request, not_found
from app.exports import tabular_response
from app.jobs import queue
from app.trends import hot_words

router = APIRouter(prefix="/api/hot-words", tags=["hot-words"])


class HotWordsRecomputeRequest(BaseModel):
    track_id: str | None = Field(default=None, description="赛道 ID；缺省计算全部赛道")
    week: str | None = Field(default=None, description="YYYY-MM-DD（归一化到所在周周一）；缺省为本周")


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


@router.get("")
def list_hot_words(
    request: Request,
    track: str | None = Query(default=None, description="赛道 ID；缺省为最早创建的赛道"),
    week: str | None = Query(default=None, description="YYYY-MM-DD（归一化到所在周周一）；缺省为最近有数据的周，无数据则为本周"),
) -> dict:
    """赛道热词周报：Top 热词、提及次数、上周对比、环比增长率、新词标记、来源、示例作品。"""
    try:
        with _connect(request) as conn:
            return hot_words.get_hot_words(conn, track=track, week=week)
    except hot_words.HotWordQueryError as exc:
        raise bad_request(str(exc)) from None
    except hot_words.HotWordTrackNotFound:
        raise not_found("track", track) from None


@router.get("/export")
def export_hot_words(
    request: Request,
    track: str | None = Query(default=None, description="赛道 ID；缺省为最早创建的赛道"),
    week: str | None = Query(default=None, description="YYYY-MM-DD（归一化到所在周周一）"),
    format: Literal["csv", "xlsx"] = Query(default="csv"),
) -> Response:
    """导出某赛道某周热词周报（CSV/Excel，含提及/环比/新词/来源/命中关键词/示例作品）。"""
    try:
        with _connect(request) as conn:
            data = hot_words.get_hot_words(conn, track=track, week=week)
    except hot_words.HotWordQueryError as exc:
        raise bad_request(str(exc)) from None
    except hot_words.HotWordTrackNotFound:
        raise not_found("track", track) from None
    headers = ["赛道", "周起始", "周结束", "排名", "热词", "提及次数", "上周提及", "环比增长率", "新词", "来源", "命中关键词", "示例作品ID"]
    rows = [
        [
            data.get("track_name") or "", data.get("week_start") or "", data.get("week_end") or "", index, item.get("word"),
            item.get("mentions"), item.get("prev_mentions"), item.get("growth"), item.get("is_new"), item.get("source"),
            item.get("matched_keyword"), item.get("sample_work_ids") or [],
        ]
        for index, item in enumerate(data.get("items") or [], start=1)
    ]
    return tabular_response(headers=headers, rows=rows, filename_base="tracklens-hot-words", fmt=format)


@router.post("/recompute", status_code=202)
def recompute_hot_words(payload: HotWordsRecomputeRequest, request: Request) -> dict:
    """入队热词重算任务（同一赛道同一周活跃期去重；完成后查询接口即可看到新结果）。"""
    now = datetime.now(timezone.utc)
    try:
        stat_week = (
            hot_words.parse_week(payload.week, field="week")
            if payload.week
            else hot_words.current_week_start(now)
        )
    except hot_words.HotWordQueryError as exc:
        raise bad_request(str(exc)) from None
    if stat_week is None:  # pragma: no cover
        stat_week = hot_words.current_week_start(now)
    if stat_week > hot_words.current_week_start(now):
        raise bad_request("week 不能晚于本周")

    track_id: str | None = None
    with _connect(request) as conn:
        if payload.track_id is not None and payload.track_id.strip():
            try:
                track_id = str(uuid.UUID(payload.track_id.strip()))
            except (ValueError, AttributeError, TypeError):
                raise bad_request(f"track_id 不是合法的 UUID：{payload.track_id!r}") from None
            exists = conn.execute("SELECT 1 FROM tracks WHERE id = %s", (track_id,)).fetchone()
            if exists is None:
                raise not_found("track", payload.track_id)
        body: dict[str, str] = {"stat_week": stat_week.isoformat()}
        if track_id:
            body["track_id"] = track_id
        dedupe_key = f"hot_words:{track_id or 'all'}:{stat_week.isoformat()}"
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_HOT_WORDS,
            target_type="all",
            target_id="*",
            dedupe_key=dedupe_key,
            priority=queue.JOB_PRIORITIES[queue.JOB_HOT_WORDS],
            payload=body,
        )
    return {
        "job_id": job_id,
        "created": job_id is not None,
        "stat_week": stat_week.isoformat(),
        "track_id": track_id,
        "dedupe_key": dedupe_key,
    }
