"""带引用的评论问答（T6-F6）。

- 上下文：高赞 Top N（默认 30）+ 与问题最相似的评论 Top K（默认 8，按本地哈希向量余弦），合并去重后按 `[C1]…` 编号；
  附聚类簇摘要（label / intent / 条数 / 占比）；
- LLM：`comment_qa_v1` Prompt + JSON 输出（answer / cited_indices / refused），经 `budget.guarded_chat_completion`
  （预算守卫 + llm_usage 记账，purpose=comment_qa）；
- 拒答：无有效评论、模型 refused、引用为空或答案包含「未找到充分依据」→ 统一返回拒答文案且 citations=[]；
- 引用：cited_indices 映射到真实评论（id/platform_comment_id/正文/点赞数/昵称/时间），忽略越界或重复索引。
"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any, Callable

from app import llm as llm_module
from app.analysis import budget
from app.comments import embeddings as embedding_service
from app.comments.clustering import is_effective_comment
from app.config import Settings, get_settings

QA_PROMPT_VERSION = "comment_qa_v1"
QA_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "comment_qa_v1.md"
REFUSAL_TEXT = "在当前评论中未找到充分依据。"
MAX_QUESTION_LEN = 500
MAX_CONTENT_CHARS = 200
MAX_CITATIONS = 8


class CommentQAError(ValueError):
    """评论问答入参不合法。"""


def _load_prompt() -> str:
    try:
        return QA_PROMPT_PATH.read_text(encoding="utf-8")
    except OSError as exc:  # pragma: no cover - 提示词随仓库分发
        raise RuntimeError(f"提示词文件缺失：{QA_PROMPT_PATH}") from exc


def _parse_qa_response(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    if not cleaned.startswith("{"):
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    try:
        parsed = json.loads(cleaned)
    except (json.JSONDecodeError, TypeError):
        raise llm_module.LLMCallError("评论问答输出不是合法 JSON") from None
    if not isinstance(parsed, dict):
        raise llm_module.LLMCallError("评论问答输出不是 JSON 对象")
    answer = str(parsed.get("answer") or "").strip()
    raw_indices = parsed.get("cited_indices")
    indices: list[int] = []
    if isinstance(raw_indices, list):
        for value in raw_indices:
            if isinstance(value, bool):
                continue
            try:
                number = int(value)
            except (TypeError, ValueError):
                continue
            if 1 <= number <= 500 and number not in indices:
                indices.append(number)
    refused = bool(parsed.get("refused"))
    if not answer or refused or not indices or "未找到充分依据" in answer:
        refusal_answer = answer if "未找到充分依据" in answer else REFUSAL_TEXT
        return {"answer": refusal_answer, "indices": [], "refused": True}
    return {"answer": answer[:2000], "indices": indices, "refused": False}


def build_qa_context(
    conn: Any,
    work_id: str,
    question: str,
    *,
    settings: Settings,
    embedder: Any | None = None,
) -> dict[str, Any]:
    """构造问答上下文：高赞 Top N 与问题相似 Top K 的去重并集（按 C 编号）+ 聚类摘要。"""
    rows = conn.execute(
        """
        SELECT id::text, platform_comment_id, author_name, content, digg_count, publish_time,
               intent_label, is_demand, embedding::text, embedded_at
        FROM comments WHERE work_id = %s
        ORDER BY digg_count DESC, publish_time ASC NULLS LAST, platform_comment_id ASC
        """,
        (work_id,),
    ).fetchall()
    comments = [
        {
            "id": r[0],
            "platform_comment_id": r[1],
            "author_name": r[2],
            "content": r[3] or "",
            "digg_count": int(r[4] or 0),
            "publish_time": r[5],
            "intent_label": r[6],
            "is_demand": bool(r[7]),
            "embedding_text": r[8],
            "embedded_at": r[9],
        }
        for r in rows
        if is_effective_comment(r[3])
    ]
    top_n = max(1, int(settings.comment_qa_top_n))
    similar_n = max(0, int(settings.comment_qa_similar_n))
    selected: list[dict[str, Any]] = list(comments[:top_n])
    selected_ids = {item["id"] for item in selected}
    if comments and similar_n > 0:
        embedder = embedder or embedding_service.HashingEmbedder()
        question_vector = embedder.embed([question])[0]
        scored: list[tuple[float, dict[str, Any]]] = []
        to_compute: list[dict[str, Any]] = []
        cached_vectors: dict[str, list[float]] = {}
        for comment in comments:
            cached = embedding_service.parse_vector(comment.get("embedding_text"))
            if cached is not None and len(cached) == embedding_service.EMBEDDING_DIM and comment.get("embedded_at") is not None:
                cached_vectors[comment["id"]] = cached
            else:
                to_compute.append(comment)
        if to_compute:
            computed = embedder.embed([item["content"] for item in to_compute])
            for comment, vector in zip(to_compute, computed):
                cached_vectors[comment["id"]] = vector
        for comment in comments:
            score = embedding_service.cosine(question_vector, cached_vectors.get(comment["id"], []))
            scored.append((score, comment))
        scored.sort(key=lambda pair: (-pair[0], -pair[1]["digg_count"], pair[1]["platform_comment_id"]))
        for score, comment in scored:
            if len(selected) >= top_n + similar_n:
                break
            if comment["id"] in selected_ids:
                continue
            if score <= 0.0:
                break
            selected.append(comment)
            selected_ids.add(comment["id"])
    context_items: list[dict[str, Any]] = []
    for index, comment in enumerate(selected, start=1):
        context_items.append(
            {
                "index": index,
                "tag": f"C{index}",
                "comment_id": comment["id"],
                "platform_comment_id": comment["platform_comment_id"],
                "content": comment["content"],
                "digg_count": comment["digg_count"],
                "author_name": comment["author_name"],
                "publish_time": comment["publish_time"],
                "intent_label": comment["intent_label"],
                "is_demand": comment["is_demand"],
            }
        )
    cluster_rows = conn.execute(
        "SELECT label, intent, comment_count, ratio, label_source FROM comment_clusters WHERE work_id = %s "
        "ORDER BY comment_count DESC, ratio DESC",
        (work_id,),
    ).fetchall()
    clusters = [
        {
            "label": r[0],
            "intent": r[1],
            "comment_count": int(r[2] or 0),
            "ratio": float(r[3]) if r[3] is not None else 0.0,
            "label_source": r[4],
        }
        for r in cluster_rows
    ]
    return {"items": context_items, "clusters": clusters, "effective_total": len(comments)}


def build_qa_messages(question: str, context: dict[str, Any]) -> list[dict[str, str]]:
    cluster_lines = [
        f"- 簇「{item['label']}」（意图 {item['intent']}，{item['comment_count']} 条，占比 {item['ratio'] * 100:.1f}%）"
        for item in context.get("clusters", [])
    ] or ["（暂无聚类摘要）"]
    comment_lines = [
        f"[C{item['index']}]（赞 {item['digg_count']}｜意图 {item['intent_label'] or '未标注'}）{item['content'][:MAX_CONTENT_CHARS]}"
        for item in context.get("items", [])
    ]
    user_content = "\n".join(
        [
            f"用户问题：{question}",
            "",
            "【评论区聚类摘要】",
            *cluster_lines,
            "",
            f"【评论原文（共 {len(comment_lines)} 条，编号 C1…C{len(comment_lines)}）】",
            *comment_lines,
            "",
            "请仅依据以上评论与聚类摘要回答，按 comment_qa_v1 规范输出 JSON。",
        ]
    )
    return [
        {"role": "system", "content": _load_prompt()},
        {"role": "user", "content": user_content},
    ]


def answer_comment_question(
    conn: Any,
    work_id: str,
    question: str,
    *,
    settings: Settings | None = None,
    llm_call: Callable[[list[dict[str, str]]], Any] | None = None,
    embedder: Any | None = None,
    now: Any | None = None,  # noqa: ARG001 - 预留时间参数
) -> dict[str, Any] | None:
    """对单作品评论区提问：返回 answer / refused / citations / usage / context_count；作品不存在返回 None。"""
    try:
        normalized = str(uuid.UUID(str(work_id)))
    except (ValueError, AttributeError, TypeError):
        return None
    exists = conn.execute("SELECT 1 FROM works WHERE id = %s", (normalized,)).fetchone()
    if exists is None:
        return None
    cleaned_question = (question or "").strip()
    if not cleaned_question:
        raise CommentQAError("question 不能为空")
    if len(cleaned_question) > MAX_QUESTION_LEN:
        raise CommentQAError(f"question 不能超过 {MAX_QUESTION_LEN} 个字符")
    settings = settings or get_settings()
    context = build_qa_context(conn, normalized, cleaned_question, settings=settings, embedder=embedder)
    base = {
        "work_id": normalized,
        "question": cleaned_question,
        "prompt_version": QA_PROMPT_VERSION,
        "context_count": len(context["items"]),
    }
    if not context["items"]:
        return {
            **base,
            "answer": REFUSAL_TEXT,
            "refused": True,
            "citations": [],
            "usage": None,
        }
    messages = build_qa_messages(cleaned_question, context)
    usage: dict[str, Any] | None = None
    if llm_call is not None:
        raw = llm_call(messages)
        content = str(getattr(raw, "content", raw))
    else:
        completion = budget.guarded_chat_completion(
            conn,
            messages,
            purpose="comment_qa",
            settings=settings,
            timeout=settings.llm_timeout_sec,
            temperature=0.2,
            json_mode=True,
        )
        content = completion.content
        usage = {
            "model": completion.model,
            "prompt_tokens": completion.prompt_tokens,
            "completion_tokens": completion.completion_tokens,
            "total_tokens": completion.total_tokens,
        }
    parsed = _parse_qa_response(content)
    if parsed["refused"]:
        return {**base, "answer": parsed["answer"], "refused": True, "citations": [], "usage": usage}
    by_index = {item["index"]: item for item in context["items"]}
    citations: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index in parsed["indices"]:
        item = by_index.get(index)
        if item is None or item["comment_id"] in seen:
            continue
        seen.add(item["comment_id"])
        citations.append(
            {
                "index": len(citations) + 1,
                "tag": item["tag"],
                "comment_id": item["comment_id"],
                "platform_comment_id": item["platform_comment_id"],
                "content": item["content"],
                "digg_count": item["digg_count"],
                "author_name": item["author_name"],
                "publish_time": item["publish_time"],
            }
        )
        if len(citations) >= MAX_CITATIONS:
            break
    if not citations:
        return {**base, "answer": REFUSAL_TEXT, "refused": True, "citations": [], "usage": usage}
    return {**base, "answer": parsed["answer"], "refused": False, "citations": citations, "usage": usage}


__all__ = [
    "QA_PROMPT_VERSION",
    "REFUSAL_TEXT",
    "CommentQAError",
    "build_qa_context",
    "build_qa_messages",
    "answer_comment_question",
]
