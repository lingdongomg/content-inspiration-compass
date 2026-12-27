"""MockBackend（T1-F2）：不访问网络的内存固定数据，用于契约测试与本地演示。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

from app.collectors.base import (
    ALL_CAPABILITIES,
    CAP_COMMENTS,
    CAP_COMMENT_REPLIES,
    CAP_HOT_BOARD,
    CAP_PROFILE,
    CAP_WORK_DETAIL,
    CAP_WORKS,
)
from app.collectors.errors import CapabilityNotConfiguredError
from app.collectors.models import (
    AccountProfile,
    CommentItem,
    HotBoard,
    HotItem,
    Page,
    WorkBrief,
    WorkDetail,
    WorkStats,
)

_FIXED_TIME = datetime(2026, 12, 26, 9, 40, 34, tzinfo=timezone.utc)


class MockBackend:
    """返回稳定 DTO 的假后端；capabilities 可裁剪用于测试未配置能力。"""

    def __init__(self, *, name: str = "mock", capabilities: Iterable[str] | None = None) -> None:
        self.name = name
        self._capabilities = frozenset(ALL_CAPABILITIES if capabilities is None else capabilities)

    def capabilities(self) -> frozenset[str]:
        return self._capabilities

    def _require(self, capability: str) -> None:
        if capability not in self._capabilities:
            raise CapabilityNotConfiguredError(
                f"collector backend '{self.name}' does not provide capability '{capability}'",
                details={"backend": self.name, "capability": capability},
            )

    def fetch_profile(self, sec_uid: str) -> AccountProfile:
        self._require(CAP_PROFILE)
        return AccountProfile(
            platform="douyin",
            sec_uid=sec_uid,
            nickname="Mock 账号",
            unique_id="mock_001",
            signature="Mock 签名（用于测试）",
            verified=False,
            avatar_url="https://mock.example/avatar.png",
            follower_count=52000,
            following_count=12,
            total_likes=310000,
            works_count=3,
            web_url=f"https://www.douyin.com/user/{sec_uid}",
        )

    def _work(self, sec_uid: str, index: int) -> WorkBrief:
        return WorkBrief(
            platform="douyin",
            work_id=f"{sec_uid}_w{index}",
            author_uid=sec_uid,
            author_nickname="Mock 账号",
            title=f"Mock 作品 {index}",
            description=f"Mock 文案 {index}",
            tags=("Mock", "测试"),
            duration_ms=30000 + index * 1000,
            cover_url=f"https://mock.example/cover{index}.jpg",
            web_url=f"https://www.douyin.com/video/{sec_uid}_w{index}",
            created_at=_FIXED_TIME,
            kind="video",
            stats=WorkStats(digg=100 * index, comment=10 * index, collect=5 * index, share=2 * index, play=None),
        )

    def fetch_works(self, sec_uid: str, *, cursor: str | None = None, count: int = 20) -> Page[WorkBrief]:
        self._require(CAP_WORKS)
        items = [self._work(sec_uid, index) for index in (1, 2, 3)]
        start = int(cursor) if cursor and cursor.isdigit() else 0
        return Page(items=items[start : start + max(1, int(count))], next_cursor=None, has_more=False)

    def fetch_work(self, work_id: str) -> WorkDetail:
        self._require(CAP_WORK_DETAIL)
        base = self._work("mock_author", 1)
        return WorkDetail(
            platform=base.platform,
            work_id=work_id,
            author_uid=base.author_uid,
            author_nickname=base.author_nickname,
            title=base.title,
            description=base.description,
            tags=base.tags,
            duration_ms=base.duration_ms,
            cover_url=base.cover_url,
            web_url=base.web_url,
            created_at=base.created_at,
            kind=base.kind,
            stats=base.stats,
            music_title="Mock 音乐",
            music_author="Mock 音乐人",
            media_url="https://mock.example/video.mp4",
        )

    def fetch_comments(self, work_id: str, *, cursor: str | None = None, count: int = 50) -> Page[CommentItem]:
        self._require(CAP_COMMENTS)
        items = [
            CommentItem(
                platform="douyin",
                comment_id=f"{work_id}_c1",
                work_id=work_id,
                text="求教程！",
                author_name="Mock 用户 A",
                author_sec_uid="mock_user_a",
                digg_count=128,
                reply_count=1,
                created_at=_FIXED_TIME,
            ),
            CommentItem(
                platform="douyin",
                comment_id=f"{work_id}_c2",
                work_id=work_id,
                text="这条讲得很清楚",
                author_name="Mock 用户 B",
                author_sec_uid="mock_user_b",
                digg_count=35,
                reply_count=0,
                is_pinned=True,
                created_at=_FIXED_TIME,
            ),
        ]
        return Page(items=items, next_cursor=None, has_more=False)

    def fetch_comment_replies(
        self,
        work_id: str,
        comment_id: str,
        *,
        cursor: str | None = None,
        count: int = 20,
    ) -> Page[CommentItem]:
        self._require(CAP_COMMENT_REPLIES)
        return Page(
            items=[
                CommentItem(
                    platform="douyin",
                    comment_id=f"{comment_id}_r1",
                    work_id=work_id,
                    text="已私信，看置顶评论",
                    parent_id=comment_id,
                    author_name="Mock 作者",
                    author_sec_uid="mock_author",
                    digg_count=8,
                    reply_count=0,
                    created_at=_FIXED_TIME,
                )
            ],
            next_cursor=None,
            has_more=False,
        )

    def fetch_hot_board(self) -> HotBoard:
        self._require(CAP_HOT_BOARD)
        return HotBoard(
            platform="douyin",
            board="trending",
            items=[
                HotItem(word="Mock 热词一", web_url="https://www.douyin.com/hot/1", rank=None, hot_value=None),
                HotItem(word="Mock 热词二", web_url="https://www.douyin.com/hot/2", rank=None, hot_value=1000),
            ],
        )
