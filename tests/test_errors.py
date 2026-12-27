"""统一错误模型、请求 ID 与 CORS 测试（T0-F3）。"""

from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from app.config import Settings
from app.errors import conflict
from app.main import create_app


class _Payload(BaseModel):
    title: str
    count: int = Field(ge=1)


def _build_client() -> TestClient:
    application = create_app(Settings())

    @application.get("/test/app-error")
    def _app_error():
        raise conflict("标签已存在", details={"name": "口播"})

    @application.get("/test/http-exc")
    def _http_exc():
        raise HTTPException(status_code=404, detail="not found")

    @application.post("/test/validate")
    def _validate(payload: _Payload):
        return {"ok": True, "title": payload.title}

    @application.get("/test/crash")
    def _crash():
        raise RuntimeError("boom password=hunter2")

    return TestClient(application)


def test_app_error_envelope():
    client = _build_client()
    resp = client.get("/test/app-error")
    assert resp.status_code == 409
    body = resp.json()
    assert body["error"]["code"] == "CONFLICT"
    assert body["error"]["message"] == "标签已存在"
    assert body["error"]["details"] == {"name": "口播"}
    assert body["request_id"] == resp.headers["X-Request-ID"]


def test_http_exception_mapped():
    client = _build_client()
    resp = client.get("/test/http-exc")
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["error"]["message"] == "资源不存在"
    assert "detail" not in body


def test_validation_error_envelope():
    client = _build_client()
    resp = client.post("/test/validate", json={"title": "x", "count": 0})
    assert resp.status_code == 422
    body = resp.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    errors = body["error"]["details"]["errors"]
    assert any(e["loc"] == "body.count" for e in errors)


def test_unknown_route_returns_envelope():
    client = _build_client()
    resp = client.get("/no-such-route")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


def test_unhandled_error_returns_500_without_leaking():
    client = _build_client()
    resp = client.get("/test/crash")
    assert resp.status_code == 500
    body = resp.json()
    assert body["error"]["code"] == "INTERNAL_ERROR"
    assert body["error"]["message"] == "服务器内部错误"
    assert "hunter2" not in resp.text
    assert "boom" not in resp.text
    assert "Traceback" not in resp.text
    assert body["request_id"]


def test_request_id_echo_and_sanitize():
    client = _build_client()
    resp = client.get("/test/http-exc", headers={"X-Request-ID": "my-req-12345"})
    assert resp.headers["X-Request-ID"] == "my-req-12345"
    assert resp.json()["request_id"] == "my-req-12345"

    resp2 = client.get("/test/http-exc", headers={"X-Request-ID": "bad id <script>"})
    rid = resp2.headers["X-Request-ID"]
    assert rid != "bad id <script>"
    assert len(rid) == 32 and all(c in "0123456789abcdef" for c in rid)
    assert resp2.json()["request_id"] == rid


def test_cors_preflight_allows_local_web_origin():
    client = _build_client()
    resp = client.options(
        "/test/http-exc",
        headers={"Origin": "http://127.0.0.1:3000", "Access-Control-Request-Method": "GET"},
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://127.0.0.1:3000"


def test_cors_blocks_unknown_origin():
    client = _build_client()
    resp = client.options(
        "/test/http-exc",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert resp.headers.get("access-control-allow-origin") is None
