"""采集器 HTTP 抽象与 stdlib 实现（T1-F2）。

- JsonHttpClient：Protocol，便于测试注入假客户端或指向本机假采集器；
- UrllibJsonClient：仅用标准库 urllib，GET/POST JSON；HTTP 非 2xx 不抛异常而是返回 status 与 body，
  交由各后端统一走 error_from_response()；连接失败/超时/非 JSON 响应抛 CollectorUnavailableError。
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping, Protocol

from app.collectors.errors import CollectorUnavailableError


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: Any
    text: str


class JsonHttpClient(Protocol):
    def get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = 45.0,
    ) -> HttpResponse:
        ...

    def post(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        json_body: Mapping[str, Any] | None = None,
        timeout: float = 45.0,
    ) -> HttpResponse:
        ...


class UrllibJsonClient:
    """仅依赖标准库的 JSON HTTP 客户端。"""

    def get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = 45.0,
    ) -> HttpResponse:
        return self._request("GET", url, params=params, headers=headers, timeout=timeout)

    def post(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        json_body: Mapping[str, Any] | None = None,
        timeout: float = 45.0,
    ) -> HttpResponse:
        return self._request("POST", url, params=params, headers=headers, json_body=json_body, timeout=timeout)

    def _request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        json_body: Mapping[str, Any] | None = None,
        timeout: float = 45.0,
    ) -> HttpResponse:
        if params:
            query = urllib.parse.urlencode(params)
            url = f"{url}{'&' if '?' in url else '?'}{query}"

        request_headers = {"Accept": "application/json", "User-Agent": "TrackLens-CollectorClient/0.1"}
        if headers:
            request_headers.update(headers)

        data: bytes | None = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")

        request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = response.status
                raw = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            status = exc.code
            raw = exc.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise CollectorUnavailableError(f"collector request failed: {reason}") from exc

        if not raw.strip():
            return HttpResponse(status=status, body=None, text="")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            if 200 <= status < 300:
                raise CollectorUnavailableError("collector returned a non-JSON response") from None
            body = None
        return HttpResponse(status=status, body=body, text=raw)
