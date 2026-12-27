"""健康检查测试（T0-F3）：路由单元测试 + 真实探测函数的失败脱敏。"""

from fastapi.testclient import TestClient

from app.api import health as health_api
from app.config import Settings
from app.health import check_database, check_redis
from app.main import create_app


def _client() -> TestClient:
    return TestClient(create_app(Settings()))


def test_live_does_not_touch_dependencies(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("live probe must not check dependencies")

    monkeypatch.setattr(health_api, "check_database", _boom)
    monkeypatch.setattr(health_api, "check_redis", _boom)
    resp = _client().get("/api/health/live")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "service": "api", "version": "0.1.0"}


def test_health_ok(monkeypatch):
    monkeypatch.setattr(health_api, "check_database", lambda s: {"status": "ok", "latency_ms": 1.2})
    monkeypatch.setattr(health_api, "check_redis", lambda s: {"status": "ok", "latency_ms": 0.3})
    resp = _client().get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["checks"]["database"]["status"] == "ok"
    assert body["checks"]["redis"]["status"] == "ok"


def test_health_degraded_when_db_fails(monkeypatch):
    monkeypatch.setattr(
        health_api,
        "check_database",
        lambda s: {"status": "error", "error": "OperationalError", "latency_ms": 2000.0},
    )
    monkeypatch.setattr(health_api, "check_redis", lambda s: {"status": "ok", "latency_ms": 0.3})
    resp = _client().get("/api/health")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["checks"]["database"]["error"] == "OperationalError"
    assert "error" not in body["checks"]["redis"]


def test_check_database_hides_dsn_on_failure():
    settings = Settings(database_url="postgresql+psycopg://u:secretpw@127.0.0.1:1/nope")
    result = check_database(settings)
    assert result["status"] == "error"
    assert result["error"]
    assert "secretpw" not in str(result)


def test_check_redis_hides_url_on_failure():
    settings = Settings(redis_url="redis://:secretpw@127.0.0.1:1/0")
    result = check_redis(settings)
    assert result["status"] == "error"
    assert result["error"]
    assert "secretpw" not in str(result)
