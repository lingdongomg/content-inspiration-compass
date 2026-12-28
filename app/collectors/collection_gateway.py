"""多平台采集网关适配器（P1-F1）：快手 / 小红书。

以可配置的 HTTP 采集网关统一访问 `kuaishou` / `xiaohongshu` 平台，把上游响应归一化为
`app.collectors.models` 中的统一 DTO，业务层无需感知平台字段差异。

端点约定（与候选 A 同形，便于复用同一套采集服务）：
- GET {base}/api/v1/{platform}/user?user_id=
- GET {base}/api/v1/{platform}/user/works?user_id=&cursor=&count=
- GET {base}/api/v1/{platform}/work?work_id=
- GET {base}/api/v1/{platform}/work/comments?work_id=&cursor=&count=
- GET {base}/api/v1/{platform}/work/comments/replies?work_id=&comment_id=&cursor=&count=
- GET {base}/api/v1/{platform}/hot
- GET {base}/api/v1/tools/parse-url?url=

响应信封兼容 `{success: true, data: ...}` 与 `{code: 200, data: ...}`；字段缺失保持 None（不补 0）。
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

SUPPORTED_PLATFORMS: tuple[str, ...] = ("kuaishou", "xiaohongshu")


def _first(*values: Any) -> Any:
    for value in values:
        if value is not None and value != "":
            return value
    return None


class CollectionGatewayBackend:
    """多平台采集网关适配器（CollectorAdapter 协议实现）。"""

    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        platform: str,
        api_key_env: str | None = "COLLECTOR_API_KEY",
        timeout_sec: float = 45.0,
        capabilities: Iterable[str] | None = None,
        http: JsonHttpClient | None = None,
    ) -> None:
        self.name = name
        self._base_url = base_url.rstrip("/")
        self._platform = platform
        self._api_key_env = api_key_env
        self._timeout_sec = float(timeout_sec)
        self._capabilities = frozenset(ALL_CAPABILITIES if capabilities is None else capabilities)
        self._http: JsonHttpClient = http or UrllibJsonClient()

    # ------------------------------------------------------------------ 基础
    def capabilities(self) -> frozenset[str]:
        return self._capabilities

    def _require(self, capability: str) -> None:
        if capability not in self._capabilities:
            raise CapabilityNotConfiguredError(
                f"collector backend '{self.name}' does not provide capability '{capability}'",
                details={"backend": self.name, "capability": capability, "platform": self._platform},
            )

    def _api_key(self) -> str | None:
        if not self._api_key_env:
            return None
        key = os.environ.get(self._api_key_env, "").strip()
        if not key:
            raise CollectorConfigError(
                f"collector API key is missing: set environment variable {self._api_key_env}",
                details={"env": self._api_key_env, "platform": self._platform},
            )
        return key

    def _get(self, path: str, params: Mapping[str, str]) -> Any:
        key = self._api_key()
        headers = {"Accept": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        response: HttpResponse = self._http.get(
            f"{self._base_url}{path}",
            params=dict(params),
            headers=headers,
            timeout=self._timeout_sec,
        )
        return self._unwrap(response)

    def _unwrap(self, response: HttpResponse) -> Any:
        status = response.status
        body = response.body
        if status == 200:
            if isinstance(body, Mapping):
                if body.get("success") is True and "data" in body:
                    return body["data"]
                if body.get("code") in (0, 200) and "data" in body:
                    return body["data"]
            raise CollectorResponseError(
                "unexpected collector response envelope",
                details={"status": status, "platform": self._platform},
            )
        if status == 202:
            task_id = None
            if isinstance(body, Mapping):
                data = body.get("data")
                if isinstance(data, Mapping) and data.get("task_id"):
                    task_id = str(data["task_id"])
            raise CollectorTimeoutError(
                "collector did not finish within the synchronous wait window (async task accepted)",
                task_id=task_id,
            )
        raise error_from_response(status, body)

    # ------------------------------------------------------------------ 映射
    def _avatar_url(self, raw: Any) -> str | None:
        if isinstance(raw, Mapping):
            return as_str(_first(raw.get("url"), raw.get("url_default"), raw.get("uri")))
        return as_str(raw)

    def _map_stats(self, item: Mapping[str, Any]) -> WorkStats:
        stats = first_mapping(_first(item.get("stats"), item.get("statistics"), item.get("stat")))
        source = stats if stats else item
        return WorkStats(
            digg=as_int(_first(source.get("digg_count"), source.get("like_count"), source.get("liked_count"), source.get("digg"))),
            comment=as_int(_first(source.get("comment_count"), source.get("comments"), source.get("comment"))),
            collect=as_int(_first(source.get("collect_count"), source.get("collected_count"), source.get("collect"), source.get("fav_count"))),
            share=as_int(_first(source.get("share_count"), source.get("share"), source.get("forward_count"))),
            play=as_int(_first(source.get("play_count"), source.get("view_count"), source.get("views"), source.get("play"))),
        )

    def _work_id(self, item: Mapping[str, Any]) -> str | None:
        return as_str(_first(item.get("work_id"), item.get("note_id"), item.get("video_id"), item.get("aweme_id"), item.get("content_id")))

    def _work_fields(self, item: Any) -> dict[str, Any]:
        if not isinstance(item, Mapping):
            raise CollectorResponseError("work item is not an object")
        work_id = self._work_id(item)
        if not work_id:
            raise CollectorResponseError("work item is missing work_id")
        author = first_mapping(item.get("author"))
        raw_tags = item.get("tags") or item.get("hashtags")
        tags: tuple[str, ...] = ()
        if isinstance(raw_tags, list):
            tags = tuple(tag for tag in (as_str(t) for t in raw_tags) if tag)
        cover = _first(
            item.get("cover_url"),
            item.get("cover"),
            first_mapping(item.get("media")).get("cover"),
        )
        cover_url = as_str(cover.get("url")) if isinstance(cover, Mapping) else as_str(cover)
        if cover_url is None and isinstance(item.get("covers"), list) and item["covers"]:
            first_cover = item["covers"][0]
            cover_url = as_str(first_cover.get("url")) if isinstance(first_cover, Mapping) else as_str(first_cover)
        duration_ms = as_int(item.get("duration_ms"))
        if duration_ms is None:
            duration_sec = as_int(_first(item.get("duration_sec"), item.get("duration")))
            if duration_sec is not None:
                duration_ms = duration_sec * 1000
        kind = as_str(item.get("kind")) or as_str(item.get("type"))
        return {
            "platform": self._platform,
            "work_id": work_id,
            "author_uid": as_str(_first(author.get("uid"), author.get("user_id"), author.get("sec_uid"), item.get("author_id"))),
            "author_nickname": as_str(_first(author.get("nickname"), author.get("name"), item.get("author_name"))),
            "title": as_str(_first(item.get("title"), item.get("desc"), item.get("description"))),
            "description": as_str(_first(item.get("description"), item.get("desc"), item.get("content"))),
            "tags": tags,
            "duration_ms": duration_ms,
            "cover_url": cover_url,
            "web_url": as_str(_first(item.get("web_url"), item.get("share_url"), item.get("url"))),
            "created_at": parse_datetime(_first(item.get("created_at"), item.get("publish_time"), item.get("create_time"))),
            "kind": kind,
            "stats": self._map_stats(item),
        }

    def _map_work_detail(self, item: Any) -> WorkDetail:
        fields = self._work_fields(item)
        media = first_mapping(item.get("media"))
        video = first_mapping(media.get("video"))
        music = first_mapping(item.get("music"))
        return WorkDetail(
            **fields,
            music_title=as_str(music.get("title")),
            music_author=as_str(music.get("author")),
            media_url=as_str(_first(video.get("url"), item.get("media_url"), item.get("video_url"))),
        )

    def _map_comment(self, item: Any, work_id: str, parent_fallback: str | None = None) -> CommentItem:
        if not isinstance(item, Mapping):
            raise CollectorResponseError("comment item is not an object")
        comment_id = as_str(_first(item.get("comment_id"), item.get("cid")))
        if not comment_id:
            raise CollectorResponseError("comment item is missing comment_id")
        author = first_mapping(item.get("author"))
        author_name = as_str(_first(author.get("nickname"), author.get("name"), item.get("nickname"), item.get("author_name")))
        return CommentItem(
            platform=self._platform,
            comment_id=comment_id,
            work_id=as_str(_first(item.get("work_id"), item.get("note_id"), item.get("video_id"))) or work_id,
            text=as_str(_first(item.get("text"), item.get("content"))) or "",
            parent_id=as_str(_first(item.get("parent_id"), item.get("parent_comment_id"))) or parent_fallback,
            author_name=author_name,
            author_sec_uid=as_str(_first(author.get("uid"), author.get("user_id"), item.get("user_id"))),
            author_avatar_url=self._avatar_url(_first(author.get("avatar"), item.get("avatar"))),
            digg_count=as_int(_first(item.get("digg_count"), item.get("like_count"), item.get("liked_count"))) or 0,
            reply_count=as_int(_first(item.get("reply_count"), item.get("sub_comment_count"), item.get("comment_count"))) or 0,
            is_pinned=bool(item.get("is_pinned")),
            is_author_liked=bool(item.get("is_author_liked")),
            created_at=parse_datetime(_first(item.get("created_at"), item.get("create_time"), item.get("time"))),
        )

    @staticmethod
    def _items_of(data: Any, what: str) -> tuple[list[Any], str | None, bool]:
        if not isinstance(data, Mapping):
            raise CollectorResponseError(f"{what} response is not an object")
        items = data.get("items")
        if not isinstance(items, list):
            raise CollectorResponseError(f"{what} response is missing items list")
        return items, as_str(data.get("cursor")), bool(data.get("has_more"))

    # ------------------------------------------------------------------ 非协议辅助
    def resolve_account_identity(self, raw_input: str) -> str | None:
        """用网关的 parse-url 端点从短链/分享文案解析平台账号 ID。"""
        data = self._get("/api/v1/tools/parse-url", {"url": raw_input})
        if not isinstance(data, Mapping):
            return None
        platform = str(data.get("platform") or "").lower()
        resource = str(data.get("resource") or "").lower()
        if platform != self._platform or resource not in ("user", "profile"):
            return None
        return as_str(_first(data.get("resource_id"), data.get("user_id"), data.get("handle")))

    # ------------------------------------------------------------------ 能力方法
    def fetch_profile(self, user_id: str) -> AccountProfile:
        self._require(CAP_PROFILE)
        data = self._get(f"/api/v1/{self._platform}/user", {"user_id": user_id})
        if not isinstance(data, Mapping):
            raise CollectorResponseError("profile response is not an object")
        stats = first_mapping(_first(data.get("stats"), data.get("statistics")))
        source = stats if stats else data
        return AccountProfile(
            platform=self._platform,
            sec_uid=as_str(_first(data.get("user_id"), data.get("uid"), data.get("sec_uid"))) or user_id,
            nickname=as_str(_first(data.get("nickname"), data.get("name"))) or "",
            unique_id=as_str(_first(data.get("unique_id"), data.get("xhs_id"), data.get("kuaishou_id"), data.get("red_id"))),
            signature=as_str(_first(data.get("signature"), data.get("desc"), data.get("bio"))),
            verified=bool(data.get("verified")),
            avatar_url=self._avatar_url(_first(data.get("avatar"), data.get("avatar_url"))),
            follower_count=as_int(_first(source.get("follower_count"), source.get("followers"), source.get("fans"), data.get("fans"))),
            following_count=as_int(_first(source.get("following_count"), source.get("following"), source.get("follows"))),
            total_likes=as_int(_first(source.get("total_likes"), source.get("liked_count"), source.get("like_count"), source.get("likes"))),
            works_count=as_int(_first(source.get("works_count"), source.get("note_count"), source.get("video_count"), source.get("works"))),
            web_url=as_str(data.get("web_url")),
        )

    def fetch_works(self, user_id: str, *, cursor: str | None = None, count: int = 20) -> Page[WorkBrief]:
        self._require(CAP_WORKS)
        params: dict[str, str] = {"user_id": user_id, "count": str(int(count))}
        if cursor:
            params["cursor"] = cursor
        data = self._get(f"/api/v1/{self._platform}/user/works", params)
        items, next_cursor, has_more = self._items_of(data, "works")
        mapped = [WorkBrief(**self._work_fields(item)) for item in items if isinstance(item, Mapping)]
        return Page(items=mapped, next_cursor=next_cursor, has_more=has_more)

    def fetch_work(self, work_id: str) -> WorkDetail:
        self._require(CAP_WORK_DETAIL)
        data = self._get(f"/api/v1/{self._platform}/work", {"work_id": work_id})
        return self._map_work_detail(data)

    def fetch_comments(self, work_id: str, *, cursor: str | None = None, count: int = 50) -> Page[CommentItem]:
        self._require(CAP_COMMENTS)
        params: dict[str, str] = {"work_id": work_id, "count": str(int(count))}
        if cursor:
            params["cursor"] = cursor
        data = self._get(f"/api/v1/{self._platform}/work/comments", params)
        items, next_cursor, has_more = self._items_of(data, "comments")
        mapped = [self._map_comment(item, work_id) for item in items if isinstance(item, Mapping)]
        return Page(items=mapped, next_cursor=next_cursor, has_more=has_more)

    def fetch_comment_replies(
        self,
        work_id: str,
        comment_id: str,
        *,
        cursor: str | None = None,
        count: int = 20,
    ) -> Page[CommentItem]:
        self._require(CAP_COMMENT_REPLIES)
        params: dict[str, str] = {"work_id": work_id, "comment_id": comment_id, "count": str(int(count))}
        if cursor:
            params["cursor"] = cursor
        data = self._get(f"/api/v1/{self._platform}/work/comments/replies", params)
        items, next_cursor, has_more = self._items_of(data, "comment_replies")
        mapped = [self._map_comment(item, work_id, parent_fallback=comment_id) for item in items if isinstance(item, Mapping)]
        return Page(items=mapped, next_cursor=next_cursor, has_more=has_more)

    def fetch_hot_board(self) -> HotBoard:
        self._require(CAP_HOT_BOARD)
        data = self._get(f"/api/v1/{self._platform}/hot", {})
        items, _, _ = self._items_of(data, "hot_board")
        mapped: list[HotItem] = []
        for raw in items:
            if not isinstance(raw, Mapping):
                continue
            word = as_str(_first(raw.get("word"), raw.get("title"), raw.get("name")))
            if not word:
                continue
            mapped.append(
                HotItem(
                    word=word,
                    web_url=as_str(_first(raw.get("web_url"), raw.get("url"))),
                    rank=as_int(raw.get("rank")),
                    hot_value=as_int(_first(raw.get("hot_value"), raw.get("heat"), raw.get("hotness"))),
                    content_count=as_int(raw.get("content_count")),
                    cover_url=as_str(_first(raw.get("cover_url"), raw.get("cover"))),
                    platform=self._platform,
                )
            )
        return HotBoard(platform=self._platform, board="hot", items=mapped)


__all__ = ["SUPPORTED_PLATFORMS", "CollectionGatewayBackend"]