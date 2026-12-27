"""日志脱敏与 JSON 格式化测试（T0-F3）。"""

import json
import logging
import sys

import pytest

from app.logging import JsonFormatter, redact_text, request_id_var


@pytest.mark.parametrize(
    ("raw", "secrets"),
    [
        ("Cookie: sessionid=abc123secret; other=1", ["abc123secret"]),
        ("Set-Cookie: sid=topsecretvalue; Path=/; HttpOnly", ["topsecretvalue"]),
        ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig", ["eyJhbGciOiJIUzI1NiJ9"]),
        ("X-API-Key: dtk_live_1234567890", ["dtk_live_1234567890"]),
        ('{"api_key": "my-super-key", "model": "deepseek-chat"}', ["my-super-key"]),
        ("password=hunter2&user=alice", ["hunter2"]),
        ("postgresql://tracklens:dbpass123@postgres:5432/tracklens", ["dbpass123"]),
        ("llm key is sk-abcdefgh12345678", ["sk-abcdefgh12345678"]),
    ],
)
def test_redact_text_hides_secrets(raw, secrets):
    out = redact_text(raw)
    for secret in secrets:
        assert secret not in out
    assert "[REDACTED]" in out


def test_redaction_keeps_json_valid():
    payload = {
        "msg": "auth failed",
        "headers": {"Authorization": "Bearer abcdefghijklmnop", "Cookie": "sid=secretcookie"},
        "api_key": "sk-1234567890abcdef",
        "dsn": "postgresql://u:p@host/db",
    }
    line = json.dumps(payload, ensure_ascii=False)
    parsed = json.loads(redact_text(line))  # 脱敏后必须仍是合法 JSON
    text = json.dumps(parsed)
    for secret in ("abcdefghijklmnop", "secretcookie", "sk-1234567890abcdef", "u:p@"):
        assert secret not in text


def test_formatter_emits_json_with_request_id_and_redacts():
    formatter = JsonFormatter()
    token = request_id_var.set("req-abc-123")
    try:
        record = logging.LogRecord("tracklens.test", logging.INFO, __file__, 1, "calling upstream", (), None)
        record.method = "GET"
        record.status = 200
        record.cookie = "sessionid=supersecret"
        line = formatter.format(record)
    finally:
        request_id_var.reset(token)

    data = json.loads(line)
    assert data["request_id"] == "req-abc-123"
    assert data["msg"] == "calling upstream"
    assert data["method"] == "GET"
    assert data["status"] == 200
    assert "supersecret" not in line
    assert "[REDACTED]" in line


def test_formatter_redacts_exception_text():
    formatter = JsonFormatter()
    try:
        raise RuntimeError(
            "connect failed: postgresql://u:topsecretpw@db/x Authorization: Bearer tok_123456"
        )
    except RuntimeError:
        exc_info = sys.exc_info()
    record = logging.LogRecord("tracklens.test", logging.ERROR, __file__, 1, "boom", (), exc_info)
    line = formatter.format(record)
    data = json.loads(line)
    assert "exc" in data
    assert "topsecretpw" not in line
    assert "tok_123456" not in line
