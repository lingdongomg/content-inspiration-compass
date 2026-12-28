"""采集层统一 DTO（T1-F2）。

上游采集器（候选 A / 候选 B）的响应字段在各自后端内归一化为这些数据类；
业务层（accounts / works / comments / trend 等模块）只依赖 DTO，不感知上游字段差异。
字段与 `w1/db/001_init.sql` 的列对应关系见 docs/research/T1-F2.md §3.3。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Generic, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class Page(Generic[T]):
    items: list[T]
    next_cursor: str | None = None
    has_more: bool = False


@dataclass(frozen=True)
class AccountProfile:
    platform: str
    sec_uid: str
    nickname: str
    unique_id: str | None = None          # 抖音号（accounts.douyin_id）
    signature: str | None = None          # 简介（accounts.bio）
    verified: bool = False
    avatar_url: str | None = None
    follower_count: int | None = None     # accounts.followers
    following_count: int | None = None
    total_likes: int | None = None        # 获赞总数（上游 total_digg，accounts.total_likes）
    works_count: int | None = None        # 上游 content_count，accounts.works_count
    web_url: str | None = None


@dataclass(frozen=True)
class WorkStats:
    """互动统计。字段为 None 表示上游本次未返回该字段（缺失），不得补 0 落库。"""

    digg: int | None = None
    comment: int | None = None
    collect: int | None = None
    share: int | None = None
    play: int | None = None               # 对标作品通常不可得，保持 None（不补 0）


@dataclass(frozen=True)
class WorkBrief:
    platform: str
    work_id: str                          # 上游 content_id / aweme_id（works.platform_work_id）
    author_uid: str | None = None
    author_nickname: str | None = None
    title: str | None = None
    description: str | None = None
    tags: tuple[str, ...] = ()
    duration_ms: int | None = None
    cover_url: str | None = None
    web_url: str | None = None
    created_at: datetime | None = None
    kind: str | None = None               # video / image
    stats: WorkStats = field(default_factory=WorkStats)


@dataclass(frozen=True)
class WorkDetail(WorkBrief):
    music_title: str | None = None
    music_author: str | None = None
    media_url: str | None = None          # 无水印视频流；图集为空（None）


@dataclass(frozen=True)
class CommentItem:
    platform: str
    comment_id: str                       # 上游 comment_id / cid（comments.platform_comment_id）
    work_id: str                          # 所属作品（content_id）
    text: str
    parent_id: str | None = None          # 父评论 id；主评论为 None
    author_name: str | None = None
    author_sec_uid: str | None = None
    author_avatar_url: str | None = None
    digg_count: int = 0
    reply_count: int = 0
    is_pinned: bool = False
    is_author_liked: bool = False
    created_at: datetime | None = None


@dataclass(frozen=True)
class HotItem:
    word: str
    web_url: str | None = None
    rank: int | None = None               # 上游 rank 可能为 null；T4 入库时按顺序补编号
    hot_value: int | None = None
    content_count: int | None = None
    cover_url: str | None = None
    platform: str = "douyin"


@dataclass(frozen=True)
class HotBoard:
    platform: str
    board: str                            # 例：trending
    items: list[HotItem] = field(default_factory=list)
