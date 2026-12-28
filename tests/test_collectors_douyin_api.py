"""DouyinAPIBackend（候选 A）映射与错误处理测试（T1-F2），基于本机假采集器，不访问外网。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.collectors import (
    CAP_COMMENTS,
    CAP_PROFILE,
    CapabilityNotConfiguredError,
    CollectorConfigError,
    CollectorRequestError,
    CollectorResponseError,
    CollectorTimeoutError,
    DouyinAPIBackend,
)
from app.collectors.models import AccountProfile, CommentItem, HotBoard, Page, WorkBrief, WorkDetail
from tests.collector_fakes import FakeCollectorServer, douyin_envelope, douyin_error

SEC_UID = "MS4wLjABAAAA_test_sec_uid"


def _work_item(**overrides):
    item = {
        "content_id": "7723527942646680874",
        "platform": "douyin",
        "kind": "video",
        "title": "测试标题",
        "description": "测试文案",
        "tags": ["标签A", "标签B", None, ""],
        "duration_ms": 41234,
        "created_at": "2026-12-26T09:40:34Z",
        "web_url": "https://www.douyin.com/video/7723527942646680874",
        "author": {"uid": "author_uid_1", "nickname": "测试作者"},
        "media": {
            "covers": [
                {"url": "https://cdn.example/square.jpg", "width": 720, "height": 720},
                {"url": "https://cdn.example/landscape.jpg", "width": 640, "height": 360},
            ],
            "video": {"url": "https://v.example/stream.mp4"},
        },
        "music": {"title": "测试音乐", "author": "音乐作者"},
        "stats": {
            "digg_count": 123,
            "comment_count": 9,
            "share_count": 2,
            "collect_count": 5,
            "play_count": None,
        },
    }
    item.update(overrides)
    return item


def _comment_item(comment_id="c_1", parent_id=None, **overrides):
    item = {
        "comment_id": comment_id,
        "content_id": "7723527942646680874",
        "text": "求教程！",
        "author": {
            "uid": "author_uid_1",
            "sec_uid": "author_uid_1",
            "nickname": "评论者甲",
            "avatar": {"url": "https://cdn.example/avatar.jpg"},
        },
        "digg_count": 13,
        "reply_count": 7,
        "parent_id": parent_id,
        "is_pinned": False,
        "is_author_liked": False,
        "created_at": "2026-12-26T09:40:34Z",
        "platform": "douyin",
    }
    item.update(overrides)
    return item


def _backend(base_url: str, **kwargs) -> DouyinAPIBackend:
    options = {
        "name": "douyin_api",
        "base_url": base_url,
        "api_key_env": "TEST_COLLECTOR_KEY",
        "wait_sec": 30,
    }
    options.update(kwargs)
    return DouyinAPIBackend(**options)


@pytest.fixture
def api_key(monkeypatch):
    monkeypatch.setenv("TEST_COLLECTOR_KEY", "dtk_test_key")
    return "dtk_test_key"


def test_profile_mapping_and_request(api_key):
    responders = {
        "/api/v1/douyin/user": lambda req: (
            200,
            douyin_envelope(
                {
                    "uid": SEC_UID,
                    "sec_uid": SEC_UID,
                    "nickname": "复古大教官",
                    "unique_id": "60187775014",
                    "signature": "情怀永恒",
                    "verified": False,
                    "avatar": {"url": "https://cdn.example/avatar.jpg"},
                    "web_url": f"https://www.douyin.com/user/{SEC_UID}",
                    "stats": {
                        "total_digg": 26281,
                        "follower_count": 68366,
                        "following_count": 0,
                        "content_count": 8,
                    },
                }
            ),
        )
    }
    with FakeCollectorServer(responders) as server:
        profile = _backend(server.base_url).fetch_profile(SEC_UID)
        recorded = server.requests[0]

    assert isinstance(profile, AccountProfile)
    assert profile.platform == "douyin"
    assert profile.sec_uid == SEC_UID
    assert profile.nickname == "复古大教官"
    assert profile.unique_id == "60187775014"
    assert profile.signature == "情怀永恒"
    assert profile.verified is False
    assert profile.avatar_url == "https://cdn.example/avatar.jpg"
    assert profile.follower_count == 68366
    assert profile.following_count == 0
    assert profile.total_likes == 26281
    assert profile.works_count == 8
    assert profile.web_url == f"https://www.douyin.com/user/{SEC_UID}"

    assert recorded.method == "GET"
    assert recorded.path == "/api/v1/douyin/user"
    assert recorded.query["sec_user_id"] == [SEC_UID]
    assert recorded.query["wait"] == ["30"]
    assert recorded.headers["authorization"] == "Bearer dtk_test_key"


def test_works_mapping_cover_choice_stats_and_pagination(api_key):
    portrait_only = {
        "content_id": "w_portrait",
        "media": {"covers": [{"url": "https://cdn.example/only_square.jpg", "width": 720, "height": 720}]},
    }
    responders = {
        "/api/v1/douyin/user/posts": lambda req: (
            200,
            douyin_envelope({"items": [_work_item(), portrait_only], "cursor": "20", "has_more": True}),
        )
    }
    with FakeCollectorServer(responders) as server:
        page = _backend(server.base_url).fetch_works(SEC_UID, count=20)

    assert isinstance(page, Page)
    assert isinstance(page.items[0], WorkBrief)
    assert isinstance(page.items[0], WorkDetail) is False
    first = page.items[0]
    assert first.work_id == "7723527942646680874"
    assert first.platform == "douyin"
    assert first.title == "测试标题"
    assert first.description == "测试文案"
    assert first.tags == ("标签A", "标签B")  # None/空串被过滤
    assert first.author_uid == "author_uid_1"
    assert first.author_nickname == "测试作者"
    assert first.cover_url == "https://cdn.example/landscape.jpg"  # 选横版封面
    assert first.duration_ms == 41234
    assert first.kind == "video"
    assert first.created_at == datetime(2026, 12, 26, 9, 40, 34, tzinfo=timezone.utc)
    assert first.stats.digg == 123 and first.stats.comment == 9 and first.stats.share == 2
    assert first.stats.collect == 5
    assert first.stats.play is None
    assert page.items[1].cover_url == "https://cdn.example/only_square.jpg"
    # 上游缺少 stats：保持 None（缺失不补 0），由写库层保留既有值/列默认值
    assert page.items[1].stats.digg is None and page.items[1].stats.comment is None
    assert page.items[1].stats.collect is None and page.items[1].stats.share is None
    assert page.items[1].stats.play is None
    assert page.items[1].tags == ()
    assert page.next_cursor == "20"
    assert page.has_more is True


def test_work_detail_extra_fields(api_key):
    responders = {"/api/v1/douyin/video": lambda req: (200, douyin_envelope(_work_item()))}
    with FakeCollectorServer(responders) as server:
        detail = _backend(server.base_url).fetch_work("7723527942646680874")
        recorded = server.requests[-1]

    assert isinstance(detail, WorkDetail)
    assert detail.work_id == "7723527942646680874"
    assert detail.music_title == "测试音乐"
    assert detail.music_author == "音乐作者"
    assert detail.media_url == "https://v.example/stream.mp4"
    assert recorded.query["aweme_id"] == ["7723527942646680874"]
    assert recorded.query["wait"] == ["30"]


def test_comments_and_replies_parent_fallback(api_key):
    replies_item = _comment_item(comment_id="c_1_r1", parent_id=None, text="回复内容")
    responders = {
        "/api/v1/douyin/video/comments": lambda req: (
            200,
            douyin_envelope({"items": [_comment_item()], "cursor": "20", "has_more": True}),
        ),
        "/api/v1/douyin/video/comments/replies": lambda req: (
            200,
            douyin_envelope({"items": [replies_item], "cursor": None, "has_more": False}),
        ),
    }
    with FakeCollectorServer(responders) as server:
        backend = _backend(server.base_url)
        comments = backend.fetch_comments("w1", count=50)
        replies = backend.fetch_comment_replies("w1", "c_1", count=20)

    assert isinstance(comments.items[0], CommentItem)
    top = comments.items[0]
    assert top.comment_id == "c_1" and top.work_id == "7723527942646680874"
    assert top.parent_id is None
    assert top.author_name == "评论者甲"
    assert top.author_sec_uid == "author_uid_1"
    assert top.author_avatar_url == "https://cdn.example/avatar.jpg"
    assert top.digg_count == 13 and top.reply_count == 7
    assert top.is_pinned is False and top.is_author_liked is False
    assert comments.next_cursor == "20" and comments.has_more is True

    # 上游回复未带 parent_id 时，Adapter 用请求参数 comment_id 回填
    assert replies.items[0].parent_id == "c_1"
    assert replies.items[0].comment_id == "c_1_r1"
    assert replies.items[0].text == "回复内容"


def test_hot_board_mapping_with_nullable_fields(api_key):
    raw = {
        "items": [
            {
                "rank": None,
                "word": "热词一",
                "cover": None,
                "web_url": "https://www.douyin.com/hot/1",
                "platform": "douyin",
                "hot_value": None,
                "content_count": None,
            },
            {
                "rank": 2,
                "word": "热词二",
                "web_url": "https://www.douyin.com/hot/2",
                "hot_value": 12345,
                "content_count": 60,
                "platform": "douyin",
            },
            {"word": ""},
            "not-a-dict",
        ]
    }
    responders = {"/api/v1/douyin/trending": lambda req: (200, douyin_envelope(raw))}
    with FakeCollectorServer(responders) as server:
        board = _backend(server.base_url).fetch_hot_board()

    assert isinstance(board, HotBoard)
    assert board.board == "trending" and board.platform == "douyin"
    assert [item.word for item in board.items] == ["热词一", "热词二"]
    assert board.items[0].rank is None and board.items[0].hot_value is None
    assert board.items[1].rank == 2 and board.items[1].hot_value == 12345
    assert board.items[1].content_count == 60


def test_risk_control_error_maps_retryable_and_retry_after(api_key):
    responders = {
        "/api/v1/douyin/trending": lambda req: (
            502,
            douyin_error("UPSTREAM_RISK_CONTROL", "flagged as automated traffic", retryable=True, retry_after=60),
        )
    }
    with FakeCollectorServer(responders) as server:
        with pytest.raises(CollectorRequestError) as excinfo:
            _backend(server.base_url).fetch_hot_board()

    err = excinfo.value
    assert err.code == "UPSTREAM_RISK_CONTROL"
    assert err.status == 502
    assert err.retryable is True
    assert err.retry_after == 60
    assert "automated traffic" in err.message


def test_invalid_param_is_not_retryable(api_key):
    responders = {
        "/api/v1/douyin/user": lambda req: (
            400,
            douyin_error("INVALID_PARAM", "invalid wait", retryable=False),
        )
    }
    with FakeCollectorServer(responders) as server:
        with pytest.raises(CollectorRequestError) as excinfo:
            _backend(server.base_url).fetch_profile(SEC_UID)
    err = excinfo.value
    assert err.code == "INVALID_PARAM" and err.status == 400 and err.retryable is False


def test_async_202_raises_timeout_with_task_id(api_key):
    responders = {
        "/api/v1/douyin/trending": lambda req: (
            202,
            {"success": True, "data": {"task_id": "task-123", "state": "running"}, "error": None, "meta": {}},
        )
    }
    with FakeCollectorServer(responders) as server:
        with pytest.raises(CollectorTimeoutError) as excinfo:
            _backend(server.base_url).fetch_hot_board()
    err = excinfo.value
    assert err.code == "COLLECTOR_TIMEOUT"
    assert err.task_id == "task-123"
    assert err.retryable is True


def test_missing_api_key_raises_config_error_before_request(monkeypatch):
    monkeypatch.delenv("TEST_COLLECTOR_KEY", raising=False)
    with FakeCollectorServer({}) as server:
        with pytest.raises(CollectorConfigError) as excinfo:
            _backend(server.base_url).fetch_profile(SEC_UID)
        assert server.requests == []
    assert excinfo.value.code == "COLLECTOR_CONFIG_ERROR"


def test_unexpected_envelope_raises_response_error(api_key):
    responders = {"/api/v1/douyin/trending": lambda req: (200, {"unexpected": True})}
    with FakeCollectorServer(responders) as server:
        with pytest.raises(CollectorResponseError):
            _backend(server.base_url).fetch_hot_board()


def test_missing_content_id_raises_response_error(api_key):
    responders = {"/api/v1/douyin/user/posts": lambda req: (200, douyin_envelope({"items": [{"title": "缺 id"}], "cursor": None, "has_more": False}))}
    with FakeCollectorServer(responders) as server:
        with pytest.raises(CollectorResponseError):
            _backend(server.base_url).fetch_works(SEC_UID)


def test_undeclared_capability_raises_before_network(api_key):
    backend = _backend("http://127.0.0.1:1", capabilities=[CAP_PROFILE])
    with pytest.raises(CapabilityNotConfiguredError):
        backend.fetch_comments("w1")
    with pytest.raises(CapabilityNotConfiguredError):
        backend.fetch_works(SEC_UID)
    # 已声明能力可通过（这里不真正发请求，仅确认 requirements 校验不误伤）
    assert CAP_COMMENTS not in backend.capabilities()
