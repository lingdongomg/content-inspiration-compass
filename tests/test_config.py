"""配置加载与优先级测试（T0-F3）。"""

import pytest
from pydantic import ValidationError

from app.config import LLM_DAILY_TOKEN_LIMIT_DEFAULT, Settings, resolve_llm_daily_token_limit


def test_defaults():
    settings = Settings()
    assert settings.app_env == "local"
    assert settings.llm_daily_token_limit is None
    assert settings.llm_api_key.get_secret_value() == ""
    # SecretStr：非空密钥在 str()/repr() 中不出现原文
    masked = Settings(llm_api_key="real-secret-value")
    assert "real-secret-value" not in str(masked.llm_api_key)
    assert "real-secret-value" not in repr(masked)
    assert settings.cors_origin_list == ["http://127.0.0.1:3000", "http://localhost:3000"]


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("LLM_DAILY_TOKEN_LIMIT", "1234")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("CORS_ORIGINS", "http://127.0.0.1:3000, http://localhost:3000 ,")
    settings = Settings()
    assert settings.llm_daily_token_limit == 1234
    assert settings.log_level == "DEBUG"
    assert settings.cors_origin_list == ["http://127.0.0.1:3000", "http://localhost:3000"]


def test_blank_env_means_unset(monkeypatch):
    # compose 传入空字符串（${LLM_DAILY_TOKEN_LIMIT:-}）时视为未设置，回落到 app_settings
    monkeypatch.setenv("LLM_DAILY_TOKEN_LIMIT", "  ")
    assert Settings().llm_daily_token_limit is None


def test_invalid_log_level_rejected():
    with pytest.raises(ValidationError):
        Settings(log_level="verbose")


def test_resolve_prefers_env(monkeypatch):
    settings = Settings(llm_daily_token_limit=4321)

    def _must_not_read(settings_obj, key):  # noqa: ARG001
        raise AssertionError("env 已显式设置时不应读取 app_settings")

    monkeypatch.setattr("app.config._read_app_setting", _must_not_read)
    assert resolve_llm_daily_token_limit(settings) == (4321, "env")


def test_resolve_uses_app_settings_when_env_unset(monkeypatch):
    settings = Settings()
    monkeypatch.setattr(
        "app.config._read_app_setting",
        lambda s, key: 777777 if key == "llm.daily_token_limit" else None,
    )
    assert resolve_llm_daily_token_limit(settings) == (777777, "db")


def test_resolve_falls_back_to_default(monkeypatch):
    settings = Settings()
    monkeypatch.setattr("app.config._read_app_setting", lambda s, key: None)
    assert resolve_llm_daily_token_limit(settings) == (LLM_DAILY_TOKEN_LIMIT_DEFAULT, "default")
