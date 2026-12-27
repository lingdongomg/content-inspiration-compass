"""MockBackend 契约测试（T1-F2）：六项能力返回正确的 DTO 类型/字段，能力裁剪与未配置能力报错。"""

from __future__ import annotations

import pytest

from app.collectors import (
    CAP_COMMENTS,
    CAP_COMMENT_REPLIES,
    CAP_HOT_BOARD,
    CAP_PROFILE,
    CAP_WORK_DETAIL,
    CAP_WORKS,
    CapabilityNotConfiguredError,
    CollectorAdapter,
    MockBackend,
)
from app.collectors.models import (
    AccountProfile,
    CommentItem,
    HotBoard,
    HotItem,
    Page,
    WorkBrief,
    WorkDetail,
)


def test_mock_backend_satisfies_protocol_and_all_capabilities():
    mock = MockBackend()
    assert isinstance(mock, CollectorAdapter)
    assert mock.capabilities() == frozenset(
        {CAP_PROFILE, CAP_WORKS, CAP_WORK_DETAIL, CAP_COMMENTS, CAP_COMMENT_REPLIES, CAP_HOT_BOARD}
    )

    profile = mock.fetch_profile("sec_1")
    assert isinstance(profile, AccountProfile)
    assert profile.sec_uid == "sec_1"
    assert profile.follower_count == 52000 and profile.total_likes == 310000

    works = mock.fetch_works("sec_1", count=2)
    assert isinstance(works, Page)
    assert len(works.items) == 2
    assert all(isinstance(item, WorkBrief) for item in works.items)
    assert works.items[0].stats.play is None  # 播放量缺失保持 None
    assert works.items[0].tags == ("Mock", "测试")

    detail = mock.fetch_work("w_1")
    assert isinstance(detail, WorkDetail)
    assert detail.work_id == "w_1"
    assert detail.music_title == "Mock 音乐"
    assert detail.media_url.endswith(".mp4")

    comments = mock.fetch_comments("w_1")
    assert isinstance(comments, Page)
    assert len(comments.items) == 2
    assert all(isinstance(item, CommentItem) for item in comments.items)
    assert comments.items[0].parent_id is None
    assert comments.items[0].work_id == "w_1"

    replies = mock.fetch_comment_replies("w_1", "w_1_c1")
    assert len(replies.items) == 1
    assert replies.items[0].parent_id == "w_1_c1"

    board = mock.fetch_hot_board()
    assert isinstance(board, HotBoard)
    assert board.board == "trending"
    assert len(board.items) == 2 and all(isinstance(item, HotItem) for item in board.items)
    assert board.items[0].rank is None


def test_mock_backend_subset_rejects_unconfigured_capabilities():
    limited = MockBackend(capabilities=[CAP_PROFILE])
    assert limited.fetch_profile("sec_1").sec_uid == "sec_1"
    for call in (
        lambda: limited.fetch_works("sec_1"),
        lambda: limited.fetch_work("w_1"),
        lambda: limited.fetch_comments("w_1"),
        lambda: limited.fetch_comment_replies("w_1", "c_1"),
        lambda: limited.fetch_hot_board(),
    ):
        with pytest.raises(CapabilityNotConfiguredError) as excinfo:
            call()
        assert excinfo.value.code == "CAPABILITY_NOT_CONFIGURED"
        assert excinfo.value.retryable is False
