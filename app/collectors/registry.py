"""采集器注册表与能力路由（T1-F2）。

职责：
- 读取 JSON 配置（backends + routing）；
- 展开 base_url 中的 ${VAR} / ${VAR:-默认值}；
- 按 capability 路由到对应后端，并缓存后端实例；
- 配置错误抛 CollectorConfigError，未路由的能力抛 CapabilityNotConfiguredError。
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from app.collectors.base import ALL_CAPABILITIES, CollectorAdapter
from app.collectors.collection_gateway import CollectionGatewayBackend
from app.collectors.douyin_api import DouyinAPIBackend
from app.collectors.errors import CapabilityNotConfiguredError, CollectorConfigError
from app.collectors.http import JsonHttpClient, UrllibJsonClient
from app.collectors.mock import MockBackend
from app.collectors.tiktok_downloader import SUPPORTED_CAPABILITIES as TD_SUPPORTED_CAPABILITIES
from app.collectors.tiktok_downloader import TikTokDownloaderBackend

DEFAULT_ENDPOINTS_PATH = Path(__file__).with_name("endpoints.json")
_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
# routing 键 `platform:capability` 里允许出现的非默认平台前缀（抖音走默认 `capability` 路由）
_ROUTABLE_PLATFORMS = frozenset({"kuaishou", "xiaohongshu"})

# 每种后端类型允许声明能力的上限；None 表示不限制（mock 可用于任意能力子集）
_BACKEND_TYPE_ALLOWED_CAPABILITIES: dict[str, frozenset[str] | None] = {
    "douyin_api": ALL_CAPABILITIES,
    "collection_gateway": ALL_CAPABILITIES,
    "tiktok_downloader": TD_SUPPORTED_CAPABILITIES,
    "mock": None,
}


def expand_env_placeholders(value: str, env: Mapping[str, str]) -> str:
    """展开 ${VAR} / ${VAR:-default}；变量缺失（或为空）且无默认值时抛 CollectorConfigError。"""

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        default = match.group(2)
        current = env.get(name)
        if current:
            return current
        if default is not None:
            return default
        raise CollectorConfigError(
            f"environment variable '{name}' is not set (referenced in collector config)",
            details={"env": name},
        )

    return _ENV_PATTERN.sub(_replace, value)


def _capability_set(value: Any, *, where: str) -> frozenset[str]:
    if value is None:
        return frozenset()
    if not isinstance(value, (list, tuple, set)):
        raise CollectorConfigError(f"{where} must be a list of capability names")
    result: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item:
            raise CollectorConfigError(f"{where} must contain non-empty strings")
        result.add(item)
    return frozenset(result)


class CollectorRegistry:
    """采集器配置与能力路由（启动时不访问网络；后端实例在首次调用时惰性创建）。"""

    def __init__(
        self,
        config: Mapping[str, Any],
        *,
        http: JsonHttpClient | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        if not isinstance(config, Mapping):
            raise CollectorConfigError("collector config must be a JSON object")

        self._env: dict[str, str] = dict(os.environ if env is None else env)
        self._http: JsonHttpClient = http or UrllibJsonClient()
        self._adapters: dict[str, CollectorAdapter] = {}

        raw_backends = config.get("backends")
        if not isinstance(raw_backends, Mapping) or not raw_backends:
            raise CollectorConfigError("collector config must define a non-empty 'backends' object")

        specs: dict[str, Mapping[str, Any]] = {}
        declared: dict[str, frozenset[str]] = {}
        for raw_name, raw_spec in raw_backends.items():
            name = str(raw_name)
            if not isinstance(raw_spec, Mapping):
                raise CollectorConfigError(f"backend '{name}' spec must be an object")
            backend_type = raw_spec.get("type")
            if backend_type not in _BACKEND_TYPE_ALLOWED_CAPABILITIES:
                raise CollectorConfigError(
                    f"backend '{name}' has unknown type: {backend_type!r}",
                    details={"backend": name, "allowed_types": sorted(_BACKEND_TYPE_ALLOWED_CAPABILITIES)},
                )
            caps = _capability_set(raw_spec.get("capabilities"), where=f"backend '{name}' capabilities")
            unknown = sorted(caps - ALL_CAPABILITIES)
            if unknown:
                raise CollectorConfigError(
                    f"backend '{name}' declares unknown capabilities: {', '.join(unknown)}",
                    details={"backend": name, "unknown": unknown},
                )
            allowed = _BACKEND_TYPE_ALLOWED_CAPABILITIES[str(backend_type)]
            if allowed is not None:
                unsupported = sorted(caps - allowed)
                if unsupported:
                    raise CollectorConfigError(
                        f"backend '{name}' ({backend_type}) does not support capabilities: {', '.join(unsupported)}",
                        details={"backend": name, "unsupported": unsupported},
                    )
            specs[name] = raw_spec
            declared[name] = caps

        raw_routing = config.get("routing") or {}
        if not isinstance(raw_routing, Mapping):
            raise CollectorConfigError("'routing' must be an object mapping capability (or platform:capability) -> backend name")
        routing: dict[str, str] = {}
        for raw_key, raw_backend in raw_routing.items():
            key = str(raw_key)
            if ":" in key:
                platform_part, capability = key.split(":", 1)
                if not platform_part.strip():
                    raise CollectorConfigError(
                        f"routing key '{key}' has an empty platform prefix",
                        details={"key": key},
                    )
                if platform_part not in _ROUTABLE_PLATFORMS:
                    raise CollectorConfigError(
                        f"routing key '{key}' references unsupported platform: {platform_part!r}",
                        details={"key": key, "platform": platform_part, "allowed": sorted(_ROUTABLE_PLATFORMS)},
                    )
            else:
                platform_part = ""
                capability = key
            if capability not in ALL_CAPABILITIES:
                raise CollectorConfigError(
                    f"routing references unknown capability: {capability!r}",
                    details={"capability": capability, "key": key},
                )
            if not isinstance(raw_backend, str) or raw_backend not in specs:
                raise CollectorConfigError(
                    f"routing for '{key}' points to unknown backend: {raw_backend!r}",
                    details={"capability": key},
                )
            if platform_part and specs[raw_backend].get("type") == "collection_gateway":
                backend_platform = str(specs[raw_backend].get("platform") or "").strip().lower()
                if backend_platform != platform_part:
                    raise CollectorConfigError(
                        f"routing key '{key}' platform does not match backend '{raw_backend}' platform '{backend_platform}'",
                        details={"key": key, "backend": raw_backend},
                    )
            if capability not in declared[raw_backend]:
                raise CollectorConfigError(
                    f"routing for '{key}' points to backend '{raw_backend}' which does not declare that capability",
                    details={"capability": capability, "backend": raw_backend},
                )
            routing[key] = raw_backend

        self._specs = specs
        self._declared = declared
        self._routing = routing

    @classmethod
    def from_file(
        cls,
        path: str | Path | None = None,
        *,
        http: JsonHttpClient | None = None,
        env: Mapping[str, str] | None = None,
    ) -> "CollectorRegistry":
        config_path = Path(path) if path is not None else DEFAULT_ENDPOINTS_PATH
        try:
            raw = config_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise CollectorConfigError(
                f"cannot read collector config file: {config_path} ({type(exc).__name__})"
            ) from exc
        try:
            config = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CollectorConfigError(f"collector config is not valid JSON: {config_path}") from exc
        return cls(config, http=http, env=env)

    # ------------------------------------------------------------------ 查询
    def routing(self) -> dict[str, str]:
        return dict(self._routing)

    def backend_name_for(self, capability: str, platform: str | None = None) -> str:
        """按能力路由；提供 platform 时优先匹配 `platform:capability`，未配置则回退默认 `capability`。"""
        if platform:
            platform_key = f"{str(platform).strip().lower()}:{capability}"
            name = self._routing.get(platform_key)
            if name:
                return name
        name = self._routing.get(capability)
        if not name:
            raise CapabilityNotConfiguredError(
                f"capability '{capability}' is not configured in collector routing"
                + (f" for platform '{platform}'" if platform else ""),
                details={
                    "capability": capability,
                    "platform": platform,
                    "configured": sorted(self._routing),
                },
            )
        return name

    def backend_for(self, capability: str, platform: str | None = None) -> CollectorAdapter:
        name = self.backend_name_for(capability, platform=platform)
        return self.adapter(name)

    def adapter(self, backend_name: str) -> CollectorAdapter:
        if backend_name not in self._specs:
            raise CollectorConfigError(f"unknown collector backend: {backend_name!r}")
        if backend_name not in self._adapters:
            self._adapters[backend_name] = self._build(backend_name)
        return self._adapters[backend_name]

    # ------------------------------------------------------------------ 构造
    def _build(self, name: str) -> CollectorAdapter:
        spec = self._specs[name]
        backend_type = str(spec.get("type"))
        caps = self._declared[name]

        if backend_type == "douyin_api":
            return DouyinAPIBackend(
                name=name,
                base_url=self._base_url(name, spec),
                api_key_env=str(spec.get("api_key_env") or "COLLECTOR_API_KEY"),
                timeout_sec=float(spec.get("timeout_sec", 45)),
                wait_sec=float(spec.get("wait_sec", 30)),
                platform=str(spec.get("platform") or "douyin"),
                capabilities=caps,
                http=self._http,
            )
        if backend_type == "collection_gateway":
            raw_key_env = spec.get("api_key_env")
            raw_platform = str(spec.get("platform") or "").strip().lower()
            if raw_platform not in ("kuaishou", "xiaohongshu"):
                raise CollectorConfigError(
                    f"backend '{name}' (collection_gateway) requires platform 'kuaishou' or 'xiaohongshu'",
                    details={"backend": name, "platform": raw_platform},
                )
            return CollectionGatewayBackend(
                name=name,
                base_url=self._base_url(name, spec),
                platform=raw_platform,
                api_key_env=str(raw_key_env) if raw_key_env else None,
                timeout_sec=float(spec.get("timeout_sec", 45)),
                capabilities=caps,
                http=self._http,
            )
        if backend_type == "tiktok_downloader":
            raw_token_env = spec.get("token_env")
            return TikTokDownloaderBackend(
                name=name,
                base_url=self._base_url(name, spec),
                token_env=str(raw_token_env) if raw_token_env else None,
                timeout_sec=float(spec.get("timeout_sec", 120)),
                capabilities=caps,
                http=self._http,
            )
        if backend_type == "mock":
            return MockBackend(name=name, capabilities=caps)
        raise CollectorConfigError(f"backend '{name}' has unknown type: {backend_type!r}")  # pragma: no cover

    def _base_url(self, name: str, spec: Mapping[str, Any]) -> str:
        raw = spec.get("base_url")
        if not isinstance(raw, str) or not raw.strip():
            raise CollectorConfigError(f"backend '{name}' is missing 'base_url'", details={"backend": name})
        return expand_env_placeholders(raw.strip(), self._env).rstrip("/")


def _build_default_http_client() -> JsonHttpClient:
    """默认 HTTP 客户端：UrllibJsonClient + 频控包装（T1-F4，参数来自 Settings）。"""
    from app.collectors.pacing import RateLimitedHttpClient, RateLimiter
    from app.config import get_settings

    settings = get_settings()
    limiter = RateLimiter(
        min_interval_sec=settings.collector_min_interval_sec,
        max_interval_sec=settings.collector_max_interval_sec,
        capacity=settings.collector_burst_capacity,
        refill_per_sec=settings.collector_refill_per_sec,
    )
    return RateLimitedHttpClient(UrllibJsonClient(), limiter)


@lru_cache(maxsize=1)
def get_registry() -> CollectorRegistry:
    """进程级默认注册表（路径可由 COLLECTOR_ENDPOINTS_PATH 覆盖；HTTP 出口带频控）。"""
    path = os.environ.get("COLLECTOR_ENDPOINTS_PATH") or None
    return CollectorRegistry.from_file(path, http=_build_default_http_client())
