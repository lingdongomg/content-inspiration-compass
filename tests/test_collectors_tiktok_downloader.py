"""TikTokDownloaderBackend（候选 B）请求体、映射与错误测试（T1-F2），基于本机假采集器。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.collectors import (
    CAP_COMMENT_REPLIES,
    CapabilityNotConfiguredError,
    CollectorRequestError,
    CollectorResponseError,
    TikTokDownloaderBackend,
)
from tests.collector_fakes import FakeCollectorServer


def _raw_comment(cid: str = "c_100", *, reply_id: str = "0", **overrides):
    item = {
        "cid": cid,
        "text": "求链接！",
        "digg_count": 10,
        "reply_comment_total": 3,
        "create_time": 1798357493,
        "reply_id": reply_id,
        "reply_to_reply_id": "0",
        "user": {
            "uid": "u1",
            "sec_uid": "MS4w_u1",
            "nickname": "用户甲",
            "avatar_thumb": {"url_list": ["https://cdn.example/a.jpg"]},
        },
    }
    item.update(overrides)
    return item


def _backend(base_url: str, **kwargs) -> TikTokDownloaderBackend:
    options = {"name": "tiktok_downloader", "base_url": base_url, "timeout_sec": 30}
    options.update(kwargs)
    return TikTokDownloaderBackend(**options)


def test_comments_post_body_and_raw_field_mapping():
    responders = {
        "/douyin/comment": lambda req: (
            200,
            {"message": "success", "data": [_raw_comment()], "params": None, "time": "2026-12-27 18:00:00"},
        )
    }
    with FakeCollectorServer(responders) as server:
        page = _backend(server.base_url).fetch_comments("w_1", cursor="2", count=50)
        recorded = server.requests[-1]

    assert recorded.method == "POST"
    assert recorded.path == "/douyin/comment"
    assert recorded.body == {"detail_id": "w_1", "cursor": 2, "count": 50, "pages": 1, "reply": False}
    assert "token" not in recorded.headers

    assert len(page.items) == 1
    item = page.items[0]
    assert item.comment_id == "c_100"
    assert item.work_id == "w_1"
    assert item.text == "求链接！"
    assert item.parent_id is None  # reply_id="0" 不当作父评论
    assert item.author_name == "用户甲"
    assert item.author_sec_uid == "MS4w_u1"
    assert item.author_avatar_url == "https://cdn.example/a.jpg"
    assert item.digg_count == 10
    assert item.reply_count == 3
    assert item.created_at == datetime.fromtimestamp(1798357493, tz=timezone.utc)
    assert page.next_cursor is None and page.has_more is False


def test_reply_body_parent_fallback_and_dict_shape():
    replies = [_raw_comment("r_200", reply_id="0"), _raw_comment("r_201", reply_id="c_100")]
    responders = {"/douyin/reply": lambda req: (200, {"message": "success", "data": {"comments": replies}, "params": None})}
    with FakeCollectorServer(responders) as server:
        page = _backend(server.base_url).fetch_comment_replies("w_1", "c_100", cursor=None, count=20)
        recorded = server.requests[-1]

    assert recorded.path == "/douyin/reply"
    assert recorded.body == {"detail_id": "w_1", "comment_id": "c_100", "cursor": 0, "count": 20, "pages": 1}
    assert [item.comment_id for item in page.items] == ["r_200", "r_201"]
    assert page.items[0].parent_id == "c_100"  # reply_id 为 0 时回落到请求的 comment_id
    assert page.items[1].parent_id == "c_100"


def test_optional_token_header(monkeypatch):
    monkeypatch.setenv("TEST_TD_TOKEN", "td-secret")
    responders = {"/douyin/comment": lambda req: (200, {"message": "ok", "data": [], "params": None})}
    with FakeCollectorServer(responders) as server:
        page = _backend(server.base_url, token_env="TEST_TD_TOKEN").fetch_comments("w_1")
        recorded = server.requests[-1]
    assert recorded.headers["token"] == "td-secret"
    assert page.items == []


def test_http_error_detail_becomes_request_error():
    responders = {"/douyin/comment": lambda req: (404, {"detail": "资源不存在"})}
    with FakeCollectorServer(responders) as server:
        with pytest.raises(CollectorRequestError) as excinfo:
            _backend(server.base_url).fetch_comments("w_1")
    err = excinfo.value
    assert err.status == 404
    assert err.code == "COLLECTOR_REQUEST_ERROR"
    assert err.message == "资源不存在"
    assert err.retryable is False


def test_unexpected_data_shape_raises_response_error():
    responders = {"/douyin/comment": lambda req: (200, {"message": "ok", "data": "not-a-list", "params": None})}
    with FakeCollectorServer(responders) as server:
        with pytest.raises(CollectorResponseError):
            _backend(server.base_url).fetch_comments("w_1")


def test_unsupported_capabilities_raise():
    backend = _backend("http://127.0.0.1:1")
    for call in (
        lambda: backend.fetch_profile("sec"),
        lambda: backend.fetch_works("sec"),
        lambda: backend.fetch_work("w"),
        lambda: backend.fetch_hot_board(),
    ):
        with pytest.raises(CapabilityNotConfiguredError):
            call()


def test_reply_requires_declared_capability():
    backend = _backend("http://127.0.0.1:1", capabilities=["comments"])
    with pytest.raises(CapabilityNotConfiguredError):
        backend.fetch_comment_replies("w", "c")
    assert backend.capabilities() == frozenset({"comments"})
