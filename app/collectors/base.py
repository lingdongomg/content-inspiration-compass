"""CollectorAdapter Protocol 与能力常量（T1-F2，design.md D3）。"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.collectors.models import (
    AccountProfile,
    CommentItem,
    HotBoard,
    Page,
    WorkBrief,
    WorkDetail,
)

CAP_PROFILE = "profile"
CAP_WORKS = "works"
CAP_WORK_DETAIL = "work_detail"
CAP_COMMENTS = "comments"
CAP_COMMENT_REPLIES = "comment_replies"
CAP_HOT_BOARD = "hot_board"

ALL_CAPABILITIES: frozenset[str] = frozenset(
    {
        CAP_PROFILE,
        CAP_WORKS,
        CAP_WORK_DETAIL,
        CAP_COMMENTS,
        CAP_COMMENT_REPLIES,
        CAP_HOT_BOARD,
    }
)


@runtime_checkable
class CollectorAdapter(Protocol):
    """统一的采集适配器接口：业务层只依赖此协议与 models 中的 DTO。"""

    name: str

    def capabilities(self) -> frozenset[str]:
        """该后端声明支持的能力集合（与 routing 配置中的能力名一致）。"""
        ...

    def fetch_profile(self, sec_uid: str) -> AccountProfile:
        ...

    def fetch_works(
        self,
        sec_uid: str,
        *,
        cursor: str | None = None,
        count: int = 20,
    ) -> Page[WorkBrief]:
        ...

    def fetch_work(self, work_id: str) -> WorkDetail:
        ...

    def fetch_comments(
        self,
        work_id: str,
        *,
        cursor: str | None = None,
        count: int = 50,
    ) -> Page[CommentItem]:
        ...

    def fetch_comment_replies(
        self,
        work_id: str,
        comment_id: str,
        *,
        cursor: str | None = None,
        count: int = 20,
    ) -> Page[CommentItem]:
        ...

    def fetch_hot_board(self) -> HotBoard:
        ...
