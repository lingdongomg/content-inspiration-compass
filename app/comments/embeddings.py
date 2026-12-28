"""本地文本向量化（T6-F3）：零依赖字符 n-gram 哈希向量（1024 维，L2 归一化）。

- 默认后端 `hashing`：确定性、本地计算、无模型下载；对短中文评论的相似度检索与聚类足够；
- 维度固定 1024 与 comments.embedding vector(1024) 对齐；
- 预留 `Embedder` 协议，后续可替换为 bge-small-zh 等本地模型（需同步改列维度或做投影）。
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from typing import Protocol

EMBEDDING_DIM = 1024
_CLEAN_RE = re.compile(r"[\s\W_]+", re.UNICODE)


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _normalize(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text or "").lower()
    return _CLEAN_RE.sub(" ", normalized).strip()


class HashingEmbedder:
    """字符 1-gram（权重 0.5）+ 2-gram（权重 1.0）哈希到 1024 维并做 L2 归一化。"""

    def __init__(self, dim: int = EMBEDDING_DIM) -> None:
        self.dim = dim

    def embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self.dim
        cleaned = _normalize(text)
        compact = cleaned.replace(" ", "")
        if not compact:
            return vector
        grams: list[tuple[str, float]] = []
        for ch in compact:
            grams.append((ch, 0.5))
        for i in range(len(compact) - 1):
            grams.append((compact[i : i + 2], 1.0))
        for gram, weight in grams:
            digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "big") % self.dim
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[index] += sign * weight
        norm = math.sqrt(sum(value * value for value in vector))
        if norm <= 0:
            return vector
        return [round(value / norm, 6) for value in vector]

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_one(text) for text in texts]


_DEFAULT_EMBEDDER = HashingEmbedder()


def embed_texts(texts: list[str], embedder: Embedder | None = None) -> list[list[float]]:
    return (embedder or _DEFAULT_EMBEDDER).embed(texts)


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def format_vector(vector: list[float]) -> str:
    return "[" + ",".join(f"{value:.6f}" for value in vector) + "]"


def parse_vector(text: str | None) -> list[float] | None:
    if not text:
        return None
    raw = text.strip()
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    if not raw:
        return None
    try:
        return [float(part) for part in raw.split(",")]
    except ValueError:
        return None


__all__ = [
    "EMBEDDING_DIM",
    "Embedder",
    "HashingEmbedder",
    "embed_texts",
    "cosine",
    "format_vector",
    "parse_vector",
]
