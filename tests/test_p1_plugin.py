"""P1-F2 浏览器插件一键入库测试：ingest 接口、去重、校验、CORS 与扩展文件完整性。"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "extension"
ORIGIN = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def test_plugin_ping_and_ingest_create_and_dedupe(conn, test_dsn):
    client = _client(test_dsn)
    ping = client.get("/api/plugin/ping")
    assert ping.status_code == 200
    body = ping.json()
    assert body["ok"] is True and body["service"] == "tracklens" and body["ingest_endpoint"] == "/api/plugin/ingest"

    payload = {
        "page_type": "work",
        "url": "https://www.douyin.com/video/7723527942646680874/?from=plugin#comments",
        "title": "装修预算表怎么列",
        "excerpt": "三分钟讲清装修预算表的 6 个坑",
        "insight_type": "hook",
        "author": "装修老王",
        "stats": {"digg": "1.2万", "comment": 34, "collect": 56, "share": 7, "play": 1000, "unknown": 999, "digg_extra": "x"},
        "tags": ["装修", "预算", "装修"],
        "extension_version": "1.0.0",
    }
    first = client.post("/api/plugin/ingest", json=payload, headers={"Origin": ORIGIN})
    assert first.status_code == 201, first.text
    data = first.json()
    assert data["created"] is True and data["duplicate_of"] is None
    card = data["inspiration"]
    assert card["source_type"] == "manual"
    assert card["source_url"] == "https://www.douyin.com/video/7723527942646680874?from=plugin"
    assert card["excerpt"] == "三分钟讲清装修预算表的 6 个坑"
    assert card["insight_type"] == "hook"
    assert "插件采集" in card["tags"] and "作品页" in card["tags"] and "装修" in card["tags"]
    assert card["tags"].count("装修") == 1
    meta = card["plugin_meta"]
    assert meta["page_type"] == "work" and meta["title"] == "装修预算表怎么列" and meta["author"] == "装修老王"
    assert meta["extension_version"] == "1.0.0" and meta["ingested_at"]
    # stats 仅保留白名单字段且保留原值（字符串 "1.2万" 在插件端解析，服务端不解析中文单位）
    assert set(meta["stats"].keys()) <= {"digg", "comment", "collect", "share", "play"}
    assert meta["stats"]["comment"] == 34 and "unknown" not in meta["stats"]
    db_meta = conn.execute("SELECT plugin_meta->>'page_type' FROM inspirations WHERE id = %s", (card["id"],)).fetchone()
    assert db_meta[0] == "work"

    # 同一页面（去重键：去 fragment / 去尾斜杠 / host 小写）再次提交 → 200 created=false
    dup_payload = dict(payload)
    dup_payload["url"] = "https://WWW.DOUYIN.COM/video/7723527942646680874/?from=plugin#top"
    second = client.post("/api/plugin/ingest", json=dup_payload)
    assert second.status_code == 200, second.text
    dup = second.json()
    assert dup["created"] is False and dup["duplicate_of"] == card["id"]
    assert dup["inspiration"]["id"] == card["id"]

    # 同 URL 不同 page_type 视为不同条目
    other = dict(payload)
    other["page_type"] = "comment"
    third = client.post("/api/plugin/ingest", json=other)
    assert third.status_code == 201, third.text
    assert third.json()["inspiration"]["id"] != card["id"]
    assert "评论页" in third.json()["inspiration"]["tags"]
    assert conn.execute("SELECT count(*) FROM inspirations").fetchone()[0] == 2


def test_plugin_ingest_defaults_title_only_and_no_optional_fields(conn, test_dsn):
    client = _client(test_dsn)
    resp = client.post("/api/plugin/ingest", json={
        "url": "http://xhslink.com/aBc12",
        "title": "只有标题也可以",
    })
    assert resp.status_code == 201, resp.text
    card = resp.json()["inspiration"]
    assert card["excerpt"] == "只有标题也可以"
    assert card["source_type"] == "manual"
    assert card["plugin_meta"]["page_type"] == "other"
    assert "其他网页" in card["tags"] and "插件采集" in card["tags"]
    assert card["plugin_meta"]["stats"] == {}


def test_plugin_ingest_validation_errors(conn, test_dsn):
    client = _client(test_dsn)
    cases = [
        {"url": "javascript:alert(1)", "title": "x"},
        {"url": "ftp://example.com/a", "title": "x"},
        {"url": "not-a-url", "title": "x"},
        {"url": "https://example.com/" + "a" * 2048, "title": "x"},
        {"url": "https://example.com/a", "title": "x" * 2001},
        {"url": "https://example.com/a", "excerpt": "x" * 2001},
        {"url": "https://example.com/a", "page_type": "unknown", "title": "x"},
        {"url": "https://example.com/a", "tags": [f"t{i}" for i in range(11)], "title": "x"},
        {"url": "https://example.com/a", "tags": ["x" * 31], "title": "x"},
        {"url": "https://example.com/a", "author": "a" * 201, "title": "x"},
        {"url": "https://example.com/a"},
        {"url": "https://example.com/a", "title": "x", "insight_type": "not_a_type"},
    ]
    for payload in cases:
        resp = client.post("/api/plugin/ingest", json=payload)
        assert resp.status_code == 422, f"{payload} -> {resp.status_code} {resp.text}"
    assert conn.execute("SELECT count(*) FROM inspirations").fetchone()[0] == 0


def test_plugin_cors_allows_extension_origins(test_dsn):
    client = _client(test_dsn)
    for origin in (ORIGIN, "moz-extension://12345678-abcd-1234-abcd-1234567890ab"):
        resp = client.options(
            "/api/plugin/ingest",
            headers={"Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.headers.get("access-control-allow-origin") == origin
        assert resp.headers.get("access-control-allow-credentials") is None
    evil = client.options(
        "/api/plugin/ingest",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert evil.headers.get("access-control-allow-origin") != "https://evil.example"
    # 实际 POST 响应也带扩展来源允许头
    ok = client.get("/api/plugin/ping", headers={"Origin": ORIGIN})
    assert ok.headers.get("access-control-allow-origin") == ORIGIN


def test_extension_manifest_and_files():
    manifest_path = EXT / "manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert manifest["name"] and manifest["version"]
    assert set(manifest["permissions"]) == {"activeTab", "storage"}
    hosts = manifest["host_permissions"]
    assert any("127.0.0.1:8100" in host for host in hosts)
    background = EXT / manifest["background"]["service_worker"]
    assert background.is_file()
    popup = EXT / manifest["action"]["default_popup"]
    assert popup.is_file()
    popup_html = popup.read_text(encoding="utf-8")
    assert 'src="popup.js"' in popup_html and 'href="popup.css"' in popup_html
    assert (EXT / "popup.js").is_file() and (EXT / "popup.css").is_file()

    scripts = manifest["content_scripts"]
    assert scripts, "必须声明 content_scripts"
    matches = [m for script in scripts for m in script.get("matches", [])]
    for domain in ("douyin.com", "kuaishou.com", "xiaohongshu.com"):
        assert any(domain in m for m in matches), domain
    for script in scripts:
        for js_file in script.get("js", []):
            assert (EXT / js_file).is_file(), js_file
    popup_js = (EXT / "popup.js").read_text(encoding="utf-8")
    assert "http://127.0.0.1:8100" in popup_js
    assert "/api/plugin/ingest" in popup_js
    assert "/api/plugin/ping" in popup_js
    content_js = (EXT / "content.js").read_text(encoding="utf-8")
    for token in ("GET_PAGE_CONTEXT", "page_type", "excerpt", "author", "stats"):
        assert token in content_js