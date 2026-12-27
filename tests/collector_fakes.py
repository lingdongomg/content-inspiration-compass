"""测试用本机假采集器（T1-F2）：基于标准库 http.server，记录收到的请求并返回预设 JSON。"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse


@dataclass
class RecordedRequest:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]
    body: Any


Responder = Callable[[RecordedRequest], tuple[int, Any]]


class FakeCollectorServer:
    """本地假采集器：responders 的 key 为请求路径（不含查询串）。"""

    def __init__(self, responders: dict[str, Responder]) -> None:
        self.responders = responders
        self.requests: list[RecordedRequest] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # noqa: D401 - 静默测试日志
                return

            def _handle(self) -> None:
                parsed = urlparse(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode("utf-8") if length else ""
                try:
                    body = json.loads(raw) if raw else None
                except json.JSONDecodeError:
                    body = raw
                recorded = RecordedRequest(
                    method=self.command,
                    path=parsed.path,
                    query=parse_qs(parsed.query),
                    headers={key.lower(): value for key, value in self.headers.items()},
                    body=body,
                )
                outer.requests.append(recorded)
                responder = outer.responders.get(parsed.path)
                if responder is None:
                    status, payload = 404, {"detail": "not found"}
                else:
                    status, payload = responder(recorded)
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else b""
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if data:
                    self.wfile.write(data)

            do_GET = _handle
            do_POST = _handle

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> "FakeCollectorServer":
        self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}"

    def paths(self) -> list[str]:
        return [request.path for request in self.requests]


def douyin_envelope(data: Any) -> dict[str, Any]:
    return {"success": True, "data": data, "error": None, "meta": {"request_id": "test-request"}}


def douyin_error(code: str, message: str, *, retryable: bool = False, retry_after: int | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if retryable:
        error["retryable"] = True
    if retry_after is not None:
        error["retry_after"] = retry_after
    return {"success": False, "data": None, "error": error, "meta": {"request_id": "test-request"}}
