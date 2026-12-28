"""P1-F1 多平台适配测试：平台感知路由、快手/小红书网关适配与账号解析入库。"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

from app.accounts import service as accounts_service
from app.accounts.parsing import AccountInputError, parse_account_input
from app.collectors import (
    CAP_PROFILE,
    CapabilityNotConfiguredError,
    CollectorConfigError,
    CollectorRegistry,
    CollectionGatewayBackend,
)
from app.collectors.collection_gateway import CollectionGatewayBackend as GatewayCls
from app.collectors.douyin_api import DouyinAPIBackend
from app.collectors.http import HttpResponse
from app.config import Settings
from app.jobs import queue
from app.main import create_app

NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)


class FakeHttp:
    def __init__(self, routes: dict[str, tuple[int, object]]):
        self.routes = routes
        self.calls: list[dict] = []

    def get(self, url, *, params=None, headers=None, timeout=45.0):
        path = urlparse(url).path
        self.calls.append({"url": url, "path": path, "params": dict(params or {}), "headers": dict(headers or {}), "timeout": timeout})
        status, body = self.routes[path]
        return HttpResponse(status=status, body=body, text="")

    def post(self, url, *, params=None, headers=None, json_body=None, timeout=45.0):  # pragma: no cover - 协议占位
        raise AssertionError("collection gateway should not POST")


def _gateway(platform: str = "kuaishou", routes: dict | None = None) -> tuple[CollectionGatewayBackend, FakeHttp]:
    http = FakeHttp(routes or {})
    backend = GatewayCls(name=f"{platform}_gateway", base_url="http://gw.example", platform=platform, api_key_env=None, http=http)
    return backend, http


# --------------------------------------------------------------------------- registry routing


def _platform_config() -> dict:
    return {
        "backends": {
            "douyin": {"type": "douyin_api", "base_url": "http://127.0.0.1:8000", "capabilities": ["profile", "works"]},
            "ks": {"type": "collection_gateway", "base_url": "http://127.0.0.1:8010", "platform": "kuaishou", "api_key_env": None, "capabilities": ["profile", "works"]},
            "xhs": {"type": "collection_gateway", "base_url": "http://127.0.0.1:8011", "platform": "xiaohongshu", "api_key_env": None, "capabilities": ["profile"]},
        },
        "routing": {
            "profile": "douyin",
            "works": "douyin",
            "kuaishou:profile": "ks",
            "kuaishou:works": "ks",
            "xiaohongshu:profile": "xhs",
        },
    }


def test_registry_platform_routing_priority_and_fallback():
    registry = CollectorRegistry(_platform_config(), env={})
    ks = registry.backend_for(CAP_PROFILE, platform="kuaishou")
    assert isinstance(ks, GatewayCls) and ks._platform == "kuaishou"
    assert registry.backend_for(CAP_PROFILE) is registry.backend_for(CAP_PROFILE, platform="douyin")
    assert isinstance(registry.backend_for(CAP_PROFILE), DouyinAPIBackend)
    assert registry.backend_name_for("profile", platform="kuaishou") == "ks"
    # 未配置精细路由的平台回退默认能力路由
    assert registry.backend_name_for("works", platform="xiaohongshu") == "douyin"
    # 未配置的能力不回退到别的平台
    with pytest.raises(CapabilityNotConfiguredError):
        registry.backend_for("hot_board", platform="kuaishou")
    # 适配器缓存按后端名复用
    assert registry.backend_for("profile", platform="kuaishou") is ks


def test_registry_rejects_bad_platform_routing_keys():
    cfg = _platform_config()
    cfg["routing"]["kuaishou:not_a_cap"] = "ks"
    with pytest.raises(CollectorConfigError):
        CollectorRegistry(cfg)
    cfg = _platform_config()
    cfg["routing"][":profile"] = "ks"
    with pytest.raises(CollectorConfigError):
        CollectorRegistry(cfg)
    cfg = _platform_config()
    cfg["backends"]["ks"]["platform"] = "weibo"
    cfg["routing"]["weibo:profile"] = "ks"
    with pytest.raises(CollectorConfigError):
        CollectorRegistry(cfg)


def test_default_endpoints_file_has_multi_platform_routes():
    registry = CollectorRegistry.from_file(env={})
    assert registry.backend_name_for("profile") == "douyin_api"
    assert registry.backend_name_for("profile", platform="kuaishou") == "kuaishou_gateway"
    assert registry.backend_name_for("works", platform="xiaohongshu") == "xiaohongshu_gateway"
    assert registry.backend_name_for("comments", platform="kuaishou") == "kuaishou_gateway"


# --------------------------------------------------------------------------- gateway mapping


def test_gateway_xiaohongshu_profile_works_comments_hot():
    routes = {
        "/api/v1/xiaohongshu/user": (200, {"code": 200, "data": {
            "user_id": "64f0a1b2c3d4e5f60718293a", "nickname": "小红薯甲", "xhs_id": "xhs001",
            "desc": "分享家居好物", "fans": 12000, "following": 8, "liked_count": 90000, "note_count": 42,
            "avatar": {"url": "https://cdn.example/a.jpg"}, "web_url": "https://www.xiaohongshu.com/user/profile/64f0a1b2c3d4e5f60718293a",
        }}),
        "/api/v1/xiaohongshu/user/works": (200, {"success": True, "data": {"items": [{
            "note_id": "note_1", "title": "装修预算表", "desc": "附预算表", "type": "video",
            "cover": {"url": "https://cdn.example/c.jpg"}, "duration": 62,
            "create_time": 1798357493000, "liked_count": 321, "comments": 12, "collected_count": 44, "share": 5,
            "author": {"user_id": "u1", "nickname": "小红薯甲"},
        }], "cursor": "c2", "has_more": True}}),
        "/api/v1/xiaohongshu/work": (200, {"success": True, "data": {
            "note_id": "note_1", "title": "装修预算表", "media_url": "https://v.example/n.mp4",
            "stats": {"liked_count": 100, "comment_count": 3, "collected_count": 2, "share_count": 1, "play_count": 800},
        }}),
        "/api/v1/xiaohongshu/work/comments": (200, {"success": True, "data": {"items": [{
            "cid": "c_1", "content": "求预算表原文件", "like_count": 9, "sub_comment_count": 2,
            "nickname": "路人乙", "create_time": 1798357493,
        }], "cursor": None, "has_more": False}}),
        "/api/v1/xiaohongshu/hot": (200, {"success": True, "data": {"items": [
            {"title": "装修避坑", "heat": 12345, "rank": 1, "url": "https://www.xiaohongshu.com/search?q=装修避坑"},
        ]}}),
    }
    backend, http = _gateway("xiaohongshu", routes)

    profile = backend.fetch_profile("64f0a1b2c3d4e5f60718293a")
    assert profile.platform == "xiaohongshu" and profile.nickname == "小红薯甲"
    assert profile.unique_id == "xhs001" and profile.follower_count == 12000 and profile.total_likes == 90000 and profile.works_count == 42
    assert http.calls[0]["params"] == {"user_id": "64f0a1b2c3d4e5f60718293a"}

    works = backend.fetch_works("64f0a1b2c3d4e5f60718293a", count=10)
    assert works.has_more is True and works.next_cursor == "c2"
    item = works.items[0]
    assert item.work_id == "note_1" and item.platform == "xiaohongshu" and item.title == "装修预算表"
    assert item.duration_ms == 62000 and item.kind == "video" and item.cover_url == "https://cdn.example/c.jpg"
    assert item.stats.digg == 321 and item.stats.comment == 12 and item.stats.collect == 44 and item.stats.play is None

    detail = backend.fetch_work("note_1")
    assert detail.media_url == "https://v.example/n.mp4" and detail.stats.play == 800

    comments = backend.fetch_comments("note_1")
    c = comments.items[0]
    assert c.comment_id == "c_1" and c.text == "求预算表原文件" and c.digg_count == 9 and c.reply_count == 2
    assert c.author_name == "路人乙" and c.platform == "xiaohongshu"

    board = backend.fetch_hot_board()
    assert board.platform == "xiaohongshu" and board.items[0].word == "装修避坑" and board.items[0].hot_value == 12345


def test_gateway_kuaishou_profile_and_error_envelopes():
    backend, _http = _gateway("kuaishou", {
        "/api/v1/kuaishou/user": (200, {"success": True, "data": {
            "user_id": "3xabc123", "nickname": "快手甲", "follower_count": 500, "following_count": 3,
            "total_likes": 800, "works_count": 9,
        }}),
        "/api/v1/kuaishou/work": (200, {"success": False, "error": {"code": "UPSTREAM_RISK_CONTROL", "message": "risk", "retryable": True}}),
        "/api/v1/kuaishou/hot": (200, {"unexpected": True}),
        "/api/v1/kuaishou/work/comments": (500, {"detail": "upstream boom"}),
    })
    profile = backend.fetch_profile("3xabc123")
    assert profile.platform == "kuaishou" and profile.follower_count == 500 and profile.total_likes == 800
    from app.collectors.errors import CollectorRequestError, CollectorResponseError
    with pytest.raises(CollectorResponseError):
        backend.fetch_work("w1")
    with pytest.raises(CollectorResponseError):
        backend.fetch_hot_board()
    with pytest.raises(CollectorRequestError) as excinfo:
        backend.fetch_comments("w1")
    assert excinfo.value.status == 500 and excinfo.value.retryable is True


def test_gateway_capability_not_declared_and_missing_key():
    backend, _ = _gateway("kuaishou", {})
    limited = GatewayCls(name="ks_limited", base_url="http://gw", platform="kuaishou", api_key_env=None, capabilities=["profile"])
    with pytest.raises(CapabilityNotConfiguredError):
        limited.fetch_works("u1")
    keyed = GatewayCls(name="ks_keyed", base_url="http://gw", platform="kuaishou", api_key_env="MISSING_P1_KEY")
    with pytest.raises(CollectorConfigError):
        keyed.fetch_profile("u1")


def test_gateway_resolve_account_identity():
    backend, _ = _gateway("kuaishou", {
        "/api/v1/tools/parse-url": (200, {"success": True, "data": {"platform": "kuaishou", "resource": "user", "resource_id": "3xabc999"}}),
    })
    assert backend.resolve_account_identity("https://v.kuaishou.com/xyz") == "3xabc999"
    backend2, _ = _gateway("xiaohongshu", {
        "/api/v1/tools/parse-url": (200, {"success": True, "data": {"platform": "kuaishou", "resource": "user", "resource_id": "3xabc999"}}),
    })
    assert backend2.resolve_account_identity("https://v.kuaishou.com/xyz") is None


# --------------------------------------------------------------------------- parsing


def test_parse_kuaishou_and_xiaohongshu_inputs():
    ks = parse_account_input("看看这个快手主页 https://www.kuaishou.com/profile/3xabc123?tab=video 关注他")
    assert ks.platform == "kuaishou" and ks.sec_uid == "3xabc123" and ks.source_kind == "user_url"
    assert ks.platform_uid == "3xabc123"

    ks_short = parse_account_input("复制此消息打开快手 https://v.kuaishou.com/AbC123/，看TA作品")
    assert ks_short.platform == "kuaishou" and ks_short.source_kind == "resolve_url"
    assert ks_short.raw_url is not None and ks_short.raw_url.startswith("https://v.kuaishou.com/AbC123")

    xhs = parse_account_input("小红书分享：https://www.xiaohongshu.com/user/profile/64f0a1b2c3d4e5f60718293a?xsec_token=abc")
    assert xhs.platform == "xiaohongshu" and xhs.sec_uid == "64f0a1b2c3d4e5f60718293a" and xhs.source_kind == "user_url"

    xhs_short = parse_account_input("http://xhslink.com/a/bC12，复制本条信息")
    assert xhs_short.platform == "xiaohongshu" and xhs_short.source_kind == "resolve_url"

    no_scheme = parse_account_input("www.kuaishou.com/profile/3xdef456")
    assert no_scheme.platform == "kuaishou" and no_scheme.sec_uid == "3xdef456"

    with pytest.raises(AccountInputError):
        parse_account_input("https://example.com/user/64f0a1b2c3d4e5f60718293a")
    with pytest.raises(AccountInputError):
        parse_account_input("这是没有链接的一句普通描述 /profile/abc")


# --------------------------------------------------------------------------- integration


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def test_add_kuaishou_and_xiaohongshu_accounts_api_and_sync(conn, test_dsn):
    client = _client(test_dsn)
    resp = client.post("/api/accounts", json={"input": "https://www.kuaishou.com/profile/3xabc123", "role": "benchmark"})
    assert resp.status_code == 201, resp.text
    created = resp.json()
    assert created["created"] is True and created["resolved_sec_uid"] == "3xabc123"
    ks_account = created["account"]
    assert ks_account["platform"] == "kuaishou" and ks_account["sec_uid"] == "3xabc123"
    assert created["job_id"]

    resp2 = client.post("/api/accounts", json={"input": "https://www.xiaohongshu.com/user/profile/64f0a1b2c3d4e5f60718293a"})
    assert resp2.status_code == 201, resp2.text
    xhs_account = resp2.json()["account"]
    assert xhs_account["platform"] == "xiaohongshu" and xhs_account["sec_uid"] == "64f0a1b2c3d4e5f60718293a"

    # 幂等：同平台同 ID 不新增
    again = client.post("/api/accounts", json={"input": "https://www.kuaishou.com/profile/3xabc123"})
    assert again.status_code == 200 and again.json()["created"] is False
    assert conn.execute("SELECT count(*) FROM accounts WHERE platform = 'kuaishou'").fetchone()[0] == 1

    # 非法链接
    bad = client.post("/api/accounts", json={"input": "https://example.com/profile/abc"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "INVALID_ACCOUNT_INPUT"

    # 用快手网关假 HTTP 适配器执行 account_sync：资料与作品以 kuaishou 平台落库
    gateway, _http = _gateway("kuaishou", {
        "/api/v1/kuaishou/user": (200, {"success": True, "data": {
            "user_id": "3xabc123", "nickname": "快手家居甲", "follower_count": 2000, "works_count": 1,
        }}),
        "/api/v1/kuaishou/user/works": (200, {"success": True, "data": {"items": [{
            "video_id": "ks_v1", "title": "快手作品一", "cover_url": "https://cdn.example/k.jpg", "stats": {"like_count": 55, "comment_count": 4},
        }], "has_more": False}}),
    })
    job = queue.claim_next(conn, now=NOW)
    assert job is not None and job.target_id == ks_account["id"]
    result = accounts_service.run_account_sync(conn, job, adapter=gateway, now=NOW)
    assert result.adapter == "kuaishou_gateway"
    detail = accounts_service.get_account_detail(conn, ks_account["id"])
    assert detail["build_status"] == "ready" and detail["nickname"] == "快手家居甲"
    rows = conn.execute("SELECT platform, platform_work_id, digg FROM works WHERE account_id = %s", (ks_account["id"],)).fetchall()
    assert rows == [("kuaishou", "ks_v1", 55)]

    # 重新入队的账号同步会按账号 platform 路由：默认注册表 → kuaishou_gateway（不落回抖音后端）
    from app.collectors import get_registry
    registry = get_registry()
    assert registry.backend_name_for("profile", platform="kuaishou") == "kuaishou_gateway"
    assert get_registry().backend_for("works", platform="xiaohongshu")._platform == "xiaohongshu"