"""最小 OpenAI 兼容 Chat Completions 客户端（T2-F3 内容形式初判使用；T5 将统一扩展预算与用量记账）。

仅依赖标准库 urllib；Key 只从 Settings（环境变量）读取，不写入日志或异常信息。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from app.config import Settings, get_settings


class LLMNotConfiguredError(RuntimeError):
    """未配置 LLM_API_KEY，无法调用大模型。"""


class LLMCallError(RuntimeError):
    """LLM 调用失败（网络、HTTP 错误或响应结构异常）。"""


def chat_completion(
    messages: list[dict[str, str]],
    *,
    settings: Settings | None = None,
    timeout: float = 30.0,
) -> str:
    """调用 OpenAI 兼容 /chat/completions，返回第一条回复文本。"""
    settings = settings or get_settings()
    api_key = settings.llm_api_key.get_secret_value().strip()
    if not api_key:
        raise LLMNotConfiguredError("未配置 LLM_API_KEY：请在 .env 中填写后重试（或手动选择内容形式）。")

    base = settings.llm_api_base.rstrip("/")
    url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    payload: dict[str, Any] = {
        "model": settings.llm_model,
        "messages": messages,
        "temperature": 0.1,
        "stream": False,
    }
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
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
            parsed = json.loads(body)
            detail = str((parsed.get("error") or {}).get("message") or "")[:200]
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
        return content
    except Exception:  # noqa: BLE001
        raise LLMCallError("LLM 响应结构异常（缺少 choices[0].message.content）") from None
