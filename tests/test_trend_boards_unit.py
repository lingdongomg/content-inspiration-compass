"""T4-F2 自建榜单元测试：榜单元信息、参数校验与阈值口径。"""

from __future__ import annotations

import uuid

import pytest

from app.metrics.thresholds import (
    HIGH_INTERACTION_MIN_DIGG,
    HIGH_INTERACTION_MIN_ENGAGEMENT,
    HIGH_INTERACTION_MIN_FOLLOWERS,
    LOW_FAN_FOLLOWERS,
    LOW_FAN_VIRAL_THRESHOLD,
    RISING_BOARD_WINDOW_HOURS,
    RISING_THRESHOLD,
    TOP_COMMENT_MIN_DIGG,
    TOP_COMMENT_WORK_DIGG_RATIO,
)
from app.trends.boards import (
    BOARD_HIGH_INTERACTION,
    BOARD_LOW_FAN_VIRAL,
    BOARD_META,
    BOARD_RISING,
    BOARD_TOP_COMMENTS,
    BOARD_TYPES,
    BoardNotFoundError,
    BoardQueryError,
    get_trend_board,
    parse_board_params,
)


def test_four_boards_defined_with_stable_meta_and_thresholds():
    assert BOARD_TYPES == (BOARD_RISING, BOARD_LOW_FAN_VIRAL, BOARD_HIGH_INTERACTION, BOARD_TOP_COMMENTS)
    assert set(BOARD_META) == set(BOARD_TYPES)
    assert [BOARD_META[t]["title"] for t in BOARD_TYPES] == ["起飞榜", "低粉爆款榜", "高互动榜", "神评榜"]
    for board_type in BOARD_TYPES:
        meta = BOARD_META[board_type]
        assert meta["description"] and meta["criteria"] and meta["short"]
    # 口径阈值（与 PRD / 规格一致）
    assert RISING_THRESHOLD == 95.0 and RISING_BOARD_WINDOW_HOURS == 48
    assert LOW_FAN_FOLLOWERS == 50_000 and LOW_FAN_VIRAL_THRESHOLD == 95.0
    assert HIGH_INTERACTION_MIN_FOLLOWERS == 1000
    assert HIGH_INTERACTION_MIN_ENGAGEMENT == 1000
    assert HIGH_INTERACTION_MIN_DIGG == 100
    assert TOP_COMMENT_MIN_DIGG == 50 and TOP_COMMENT_WORK_DIGG_RATIO == 0.05
    # 口径文案反映阈值
    assert "48" in BOARD_META[BOARD_RISING]["criteria"] and "95" in BOARD_META[BOARD_RISING]["criteria"]
    assert "50000" in BOARD_META[BOARD_LOW_FAN_VIRAL]["criteria"]
    assert "5%" in BOARD_META[BOARD_TOP_COMMENTS]["criteria"]


def test_parse_board_params_validation():
    default = parse_board_params()
    assert default.track is None and default.group is None and default.limit == 50
    tid = str(uuid.uuid4())
    gid = str(uuid.uuid4())
    parsed = parse_board_params(track=f" {tid} ", group=gid, limit="20")
    assert parsed.track == tid and parsed.group == gid and parsed.limit == 20
    assert parse_board_params(track="", group="  ", limit="").limit == 50
    with pytest.raises(BoardQueryError):
        parse_board_params(track="not-a-uuid")
    with pytest.raises(BoardQueryError):
        parse_board_params(group="123")
    for bad_limit in (0, 101, -1, "abc"):
        with pytest.raises(BoardQueryError):
            parse_board_params(limit=bad_limit)


def test_unknown_board_raises_not_found_without_touching_db():
    with pytest.raises(BoardNotFoundError):
        get_trend_board(None, "not_a_board")
