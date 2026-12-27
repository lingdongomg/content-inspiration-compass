"""内容形式 AI 初判：提示词构造与严格 JSON 解析（T2-F3）。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROMPT_VERSION = "account_form_v1"
_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "account_form_v1.md"

FORM_TAGS: tuple[str, ...] = ("口播", "剧情", "图文", "测评", "教程", "vlog", "切片", "混剪")
FORM_TAG_PREFIX = "内容形式·"
LOW_CONFIDENCE_THRESHOLD = 0.6


class FormClassificationError(ValueError):
    """LLM 输出无法解析为合法的内容形式建议。"""


@dataclass(frozen=True)
class FormSuggestion:
    form: str
    confidence: float
    reason: str

    @property
    def low_confidence(self) -> bool:
        return self.confidence < LOW_CONFIDENCE_THRESHOLD


def load_form_prompt() -> str:
    return _PROMPT_PATH.read_text(encoding="utf-8")


def build_form_messages(profile: dict[str, Any], works: list[dict[str, Any]]) -> list[dict[str, str]]:
    """构造 LLM 消息：system 为版本化提示词；user 为账号简介 + 最近作品摘要。"""
    lines = [
        f"账号昵称：{profile.get('nickname') or '未知'}",
        f"抖音号：{profile.get('douyin_id') or '未知'}",
        f"粉丝数：{profile.get('followers') if profile.get('followers') is not None else '未知'}",
        f"简介：{profile.get('bio') or '（无）'}",
        "",
        f"最近作品（{len(works)} 条）：",
    ]
    for index, work in enumerate(works, start=1):
        kind = work.get("work_type") or "unknown"
        title = (work.get("title") or work.get("description") or "").strip().replace("\n", " ")[:80]
        tags = " ".join(work.get("hashtags") or [])[:60]
        lines.append(f"{index}. [{kind}] {title}" + (f" #{tags}" if tags else ""))
    if not works:
        lines.append("（暂无作品数据）")
    return [
        {"role": "system", "content": load_form_prompt()},
        {"role": "user", "content": "\n".join(lines)},
    ]


def _extract_json_object(text: str) -> str | None:
    cleaned = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fenced:
        return fenced.group(1)
    start = cleaned.find("{")
    if start == -1:
        return None
    decoder = json.JSONDecoder()
    try:
        _, end = decoder.raw_decode(cleaned, start)
    except json.JSONDecodeError:
        return None
    return cleaned[start:end]


def parse_form_response(text: str) -> FormSuggestion:
    """解析并校验 LLM 返回（仅接受 8 种内容形式、confidence ∈ [0,1]）。"""
    raw = _extract_json_object(text or "")
    if raw is None:
        raise FormClassificationError("模型输出不是合法 JSON 对象")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise FormClassificationError("模型输出 JSON 解析失败") from exc
    if not isinstance(data, dict):
        raise FormClassificationError("模型输出必须是 JSON 对象")
    form = str(data.get("form") or "").strip()
    if form not in FORM_TAGS:
        raise FormClassificationError(f"模型输出的内容形式不在允许列表内：{form!r}")
    raw_conf = data.get("confidence")
    try:
        confidence = float(raw_conf)
    except (TypeError, ValueError):
        raise FormClassificationError("confidence 必须是 0–1 的数字") from None
    if not (0.0 <= confidence <= 1.0):
        raise FormClassificationError("confidence 超出 [0,1] 范围")
    reason = str(data.get("reason") or "").strip()[:200]
    return FormSuggestion(form=form, confidence=round(confidence, 3), reason=reason)
