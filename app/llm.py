"""OpenAI 兼容 Chat Completions 客户端（T2-F3 起；T5 扩展 usage 解析、JSON 模式与预算记账接入）。

- 仅依赖标准库 urllib；Key 只从 Settings（环境变量）读取，不写入日志或异常信息；
- `chat_completion` 保持返回文本的旧签名（T2-F3 继续可用）；
- `chat_completion_full` 返回 `LLMCompletion`（含 token 用量；上游未返回 usage 时按字符数估算）；
- 预算守卫与记账在 `app/analysis/budget.py::guarded_chat_completion` 中统一处理。
"""

from __future__ import annotations

import json
import math
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from app.config import Settings, get_settings

DEFAULT_TIMEOUT_SEC = 30.0


class LLMError(RuntimeError):
    """LLM 相关错误基类。"""


class LLMNotConfiguredError(LLMError):
    """未配置 LLM_API_KEY，无法调用大模型。"""


class LLMCallError(LLMError):
    """LLM 调用失败（网络、HTTP 错误或响应结构异常）。"""


@dataclass(frozen=True)
class LLMCompletion:
    content: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


def estimate_tokens(text: str) -> int:
    """粗略 token 估算（上游未返回 usage 或失败记账时使用）：中文约 1 字 1 token，英文约 4 字符 1 token。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(cjk + math.ceil(other / 4)))


def estimate_messages_tokens(messages: list[dict[str, str]]) -> int:
    return sum(estimate_tokens(str(item.get("content", ""))) + 4 for item in messages)


def _is_configured(settings: Settings) -> str:
    return settings.llm_api_key.get_secret_value().strip()


def llm_is_configured(settings: Settings | None = None) -> bool:
    settings = settings or get_settings()
    return bool(_is_configured(settings))


def chat_completion_full(
    messages: list[dict[str, str]],
    *,
    settings: Settings | None = None,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    opener: Callable[..., Any] | None = None,
    temperature: float = 0.1,
    max_tokens: int | None = None,
    json_mode: bool = False,
    model: str | None = None,
) -> LLMCompletion:
    """调用 OpenAI 兼容 /chat/completions，返回内容与 token 用量；失败抛 LLMCallError。"""
    settings = settings or get_settings()
    api_key = _is_configured(settings)
    if not api_key:
        raise LLMNotConfiguredError("未配置 LLM_API_KEY：请在 .env 中填写后重试（或手动选择内容形式）。")

    base = settings.llm_api_base.rstrip("/")
    url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    model_name = model or settings.llm_model
    payload: dict[str, Any] = {
        "model": model_name,
        "messages": messages,
        "temperature": temperature,
        "stream": False,
    }
    if max_tokens is not None:
        payload["max_tokens"] = int(max_tokens)
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
            parsed_body = json.loads(body)
            detail = str((parsed_body.get("error") or {}).get("message") or "")[:200]
        except Exception:  # noqa: BLE001
            detail = ""
        raise LLMCallError(f"LLM 请求失败（HTTP {exc.code}）{': ' + detail if detail else ''}") from None
    except Exception as exc:  # noqa: BLE001
        raise LLMCallError(f"LLM 请求失败：{type(exc).__name__}") from None

    try:
        parsed = json.loads(raw)
        choices = parsed.get("choices") or []
        content = choices[0]["message"]["content"]
        if not isinstance(content, str):
            raise TypeError("content is not str")
    except Exception:  # noqa: BLE001
        raise LLMCallError("LLM 响应结构异常（缺少 choices[0].message.content）") from None

    usage = parsed.get("usage") if isinstance(parsed.get("usage"), dict) else {}
    prompt_tokens = usage.get("prompt_tokens")
    completion_tokens = usage.get("completion_tokens")
    total_tokens = usage.get("total_tokens")
    prompt_tokens = int(prompt_tokens) if isinstance(prompt_tokens, (int, float)) and prompt_tokens >= 0 else estimate_messages_tokens(messages)
    completion_tokens = (
        int(completion_tokens) if isinstance(completion_tokens, (int, float)) and completion_tokens >= 0 else estimate_tokens(content)
    )
    total_tokens = int(total_tokens) if isinstance(total_tokens, (int, float)) and total_tokens >= 0 else prompt_tokens + completion_tokens
    return LLMCompletion(
        content=content,
        model=str(parsed.get("model") or model_name),
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=max(total_tokens, prompt_tokens + completion_tokens) if total_tokens < prompt_tokens + completion_tokens else total_tokens,
    )


def chat_completion(
    messages: list[dict[str, str]],
    *,
    settings: Settings | None = None,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    opener: Callable[..., Any] | None = None,
    temperature: float = 0.1,
    max_tokens: int | None = None,
    json_mode: bool = False,
) -> str:
    """兼容旧调用的简洁接口：只返回第一条回复文本。"""
    return chat_completion_full(
        messages,
        settings=settings,
        timeout=timeout,
        opener=opener,
        temperature=temperature,
        max_tokens=max_tokens,
        json_mode=json_mode,
    ).content


__all__ = [
    "DEFAULT_TIMEOUT_SEC",
    "LLMError",
    "LLMNotConfiguredError",
    "LLMCallError",
    "LLMCompletion",
    "estimate_tokens",
    "estimate_messages_tokens",
    "llm_is_configured",
    "chat_completion_full",
    "chat_completion",
]
