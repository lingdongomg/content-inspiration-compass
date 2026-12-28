"""自建同赛道榜单路由（T4-F2）：起飞榜 / 低粉爆款榜 / 高互动榜 / 神评榜。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from app import db
from app.errors import bad_request, not_found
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
