"""候选 A 后端：Evil0ctal/Douyin_TikTok_Download_API v5（T1-F2）。

接口事实来自 T1-F1 实测（docs/research/T1-F1.md）：
- GET /api/v1/{platform}/user?sec_user_id=
- GET /api/v1/{platform}/user/posts?sec_user_id=&count=&cursor=
- GET /api/v1/{platform}/video?aweme_id=
- GET /api/v1/{platform}/video/comments?aweme_id=&count=&cursor=
- GET /api/v1/{platform}/video/comments/replies?aweme_id=&comment_id=&count=&cursor=（风控受限，待 1.1.6）
- GET /api/v1/{platform}/trending
响应信封 {success, data, error, meta}；wait=<秒> 同步等待（上限 30），超时返回 202 + task_id。
"""

from __future__ import annotations

import os
from typing import Any, Iterable, Mapping

from app.collectors.base import (
    ALL_CAPABILITIES,
    CAP_COMMENTS,
    CAP_COMMENT_REPLIES,
    CAP_HOT_BOARD,
    CAP_PROFILE,
    CAP_WORK_DETAIL,
    CAP_WORKS,
)
from app.collectors.errors import (
    CapabilityNotConfiguredError,
    CollectorConfigError,
    CollectorResponseError,
    CollectorTimeoutError,
    error_from_response,
)
from app.collectors.http import HttpResponse, JsonHttpClient, UrllibJsonClient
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
from app.collectors.values import as_int, as_str, first_mapping, parse_datetime


def _pick_cover(covers: Any) -> str | None:
    """优先取横版封面（width > height，视频封面），否则第一张。"""
    if not isinstance(covers, list):
        return None
    first_url: str | None = None
    for cover in covers:
        if not isinstance(cover, Mapping):
            continue
        url = as_str(cover.get("url"))
        if not url:
            continue
        if first_url is None:
            first_url = url
        width = as_int(cover.get("width"))
        height = as_int(cover.get("height"))
        if width and height and width > height:
            return url
    return first_url


class DouyinAPIBackend:
    """CollectorAdapter 的候选 A 实现。"""

    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        api_key_env: str = "COLLECTOR_API_KEY",
        timeout_sec: float = 45.0,
        wait_sec: float = 30.0,
        platform: str = "douyin",
        capabilities: Iterable[str] | None = None,
        http: JsonHttpClient | None = None,
    ) -> None:
        self.name = name
        self._base_url = base_url.rstrip("/")
        self._api_key_env = api_key_env
        self._timeout_sec = float(timeout_sec)
        self._wait_sec = float(wait_sec)
        self._platform = platform
        self._capabilities = frozenset(ALL_CAPABILITIES if capabilities is None else capabilities)
        self._http: JsonHttpClient = http or UrllibJsonClient()

    # ------------------------------------------------------------------ 基础
    def capabilities(self) -> frozenset[str]:
        return self._capabilities

    def _require(self, capability: str) -> None:
        if capability not in self._capabilities:
            raise CapabilityNotConfiguredError(
                f"collector backend '{self.name}' does not provide capability '{capability}'",
                details={"backend": self.name, "capability": capability},
            )

    def _api_key(self) -> str:
        key = os.environ.get(self._api_key_env, "").strip()
        if not key:
            raise CollectorConfigError(
                f"collector API key is missing: set environment variable {self._api_key_env}",
                details={"env": self._api_key_env},
            )
        return key

    def _wait_param(self) -> str:
        wait = self._wait_sec
        return str(int(wait)) if float(wait).is_integer() else str(wait)

    def _get(self, path: str, params: Mapping[str, str], *, wait: bool = True) -> Any:
        key = self._api_key()
        query = dict(params)
        if wait:
            query["wait"] = self._wait_param()
        response: HttpResponse = self._http.get(
            f"{self._base_url}{path}",
            params=query,
            headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
            timeout=self._timeout_sec,
        )
        return self._unwrap(response)

    @staticmethod
    def _unwrap(response: HttpResponse) -> Any:
        status = response.status
        body = response.body
        if status == 200:
            if isinstance(body, Mapping) and body.get("success") is True and "data" in body:
                return body["data"]
            raise CollectorResponseError(
                "unexpected collector response envelope",
                details={"status": status},
            )
        if status == 202:
            task_id = None
            if isinstance(body, Mapping):
                data = body.get("data")
                if isinstance(data, Mapping):
                    raw_task = data.get("task_id")
                    task_id = str(raw_task) if raw_task else None
            raise CollectorTimeoutError(
                "collector did not finish within the synchronous wait window (async task accepted)",
                task_id=task_id,
            )
        raise error_from_response(status, body)

    # ------------------------------------------------------------------ 映射
    @staticmethod
    def _map_stats(item: Mapping[str, Any]) -> WorkStats:
        # 缺失字段保持 None：由写库层保留既有值/默认值，不把「上游本次没返回」误写成 0。
        stats = first_mapping(item.get("stats"))
        return WorkStats(
            digg=as_int(stats.get("digg_count")),
            comment=as_int(stats.get("comment_count")),
            collect=as_int(stats.get("collect_count")),
            share=as_int(stats.get("share_count")),
            play=as_int(stats.get("play_count")),
        )

    def _work_fields(self, item: Any) -> dict[str, Any]:
        if not isinstance(item, Mapping):
            raise CollectorResponseError("work item is not an object")
        work_id = as_str(item.get("content_id"))
        if not work_id:
            raise CollectorResponseError("work item is missing content_id")
        media = first_mapping(item.get("media"))
        author = first_mapping(item.get("author"))
        raw_tags = item.get("tags")
        tags = tuple(tag for tag in (as_str(t) for t in raw_tags) if tag) if isinstance(raw_tags, list) else ()
        return {
            "platform": as_str(item.get("platform")) or self._platform,
            "work_id": work_id,
            "author_uid": as_str(author.get("uid")),
            "author_nickname": as_str(author.get("nickname")),
            "title": as_str(item.get("title")),
            "description": as_str(item.get("description")),
            "tags": tags,
            "duration_ms": as_int(item.get("duration_ms")),
            "cover_url": _pick_cover(media.get("covers")),
            "web_url": as_str(item.get("web_url")),
            "created_at": parse_datetime(item.get("created_at")),
            "kind": as_str(item.get("kind")),
            "stats": self._map_stats(item),
        }

    def _map_work_brief(self, item: Any) -> WorkBrief:
        return WorkBrief(**self._work_fields(item))

    def _map_work_detail(self, item: Any) -> WorkDetail:
        fields = self._work_fields(item)
        media = first_mapping(item.get("media"))
        video = first_mapping(media.get("video"))
        music = first_mapping(item.get("music"))
        return WorkDetail(
            **fields,
            music_title=as_str(music.get("title")),
            music_author=as_str(music.get("author")),
            media_url=as_str(video.get("url")),
        )

    def _map_comment(self, item: Any, work_id: str, parent_fallback: str | None = None) -> CommentItem:
        if not isinstance(item, Mapping):
            raise CollectorResponseError("comment item is not an object")
        comment_id = as_str(item.get("comment_id")) or as_str(item.get("cid"))
        if not comment_id:
            raise CollectorResponseError("comment item is missing comment_id")
        author = first_mapping(item.get("author"))
        avatar = author.get("avatar")
        avatar_url = as_str(avatar.get("url")) if isinstance(avatar, Mapping) else as_str(avatar)
        parent_id = as_str(item.get("parent_id")) or parent_fallback
        return CommentItem(
            platform=as_str(item.get("platform")) or self._platform,
            comment_id=comment_id,
            work_id=as_str(item.get("content_id")) or work_id,
            text=as_str(item.get("text")) or "",
            parent_id=parent_id,
            author_name=as_str(author.get("nickname")),
            author_sec_uid=as_str(author.get("sec_uid")) or as_str(author.get("uid")),
            author_avatar_url=avatar_url,
            digg_count=as_int(item.get("digg_count")) or 0,
            reply_count=as_int(item.get("reply_count")) or 0,
            is_pinned=bool(item.get("is_pinned")),
            is_author_liked=bool(item.get("is_author_liked")),
            created_at=parse_datetime(item.get("created_at")),
        )

    @staticmethod
    def _items_of(data: Any, what: str) -> tuple[list[Any], str | None, bool]:
        if not isinstance(data, Mapping):
            raise CollectorResponseError(f"{what} response is not an object")
        items = data.get("items")
        if not isinstance(items, list):
            raise CollectorResponseError(f"{what} response is missing items list")
        return items, as_str(data.get("cursor")), bool(data.get("has_more"))

    def _page_of_works(self, data: Any) -> Page[WorkBrief]:
        items, cursor, has_more = self._items_of(data, "works")
        mapped = [self._map_work_brief(item) for item in items if isinstance(item, Mapping)]
        return Page(items=mapped, next_cursor=cursor, has_more=has_more)

    def _page_of_comments(self, data: Any, work_id: str, parent_fallback: str | None) -> Page[CommentItem]:
        items, cursor, has_more = self._items_of(data, "comments")
        mapped = [
            self._map_comment(item, work_id, parent_fallback=parent_fallback)
            for item in items
            if isinstance(item, Mapping)
        ]
        return Page(items=mapped, next_cursor=cursor, has_more=has_more)

    # ------------------------------------------------------------------ 非协议辅助能力
    def resolve_account_sec_uid(self, raw_input: str) -> str | None:
        """用采集器本地链接识别端点（/api/v1/tools/parse-url）从分享文案/短链/视频链解析账号 sec_uid。

        非 CollectorAdapter 协议必须方法：仅候选 A 后端提供，供 T2-F1 账号添加时按需回退使用。
        仅当识别结果为 douyin 的 user 资源且 resource_id 形如 sec_uid 时返回，否则返回 None。
        """
        data = self._get("/api/v1/tools/parse-url", {"url": raw_input}, wait=False)
        if not isinstance(data, Mapping):
            return None
        platform = str(data.get("platform") or "").lower()
        resource = str(data.get("resource") or "").lower()
        if platform != self._platform or resource not in ("user", "profile"):
            return None
        candidate = as_str(data.get("resource_id")) or as_str(data.get("handle"))
        if candidate and candidate.startswith("MS4wLjABAAAA") and len(candidate) >= 24:
            return candidate
        return None

    # ------------------------------------------------------------------ 能力方法
    def fetch_profile(self, sec_uid: str) -> AccountProfile:
        self._require(CAP_PROFILE)
        data = self._get(f"/api/v1/{self._platform}/user", {"sec_user_id": sec_uid})
        if not isinstance(data, Mapping):
            raise CollectorResponseError("profile response is not an object")
        stats = first_mapping(data.get("stats"))
        avatar = first_mapping(data.get("avatar"))
        return AccountProfile(
            platform=as_str(data.get("platform")) or self._platform,
            sec_uid=as_str(data.get("sec_uid")) or as_str(data.get("uid")) or sec_uid,
            nickname=as_str(data.get("nickname")) or "",
            unique_id=as_str(data.get("unique_id")),
            signature=as_str(data.get("signature")),
            verified=bool(data.get("verified")),
            avatar_url=as_str(avatar.get("url")),
            follower_count=as_int(stats.get("follower_count")),
            following_count=as_int(stats.get("following_count")),
            total_likes=as_int(stats.get("total_digg")),
            works_count=as_int(stats.get("content_count")),
            web_url=as_str(data.get("web_url")),
        )

    def fetch_works(self, sec_uid: str, *, cursor: str | None = None, count: int = 20) -> Page[WorkBrief]:
        self._require(CAP_WORKS)
        params: dict[str, str] = {"sec_user_id": sec_uid, "count": str(int(count))}
        if cursor:
            params["cursor"] = cursor
        data = self._get(f"/api/v1/{self._platform}/user/posts", params)
        return self._page_of_works(data)

    def fetch_work(self, work_id: str) -> WorkDetail:
        self._require(CAP_WORK_DETAIL)
        data = self._get(f"/api/v1/{self._platform}/video", {"aweme_id": work_id})
        return self._map_work_detail(data)

    def fetch_comments(self, work_id: str, *, cursor: str | None = None, count: int = 50) -> Page[CommentItem]:
        self._require(CAP_COMMENTS)
        params: dict[str, str] = {"aweme_id": work_id, "count": str(int(count))}
        if cursor:
            params["cursor"] = cursor
        data = self._get(f"/api/v1/{self._platform}/video/comments", params)
        return self._page_of_comments(data, work_id, parent_fallback=None)

    def fetch_comment_replies(
        self,
        work_id: str,
        comment_id: str,
        *,
        cursor: str | None = None,
        count: int = 20,
    ) -> Page[CommentItem]:
        self._require(CAP_COMMENT_REPLIES)
        params: dict[str, str] = {"aweme_id": work_id, "comment_id": comment_id, "count": str(int(count))}
        if cursor:
            params["cursor"] = cursor
        data = self._get(f"/api/v1/{self._platform}/video/comments/replies", params)
        return self._page_of_comments(data, work_id, parent_fallback=comment_id)

    def fetch_hot_board(self) -> HotBoard:
        self._require(CAP_HOT_BOARD)
        data = self._get(f"/api/v1/{self._platform}/trending", {})
        items, _, _ = self._items_of(data, "hot_board")
        mapped: list[HotItem] = []
        for raw in items:
            if not isinstance(raw, Mapping):
                continue
            word = as_str(raw.get("word"))
            if not word:
                continue
            mapped.append(
                HotItem(
                    word=word,
                    web_url=as_str(raw.get("web_url")),
                    rank=as_int(raw.get("rank")),
                    hot_value=as_int(raw.get("hot_value")),
                    content_count=as_int(raw.get("content_count")),
                    cover_url=as_str(raw.get("cover")),
                    platform=as_str(raw.get("platform")) or self._platform,
                )
            )
        return HotBoard(platform=self._platform, board="trending", items=mapped)
