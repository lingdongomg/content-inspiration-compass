"""结构化 JSON 日志与敏感信息脱敏（T0-F3）。

- 每行一个 JSON 对象，输出到 stdout；
- 字段：ts / level / logger / msg / request_id，异常时附 exc，额外字段（event/method/path/status/duration_ms）平铺；
- 脱敏在最终 JSON 字符串上统一执行，替换值为 [REDACTED]，保证结果仍为合法 JSON。
"""

from __future__ import annotations

import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

REDACTED = "[REDACTED]"

_REDACTION_RULES: list[tuple[re.Pattern[str], str]] = [
    # Authorization: Bearer <token>
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{4,}"), f"Bearer {REDACTED}"),
    # Header 形式：Cookie / Set-Cookie / Authorization / X-API-Key: value
    (re.compile(r"(?i)\b(cookie|set-cookie|authorization|x-api-key)(\"?\s*[:=]\s*\"?)([^\s,;\"}]+)"), rf"\1\2{REDACTED}"),
    # 键值形式：api_key= / password= / token= ...（兼容 JSON 引号）
    (
        re.compile(
            r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|secret|password|passwd|pwd)(\"?\s*[:=]\s*\"?)([^\s,;\"}&]+)"
        ),
        rf"\1\2{REDACTED}",
    ),
    # URL 内嵌凭据：scheme://user:pass@host
    (re.compile(r"(\b[a-zA-Z][a-zA-Z0-9+.-]*://[^:/\s\"']+):([^@\s/\"']+)@"), rf"\1:{REDACTED}@"),
    # 常见 API Key 前缀（如 sk-...）
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"), REDACTED),
]

_RESERVED_RECORD_ATTRS = set(vars(logging.LogRecord("", 0, "", 0, "", (), None)).keys()) | {
    "message",
    "asctime",
    "taskName",
}


def redact_text(text: str) -> str:
    """对文本应用全部脱敏规则。"""
    for pattern, replacement in _REDACTION_RULES:
        text = pattern.sub(replacement, text)
    return text


class JsonFormatter(logging.Formatter):
    """单行 JSON 日志格式化器（含统一脱敏）。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        extras = {
            key: value
            for key, value in record.__dict__.items()
            if key not in _RESERVED_RECORD_ATTRS and not key.startswith("_")
        }
        payload.update(extras)
        line = json.dumps(payload, ensure_ascii=False, default=str)
        return redact_text(line)


def setup_logging(level: str = "INFO") -> None:
    """配置根 logger 输出 JSON 到 stdout，并接管 uvicorn 日志输出。"""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    for name in ("uvicorn", "uvicorn.error"):
        uv_logger = logging.getLogger(name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True
        uv_logger.setLevel(logging.NOTSET)

    # 访问日志由 RequestContextMiddleware 输出（tracklens.access），关闭 uvicorn 自带访问日志避免重复
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.handlers.clear()
    access_logger.propagate = False
    access_logger.disabled = True
