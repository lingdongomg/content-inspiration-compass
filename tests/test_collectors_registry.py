"""CollectorRegistry 路由、配置校验与环境变量展开测试（T1-F2）。"""

from __future__ import annotations

import json

import pytest

from app.collectors import (
    CapabilityNotConfiguredError,
    CollectorConfigError,
    CollectorRegistry,
    DouyinAPIBackend,
    TikTokDownloaderBackend,
    expand_env_placeholders,
)
from app.collectors.models import CommentItem, WorkBrief
from tests.collector_fakes import FakeCollectorServer, douyin_envelope


def _douyin_responders():
    return {
        "/api/v1/douyin/user/posts": lambda req: (
            200,
            douyin_envelope(
                {
                    "items": [{"content_id": "w_from_a", "media": {"covers": []}, "stats": {"digg_count": 7}}],
                    "cursor": None,
                    "has_more": False,
                }
            ),
        ),
        "/api/v1/douyin/trending": lambda req: (
            200,
            douyin_envelope({"items": [{"word": "A 侧热词", "web_url": "https://www.douyin.com/hot/9"}]}),
        ),
    }


def _td_responders():
    return {
        "/douyin/comment": lambda req: (
            200,
            {
                "message": "success",
                "data": [
                    {
                        "cid": "c_from_b",
                        "text": "B 侧采集到的评论",
                        "digg_count": 5,
                        "reply_comment_total": 1,
                        "create_time": 1798357493,
                        "user": {"sec_uid": "u_b", "nickname": "用户乙"},
                    }
                ],
                "params": None,
            },
        )
    }


def test_capability_routing_sends_works_to_a_and_comments_to_b(monkeypatch):
    monkeypatch.setenv("TEST_COLLECTOR_KEY", "dtk_route_key")
    with FakeCollectorServer(_douyin_responders()) as server_a, FakeCollectorServer(_td_responders()) as server_b:
        config = {
            "backends": {
                "a": {
                    "type": "douyin_api",
                    "base_url": server_a.base_url,
                    "api_key_env": "TEST_COLLECTOR_KEY",
                    "wait_sec": 30,
                    "capabilities": ["profile", "works", "work_detail", "hot_board"],
                },
                "b": {
                    "type": "tiktok_downloader",
                    "base_url": server_b.base_url,
                    "capabilities": ["comments", "comment_replies"],
                },
            },
            "routing": {
                "profile": "a",
                "works": "a",
                "work_detail": "a",
                "hot_board": "a",
                "comments": "b",
                "comment_replies": "b",
            },
        }
        registry = CollectorRegistry(config, env={"TEST_COLLECTOR_KEY": "dtk_route_key"})
        assert registry.routing()["works"] == "a"
        assert registry.backend_name_for("comments") == "b"

        works = registry.backend_for("works").fetch_works("sec_x")
        assert isinstance(registry.backend_for("profile"), DouyinAPIBackend)
        assert registry.backend_for("works") is registry.backend_for("profile")  # 适配器缓存

        comments = registry.backend_for("comments").fetch_comments("w_1")
        assert isinstance(registry.backend_for("comments"), TikTokDownloaderBackend)
        assert registry.backend_for("comment_replies") is registry.backend_for("comments")

        assert isinstance(works.items[0], WorkBrief) and works.items[0].work_id == "w_from_a"
        assert isinstance(comments.items[0], CommentItem) and comments.items[0].comment_id == "c_from_b"

        # 请求确实打到对应后端
        assert server_a.paths() == ["/api/v1/douyin/user/posts"]
        assert server_a.requests[0].headers["authorization"] == "Bearer dtk_route_key"
        assert server_b.paths() == ["/douyin/comment"]
        assert server_b.requests[0].body["detail_id"] == "w_1"
        assert server_a.paths().count("/douyin/comment") == 0

        # 热榜走 A；且未被 routed 的能力由 routing 控制
        board = registry.backend_for("hot_board").fetch_hot_board()
        assert board.items[0].word == "A 侧热词"


def test_default_endpoints_file_is_valid_and_routes_replies_to_candidate_a():
    registry = CollectorRegistry.from_file(env={})
    routing = registry.routing()
    assert routing["profile"] == routing["works"] == routing["work_detail"] == "douyin_api"
    assert routing["comments"] == routing["hot_board"] == "douyin_api"
    # 1.1.6：默认将二级回复路由到候选 A，手动补采任务可单独重试；端点不可用时仍自动降级标注缺口
    assert routing["comment_replies"] == "douyin_api"
    replies = registry.backend_for("comment_replies")
    assert isinstance(replies, DouyinAPIBackend)
    assert "comment_replies" in replies.capabilities()
    assert registry.backend_for("comment_replies") is registry.backend_for("comments")

    # B 已定义但默认不参与任何路由；可显式取用（用于 1.1.6 验证或改路由替换候选 A）
    td = registry.adapter("tiktok_downloader")
    assert isinstance(td, TikTokDownloaderBackend)
    assert td.capabilities() == frozenset({"comments", "comment_replies"})

    a = registry.backend_for("hot_board")
    assert isinstance(a, DouyinAPIBackend)
    assert a._base_url == "http://host.docker.internal:8000"  # 默认值展开


def test_env_expansion_for_base_url():
    registry = CollectorRegistry.from_file(env={"COLLECTOR_BASE_URL": "http://127.0.0.1:9999"})
    adapter = registry.backend_for("profile")
    assert isinstance(adapter, DouyinAPIBackend)
    assert adapter._base_url == "http://127.0.0.1:9999"


def test_expand_env_placeholders_rules():
    env = {"HOST_URL": "http://collector:8000", "EMPTY": ""}
    assert expand_env_placeholders("${HOST_URL}/api", env) == "http://collector:8000/api"
    assert expand_env_placeholders("${MISSING:-http://fallback:1}", env) == "http://fallback:1"
    assert expand_env_placeholders("${EMPTY:-http://fallback:2}", env) == "http://fallback:2"
    assert expand_env_placeholders("${EMPTY:-}", env) == ""
    with pytest.raises(CollectorConfigError) as excinfo:
        expand_env_placeholders("${MISSING}/api", env)
    assert "MISSING" in str(excinfo.value)


def test_missing_env_placeholder_raises_config_error_when_building_backend():
    config = {
        "backends": {
            "a": {
                "type": "douyin_api",
                "base_url": "${MISSING_COLLECTOR_URL}",
                "capabilities": ["profile"],
            }
        },
        "routing": {"profile": "a"},
    }
    registry = CollectorRegistry(config, env={})  # 构造阶段不展开，不报错
    with pytest.raises(CollectorConfigError):
        registry.backend_for("profile")


def _base_config():
    return {
        "backends": {
            "a": {
                "type": "douyin_api",
                "base_url": "http://127.0.0.1:1",
                "capabilities": ["profile", "works"],
            },
            "b": {
                "type": "tiktok_downloader",
                "base_url": "http://127.0.0.1:2",
                "capabilities": ["comments", "comment_replies"],
            },
        },
        "routing": {"profile": "a", "comments": "b"},
    }


def test_validation_rejects_missing_or_bad_backends():
    with pytest.raises(CollectorConfigError):
        CollectorRegistry({})
    with pytest.raises(CollectorConfigError):
        CollectorRegistry({"backends": {}})
    with pytest.raises(CollectorConfigError):
        CollectorRegistry({"backends": {"a": {"type": "unknown_backend", "capabilities": []}}})
    with pytest.raises(CollectorConfigError):
        CollectorRegistry({"backends": {"a": "not-an-object"}})


def test_validation_rejects_bad_routing():
    cfg = _base_config()
    cfg["routing"] = {"profile": "ghost"}
    with pytest.raises(CollectorConfigError) as excinfo:
        CollectorRegistry(cfg)
    assert "ghost" in str(excinfo.value)

    cfg = _base_config()
    cfg["routing"] = {"works": "b"}  # b 未声明 works
    with pytest.raises(CollectorConfigError):
        CollectorRegistry(cfg)

    cfg = _base_config()
    cfg["routing"] = {"not_a_capability": "a"}
    with pytest.raises(CollectorConfigError):
        CollectorRegistry(cfg)


def test_validation_rejects_unsupported_capabilities_per_backend_type():
    cfg = _base_config()
    cfg["backends"]["b"]["capabilities"] = ["profile", "comments"]  # B 不支持 profile
    with pytest.raises(CollectorConfigError) as excinfo:
        CollectorRegistry(cfg)
    assert "profile" in str(excinfo.value)

    cfg = _base_config()
    cfg["backends"]["a"]["capabilities"] = ["profile", "made_up_capability"]
    with pytest.raises(CollectorConfigError):
        CollectorRegistry(cfg)


def test_from_file_errors_for_missing_or_invalid_file(tmp_path):
    with pytest.raises(CollectorConfigError):
        CollectorRegistry.from_file(tmp_path / "missing.json", env={})
    bad = tmp_path / "bad.json"
    bad.write_text("{not-json", encoding="utf-8")
    with pytest.raises(CollectorConfigError):
        CollectorRegistry.from_file(bad, env={})
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"backends": {"m": {"type": "mock", "capabilities": ["profile"]}}, "routing": {"profile": "m"}}), encoding="utf-8")
    registry = CollectorRegistry.from_file(good, env={})
    assert registry.backend_for("profile").fetch_profile("sec_1").sec_uid == "sec_1"
    with pytest.raises(CapabilityNotConfiguredError):
        registry.backend_for("works")
