"""自建同赛道榜单路由（T4-F2）：起飞榜 / 低粉爆款榜 / 高互动榜 / 神评榜。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Query, Request, Response

from app import db
from app.errors import bad_request, not_found
from app.exports import tabular_response
from app.trends import boards

router = APIRouter(prefix="/api/trend-boards", tags=["trend-boards"])


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


@router.get("/options")
def trend_board_options(request: Request) -> dict:
    """四个自建榜的标题/口径说明，以及赛道、分组筛选候选。"""
    with _connect(request) as conn:
        return boards.get_board_options(conn)


@router.get("/{board_type}")
def get_trend_board(
    board_type: str,
    request: Request,
    track: str | None = Query(default=None, description="赛道 ID（tracks.id）"),
    group: str | None = Query(default=None, description="分组 ID（groups.id）"),
    limit: int = Query(default=50, ge=1, le=100, description="返回条数上限（1–100）"),
) -> dict:
    """查询一个自建榜：返回 meta + 排名条目（作品卡片 / 神评评论 + 所属作品卡片）。"""
    try:
        params = boards.parse_board_params(track=track, group=group, limit=limit)
    except boards.BoardQueryError as exc:
        raise bad_request(str(exc)) from None
    try:
        with _connect(request) as conn:
            return boards.get_trend_board(
                conn, board_type, track=params.track, group=params.group, limit=params.limit
            )
    except boards.BoardNotFoundError:
        raise not_found("trend_board", board_type) from None
    except boards.BoardQueryError as exc:
        raise bad_request(str(exc)) from None


@router.get("/{board_type}/export")
def export_trend_board(
    board_type: str,
    request: Request,
    track: str | None = Query(default=None),
    group: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=100),
    format: Literal["csv", "xlsx"] = Query(default="csv"),
) -> Response:
    """导出自建榜（起飞/低粉爆款/高互动/神评，沿用赛道/分组筛选与条数上限）CSV/Excel。"""
    try:
        params = boards.parse_board_params(track=track, group=group, limit=limit)
        with _connect(request) as conn:
            result = boards.get_trend_board(conn, board_type, track=params.track, group=params.group, limit=params.limit)
    except boards.BoardNotFoundError:
        raise not_found("trend_board", board_type) from None
    except boards.BoardQueryError as exc:
        raise bad_request(str(exc)) from None
    headers = ["排名", "条目类型", "作品标题", "作者", "作者粉丝", "点赞", "评论", "收藏", "分享", "互动量E", "互动率IR", "爆款指数BI", "起飞指数", "发布时间", "平台作品ID", "神评内容", "神评点赞", "神评回复数", "作品链接"]
    rows = []
    for item in result["items"]:
        work = item.get("work") or {}
        comment = item.get("comment") or {}
        author = work.get("author") or {}
        platform_id = work.get("platform_work_id") or ""
        rows.append([
            item.get("rank"), "神评" if item.get("kind") == "comment" else "作品", work.get("title"),
            author.get("nickname"), author.get("followers"), work.get("digg"), work.get("comment_count"),
            work.get("collect_count"), work.get("share_count"), work.get("engagement"), work.get("interaction_rate"),
            work.get("viral_index"), work.get("rising_score"), work.get("publish_time"), platform_id,
            comment.get("content"), comment.get("digg_count"), comment.get("reply_count"),
            work.get("share_url") or (f"https://www.douyin.com/video/{platform_id}" if platform_id else ""),
        ])
    return tabular_response(headers=headers, rows=rows, filename_base=f"tracklens-board-{board_type}", fmt=format)
