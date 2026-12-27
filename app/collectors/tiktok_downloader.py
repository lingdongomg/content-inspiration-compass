"""候选 B 后端：JoeanAmier/TikTokDownloader（DouK-Downloader）Web API（T1-F2）。

接口来自上游源码 `src/application/main_server.py`（clone commit c2028c7）：
- POST /douyin/comment  body {detail_id, cursor, count, pages, reply?...}
- POST /douyin/reply    body {detail_id, comment_id, cursor, count, pages}
- 可选请求头 `token`（上游 `is_valid_token()` 控制；默认无需令牌）
响应：DataResponse `{message, data, params, time}`；错误为 FastAPI `{detail}`。

注意：真实 B 实例尚未部署（T1-F1 结论：B 仅作为 `1.1.6` 二级回复候选），
以下字段映射按源码/抖音原始评论字段 best-effort 实现，待 `1.1.6` 实测核对后修正。
"""

from __future__ import annotations

import os
from typing import Any, Iterable, Mapping

from app.collectors.base import CAP_COMMENT_REPLIES, CAP_COMMENTS
from app.collectors.errors import (
    CapabilityNotConfiguredError,
    CollectorResponseError,
    error_from_response,
)
from app.collectors.http import HttpResponse, JsonHttpClient, UrllibJsonClient
from app.collectors.models import AccountProfile, CommentItem, HotBoard, Page, WorkBrief, WorkDetail
from app.collectors.values import as_int, as_str, first_mapping, parse_datetime

SUPPORTED_CAPABILITIES: frozenset[str] = frozenset({CAP_COMMENTS, CAP_COMMENT_REPLIES})


def _cursor_int(cursor: str | None) -> int:
    if cursor is None:
        return 0
    text = str(cursor).strip()
    return int(text) if text.isdigit() else 0


def _avatar_url(author: Mapping[str, Any]) -> str | None:
    for key in ("avatar",):
        value = author.get(key)
        if isinstance(value, str):
            url = as_str(value)
            if url:
                return url
        if isinstance(value, Mapping):
            url = as_str(value.get("url"))
            if url:
                return url
            urls = value.get("urls") or value.get("url_list")
            if isinstance(urls, list) and urls:
                first = as_str(urls[0])
                if first:
                    return first
    for key in ("avatar_thumb", "avatar_medium", "avatar_larger"):
        value = author.get(key)
        if isinstance(value, Mapping):
            urls = value.get("url_list")
            if isinstance(urls, list) and urls:
                first = as_str(urls[0])
                if first:
                    return first
            url = as_str(value.get("url"))
            if url:
                return url
    return None


class TikTokDownloaderBackend:
    """CollectorAdapter 的候选 B 实现（仅声明 comments / comment_replies 两项能力）。"""

    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        token_env: str | None = None,
        timeout_sec: float = 120.0,
        capabilities: Iterable[str] | None = None,
        http: JsonHttpClient | None = None,
    ) -> None:
        self.name = name
        self._base_url = base_url.rstrip("/")
        self._token_env = token_env or None
        self._timeout_sec = float(timeout_sec)
        self._capabilities = frozenset(SUPPORTED_CAPABILITIES if capabilities is None else capabilities)
        self._http: JsonHttpClient = http or UrllibJsonClient()

    def capabilities(self) -> frozenset[str]:
        return self._capabilities

    def _require(self, capability: str) -> None:
        if capability not in self._capabilities:
            raise CapabilityNotConfiguredError(
                f"collector backend '{self.name}' does not provide capability '{capability}'",
                details={"backend": self.name, "capability": capability},
            )

    def _unsupported(self, capability: str) -> Any:
        raise CapabilityNotConfiguredError(
            f"collector backend '{self.name}' does not implement '{capability}'",
            details={"backend": self.name, "capability": capability},
        )

    def _post(self, path: str, body: Mapping[str, Any]) -> Any:
        headers: dict[str, str] = {"Accept": "application/json"}
        if self._token_env:
            token = os.environ.get(self._token_env, "").strip()
            if token:
                headers["token"] = token
        response: HttpResponse = self._http.post(
            f"{self._base_url}{path}",
            headers=headers,
            json_body=body,
            timeout=self._timeout_sec,
        )
        if response.status == 200:
            if isinstance(response.body, Mapping) and "data" in response.body:
                return response.body["data"]
            raise CollectorResponseError(
                "unexpected tiktok_downloader response envelope",
                details={"status": response.status},
            )
        raise error_from_response(response.status, response.body)

    @staticmethod
    def _extract_items(data: Any) -> list[Mapping[str, Any]]:
        if data is None:
            return []
        if isinstance(data, list):
            return [item for item in data if isinstance(item, Mapping)]
        if isinstance(data, Mapping):
            for key in ("comments", "replies", "items", "list", "data"):
                value = data.get(key)
                if isinstance(value, list):
                    return [item for item in value if isinstance(item, Mapping)]
        raise CollectorResponseError("unexpected tiktok_downloader data shape (expected list of comments)")

    def _map_comment(self, item: Mapping[str, Any], work_id: str, parent_fallback: str | None) -> CommentItem:
        comment_id = as_str(item.get("cid")) or as_str(item.get("comment_id")) or as_str(item.get("reply_id"))
        if not comment_id:
            raise CollectorResponseError("tiktok_downloader comment item is missing cid/comment_id")
        author = first_mapping(item.get("user")) or first_mapping(item.get("author"))
        parent = as_str(item.get("reply_id")) or as_str(item.get("reply_to_reply_id")) or parent_fallback
        if parent in ("0", "none", "None"):
            parent = parent_fallback
        text = as_str(item.get("text")) or as_str(item.get("content")) or ""
        reply_count = as_int(item.get("reply_comment_total"))
        if reply_count is None:
            reply_count = as_int(item.get("reply_count")) or 0
        return CommentItem(
            platform=as_str(item.get("platform")) or "douyin",
            comment_id=comment_id,
            work_id=work_id,
            text=text,
            parent_id=parent,
            author_name=as_str(author.get("nickname")) or as_str(item.get("nickname")),
            author_sec_uid=as_str(author.get("sec_uid")) or as_str(author.get("uid")),
            author_avatar_url=_avatar_url(author),
            digg_count=as_int(item.get("digg_count")) or as_int(item.get("like_count")) or 0,
            reply_count=reply_count,
            is_pinned=bool(item.get("is_pinned")),
            is_author_liked=bool(item.get("is_author_liked")),
            created_at=parse_datetime(item.get("create_time")) or parse_datetime(item.get("created_at")),
        )

    # ------------------------------------------------------------------ 能力方法
    def fetch_comments(
        self,
        work_id: str,
        *,
        cursor: str | None = None,
        count: int = 50,
    ) -> Page[CommentItem]:
        self._require(CAP_COMMENTS)
        body = {
            "detail_id": work_id,
            "cursor": _cursor_int(cursor),
            "count": int(count),
            "pages": 1,
            "reply": False,
        }
        data = self._post("/douyin/comment", body)
        items = self._extract_items(data)
        mapped = [self._map_comment(item, work_id, parent_fallback=None) for item in items]
        return Page(items=mapped, next_cursor=None, has_more=False)

    def fetch_comment_replies(
        self,
        work_id: str,
        comment_id: str,
        *,
        cursor: str | None = None,
        count: int = 20,
    ) -> Page[CommentItem]:
        self._require(CAP_COMMENT_REPLIES)
        body = {
            "detail_id": work_id,
            "comment_id": comment_id,
            "cursor": _cursor_int(cursor),
            "count": int(count),
            "pages": 1,
        }
        data = self._post("/douyin/reply", body)
        items = self._extract_items(data)
        mapped = [self._map_comment(item, work_id, parent_fallback=comment_id) for item in items]
        return Page(items=mapped, next_cursor=None, has_more=False)

    def fetch_profile(self, sec_uid: str) -> AccountProfile:
        return self._unsupported("profile")

    def fetch_works(self, sec_uid: str, *, cursor: str | None = None, count: int = 20) -> Page[WorkBrief]:
        return self._unsupported("works")

    def fetch_work(self, work_id: str) -> WorkDetail:
        return self._unsupported("work_detail")

    def fetch_hot_board(self) -> HotBoard:
        return self._unsupported("hot_board")
