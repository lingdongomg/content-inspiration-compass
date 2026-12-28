"""应用配置（design.md D1/D2；T0-F3）。

优先级约定：
- 部署级与敏感项（数据库/Redis 地址、LLM Base/Key/Model、采集器地址）：只来自环境变量，不入库、不入日志；
- 运行期可调项（如 llm.daily_token_limit）：env 显式提供 > app_settings 表 > 代码默认值。
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

LLM_DAILY_TOKEN_LIMIT_DEFAULT = 1_000_000
_VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)

    app_env: str = "local"
    database_url: str = "postgresql+psycopg://tracklens:tracklens_dev_only@postgres:5432/tracklens"
    redis_url: str = "redis://redis:6379/0"
    collector_base_url: str = "http://host.docker.internal:8000"

    # 频控参数（T1-F4）：相邻请求随机间隔 [min, max] 秒；全局令牌桶容量与补充速率
    collector_min_interval_sec: float = 2.0
    collector_max_interval_sec: float = 8.0
    collector_burst_capacity: int = 3
    collector_refill_per_sec: float = 0.25

    llm_api_base: str = "https://api.deepseek.com"
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = "deepseek-chat"
    # None 表示未通过 env 显式设置 → 回落 app_settings 表 / 代码默认值
    llm_daily_token_limit: int | None = None

    # T5 转写与拆解（本地 faster-whisper / LLM 调用超时）
    transcript_model: str = "small"
    transcript_device: str = "cpu"
    transcript_compute_type: str = "int8"
    transcript_max_media_mb: int = 200
    llm_timeout_sec: float = 60.0

    # T6 评论区挖掘：采集上限 / 规则阈值 / 每日配额 / 聚类 / 问答
    comment_main_limit: int = 100
    comment_reply_limit: int = 20
    comment_replies_enabled: bool = True
    comment_high_like_threshold: int = 50
    comment_daily_quota: int = 30
    comment_cluster_max_k: int = 6
    comment_top_ratio: float = 0.05
    comment_qa_top_n: int = 30
    comment_qa_similar_n: int = 8

    # 指标阈值（T3-F2；默认值与 app/metrics/thresholds.py 保持一致，可通过环境变量覆盖）
    metrics_version: int = 1
    metrics_pool_window_days: int = 90
    metrics_min_pool_sample: int = 30
    metrics_viral_threshold: float = 90.0
    metrics_low_fan_viral_threshold: float = 95.0
    metrics_low_fan_followers: int = 50_000
    metrics_rising_threshold: float = 95.0

    log_level: str = "INFO"
    cors_origins: str = "http://127.0.0.1:3000,http://localhost:3000"

    @field_validator("llm_daily_token_limit", mode="before")
    @classmethod
    def _empty_int_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        level = value.strip().upper()
        if level not in _VALID_LOG_LEVELS:
            raise ValueError(f"LOG_LEVEL must be one of {sorted(_VALID_LOG_LEVELS)}")
        return level

    @model_validator(mode="after")
    def _validate_rate_limits(self) -> "Settings":
        if self.collector_min_interval_sec <= 0:
            raise ValueError("COLLECTOR_MIN_INTERVAL_SEC must be > 0")
        if self.collector_max_interval_sec < self.collector_min_interval_sec:
            raise ValueError("COLLECTOR_MAX_INTERVAL_SEC must be >= COLLECTOR_MIN_INTERVAL_SEC")
        if self.collector_burst_capacity < 1:
            raise ValueError("COLLECTOR_BURST_CAPACITY must be >= 1")
        if self.collector_refill_per_sec <= 0:
            raise ValueError("COLLECTOR_REFILL_PER_SEC must be > 0")
        if self.metrics_version < 1:
            raise ValueError("METRICS_VERSION must be >= 1")
        if self.metrics_pool_window_days < 1:
            raise ValueError("METRICS_POOL_WINDOW_DAYS must be >= 1")
        if self.metrics_min_pool_sample < 2:
            raise ValueError("METRICS_MIN_POOL_SAMPLE must be >= 2")
        for name, value in (
            ("METRICS_VIRAL_THRESHOLD", self.metrics_viral_threshold),
            ("METRICS_LOW_FAN_VIRAL_THRESHOLD", self.metrics_low_fan_viral_threshold),
            ("METRICS_RISING_THRESHOLD", self.metrics_rising_threshold),
        ):
            if not 0 <= value <= 100:
                raise ValueError(f"{name} must be within 0..100")
        if self.metrics_low_fan_followers < 1:
            raise ValueError("METRICS_LOW_FAN_FOLLOWERS must be >= 1")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


def _read_app_setting(settings: Settings, key: str) -> object | None:
    """从 app_settings 表读取运行期参数；数据库不可达或记录缺失时返回 None。"""
    from app import db  # 延迟导入：配置模块导入时不触发数据库驱动初始化

    try:
        with db.connect(settings.database_url, connect_timeout=2) as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = %s", (key,)).fetchone()
    except Exception as exc:  # noqa: BLE001 - 读不到配置不阻断服务启动/健康检查
        logger.debug("read app_settings failed: key=%s error=%s", key, type(exc).__name__)
        return None
    if row is None or row[0] is None:
        return None
    raw = row[0]
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw
    return raw


def resolve_llm_daily_token_limit(settings: Settings) -> tuple[int, str]:
    """返回 (每日 token 上限, 来源)；来源 ∈ {"env", "db", "default"}。"""
    if settings.llm_daily_token_limit is not None:
        return settings.llm_daily_token_limit, "env"
    raw = _read_app_setting(settings, "llm.daily_token_limit")
    if raw is not None:
        try:
            return int(raw), "db"
        except (TypeError, ValueError):
            logger.warning("invalid app_settings llm.daily_token_limit=%r; falling back to default", raw)
    return LLM_DAILY_TOKEN_LIMIT_DEFAULT, "default"
