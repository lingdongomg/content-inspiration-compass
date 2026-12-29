"""评论聚类 / 8 类意图标注 / 需求清单（T6-F3/F4）。

流水线：
1. 取作品全部有效评论（去空白与纯标点，≥2 个有效字符）；
2. 本地哈希向量（复用 comments.embedding 缓存列；未嵌入的补算并写回）；
3. 球面 KMeans（确定性最远点初始化，自动 K = min(max_k, max(2, round(sqrt(n/2))))）；
4. 每簇标注：LLM 可用且预算允许时调用 `comment_cluster_v1`（每簇一次，最多 8 条代表评论）；
   否则/失败时降级为规则（多数规则意图 + jieba 关键词标签），`label_source` 区分 `llm / rule`；
5. 回写评论：所有评论 cluster_id；高赞（digg_count ≥ comment_high_like_threshold）且簇由 LLM 标注 →
   intent_label 取簇意图、intent_label_method='llm'；其余（含全部中低赞）仅走规则 → intent_label_method='rule'；
6. 抽需求清单（is_demand 评论按需求类型 + jieba 词集 Jaccard ≥ 0.5 聚合，代表评论为最高赞）；
7. 刷新神评标记与作品聚类状态。
"""

from __future__ import annotations

import json
import logging
import math
import re
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app import llm as llm_module
from app.analysis import budget
from app.comments import embeddings as embedding_service
from app.comments import service as comment_service
from app.config import Settings, get_settings
from app.jobs.handlers import HandlerResult, PermanentJobError
from app.jobs.queue import JobRow, ensure_utc

logger = logging.getLogger("tracklens.comment_cluster")

CLUSTER_PROMPT_VERSION = "comment_cluster_v1"
CLUSTER_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "comment_cluster_v1.md"
DEMAND_SIMILARITY_THRESHOLD = 0.5
MAX_DEMANDS = 20
MAX_SAMPLES_FOR_LLM = 8

_STOPWORDS = frozenset(
    "的 了 是 我 你 他 她 它 我们 你们 他们 这 那 就 都 也 很 还 在 有 和 与 及 吗 呢 吧 啊 呀 哈 一个 这个 那个 什么 怎么 可以 没有 不是 真的 知道 觉得 因为 所以 但是 如果 就是 然后 还是 已经 一下 一些 这样 那样".split()
)
# 规则簇标签/需求词集噪声过滤：抖音表情文本（如 [捂脸][微笑]）、口语疑问/互动填充词；
# 另外过滤形如 8e6 / 8ee6 的型号缩写噪声（数字+1~2 个字母+数字），避免规则标签出现不可读 token。
_EMOJI_BRACKET_RE = re.compile(r"\[[^\[\]\s]{1,12}\]")
_LABEL_FILLER_WORDS = frozenset(
    "怎么样 为什么 为啥 如何 哪些 哪个 哪里 能不能 可不可以 有没有 是不是 总结 课代表 豆包 "
    "捂脸 微笑 流泪 呲牙 大笑 泣不成声 发呆 灵机一动 思考 鼓掌 比心 给跪了 来看我 加油 玫瑰 爱心 奋斗 狗头 调皮 偷笑 害羞 难过 委屈 可怜 疑问 机智 打call 嘿哈 小鼓掌 捂脸哭 抠鼻 擦汗 翻白眼".split()
)
_MODEL_SHORTHAND_RE = re.compile(r"^\d+[a-z]{1,2}\d+$")
_TOKEN_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]+")


# --------------------------------------------------------------------------- 文本工具


def is_effective_comment(content: str | None) -> bool:
    """有效评论：去除空白与标点后至少 2 个字符（过滤「。」「1」等无信息噪声）。"""
    cleaned = "".join(_TOKEN_RE.findall(content or ""))
    return len(cleaned) >= 2


def tokenize(text: str) -> list[str]:
    cleaned = _EMOJI_BRACKET_RE.sub(" ", text or "")
    try:
        import jieba

        words = [word.strip().lower() for word in jieba.cut(cleaned)]
    except Exception:  # pragma: no cover - jieba 为必需依赖，此分支仅兜底
        words = [token.lower() for token in _TOKEN_RE.findall(cleaned)]
    return [
        w
        for w in words
        if len(w) >= 2
        and w not in _STOPWORDS
        and w not in _LABEL_FILLER_WORDS
        and not w.isdigit()
        and not _MODEL_SHORTHAND_RE.match(w)
    ]


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


# --------------------------------------------------------------------------- 球面 KMeans


def kmeans_spherical(vectors: list[list[float]], k: int, *, max_iter: int = 20) -> list[int]:
    """确定性球面 KMeans：返回与 vectors 等长的簇编号列表（编号 0..k'-1，连续）。"""
    n = len(vectors)
    if n == 0:
        return []
    k = max(1, min(int(k), n))
    centroids: list[list[float]] = [vectors[0]]
    while len(centroids) < k:
        best_index, best_distance = None, -1.0
        for index, vector in enumerate(vectors):
            distance = min(1.0 - embedding_service.cosine(vector, centroid) for centroid in centroids)
            if distance > best_distance:
                best_distance, best_index = distance, index
        if best_index is None or best_distance <= 1e-9:
            break
        centroids.append(vectors[best_index])
    dim = len(vectors[0])
    assignments: list[int] = []
    for _ in range(max_iter):
        next_assignments = [
            max(range(len(centroids)), key=lambda ci: embedding_service.cosine(vector, centroids[ci]))
            for vector in vectors
        ]
        if next_assignments == assignments:
            break
        assignments = next_assignments
        new_centroids: list[list[float]] = []
        for ci in range(len(centroids)):
            members = [vectors[i] for i, assigned in enumerate(assignments) if assigned == ci]
            if not members:
                new_centroids.append(centroids[ci])
                continue
            mean = [sum(member[d] for member in members) / len(members) for d in range(dim)]
            norm = math.sqrt(sum(value * value for value in mean)) or 1.0
            new_centroids.append([value / norm for value in mean])
        centroids = new_centroids
    used = sorted(set(assignments))
    remap = {old: new for new, old in enumerate(used)}
    return [remap[item] for item in assignments]


# --------------------------------------------------------------------------- 嵌入缓存


def _load_comments(conn: Any, work_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id::text, platform_comment_id, parent_id, author_name, content, digg_count, publish_time,
               embedding::text, embedded_at, intent_label, is_demand
        FROM comments WHERE work_id = %s
        ORDER BY digg_count DESC, publish_time ASC NULLS LAST, platform_comment_id ASC
        """,
        (work_id,),
    ).fetchall()
    return [
        {
            "id": row[0],
            "platform_comment_id": row[1],
            "parent_id": row[2],
            "author_name": row[3],
            "content": row[4] or "",
            "digg_count": int(row[5] or 0),
            "publish_time": row[6],
            "embedding_text": row[7],
            "embedded_at": row[8],
        }
        for row in rows
    ]


def ensure_embeddings(
    conn: Any,
    comments: list[dict[str, Any]],
    *,
    embedder: Any | None = None,
    now: datetime | None = None,
) -> dict[str, list[float]]:
    """返回 id→向量：已有缓存（embedded_at 非空且向量可解析）直接复用，缺失的补算并写回列。"""
    current = ensure_utc(now)
    embedder = embedder or embedding_service.HashingEmbedder()
    vectors: dict[str, list[float]] = {}
    to_compute: list[dict[str, Any]] = []
    for comment in comments:
        cached = embedding_service.parse_vector(comment.get("embedding_text"))
        if cached is not None and comment.get("embedded_at") is not None and len(cached) == embedding_service.EMBEDDING_DIM:
            vectors[comment["id"]] = cached
        else:
            to_compute.append(comment)
    if to_compute:
        computed = embedder.embed([item["content"] for item in to_compute])
        for comment, vector in zip(to_compute, computed):
            vectors[comment["id"]] = vector
            conn.execute(
                "UPDATE comments SET embedding = %s::vector, embedded_at = %s WHERE id = %s",
                (embedding_service.format_vector(vector), current, comment["id"]),
            )
    return vectors


# --------------------------------------------------------------------------- 簇标注


def _cluster_label_rule(members: list[dict[str, Any]]) -> dict[str, Any]:
    counts = Counter(comment_service.classify_intent_rule(member["content"])[0] for member in members)
    intent = max(counts.items(), key=lambda item: (item[1], -comment_service.INTENTS.index(item[0])))[0] if counts else "other"
    token_counts: Counter[str] = Counter()
    for member in members:
        token_counts.update(set(tokenize(member["content"])))
    keywords = [word for word, _ in token_counts.most_common(2)]
    label = "·".join(keywords) if keywords else comment_service.INTENT_LABELS.get(intent, "其他")
    summary = f"共 {len(members)} 条评论，多为「{comment_service.INTENT_LABELS.get(intent, intent)}」类表达"
    return {"label": label[:20], "intent": intent, "summary": summary, "label_source": "rule"}


def _load_cluster_prompt() -> str:
    try:
        return CLUSTER_PROMPT_PATH.read_text(encoding="utf-8")
    except OSError:
        raise PermanentJobError(f"提示词文件缺失：{CLUSTER_PROMPT_PATH}") from None


def _parse_cluster_label(text: str) -> dict[str, Any] | None:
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
        return None
    if not isinstance(parsed, dict):
        return None
    intent = parsed.get("intent")
    if intent not in comment_service.INTENTS:
        intent = "other"
    label = str(parsed.get("label") or "").strip()[:50] or comment_service.INTENT_LABELS.get(intent, "其他")
    summary = str(parsed.get("summary") or "").strip()[:300]
    return {"label": label, "intent": intent, "summary": summary, "label_source": "llm"}


def label_cluster_llm(
    conn: Any,
    members: list[dict[str, Any]],
    *,
    settings: Settings,
    llm_call: Callable[[list[dict[str, str]]], Any] | None = None,
) -> dict[str, Any] | None:
    """对单个簇调用 LLM 标注（每簇一次，代表样本 ≤8 条）；任何失败/未配置返回 None 由调用方降级规则。"""
    if llm_call is None and not llm_module.llm_is_configured(settings):
        return None
    samples = sorted(members, key=lambda item: (-int(item["digg_count"]), item["platform_comment_id"]))[:MAX_SAMPLES_FOR_LLM]
    lines = [f"- [{index + 1}]（赞 {item['digg_count']}）{item['content'][:150]}" for index, item in enumerate(samples)]
    messages = [
        {"role": "system", "content": _load_cluster_prompt()},
        {
            "role": "user",
            "content": "聚类簇：共 {count} 条评论，以下为点赞最高的 {shown} 条代表评论：\n{lines}".format(
                count=len(members), shown=len(samples), lines="\n".join(lines)
            ),
        },
    ]
    try:
        if llm_call is not None:
            raw = llm_call(messages)
            content = str(getattr(raw, "content", raw))
        else:
            completion = budget.guarded_chat_completion(
                conn,
                messages,
                purpose="comment_cluster",
                settings=settings,
                timeout=settings.llm_timeout_sec,
                temperature=0.1,
                json_mode=True,
            )
            content = completion.content
    except (llm_module.LLMNotConfiguredError, budget.BudgetExceededError, llm_module.LLMCallError) as exc:
        logger.warning(
            "comment_cluster.llm_unavailable",
            extra={"event": "comment_cluster_llm_unavailable", "error": type(exc).__name__},
        )
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "comment_cluster.llm_error",
            extra={"event": "comment_cluster_llm_error", "error": type(exc).__name__},
        )
        return None
    return _parse_cluster_label(content)


# --------------------------------------------------------------------------- 需求清单


def extract_demands(conn: Any, work_id: str) -> list[dict[str, Any]]:
    """由 is_demand 评论聚合需求条目（需求类型 + 词集 Jaccard ≥ 0.5），覆盖旧结果。"""
    rows = conn.execute(
        """
        SELECT id::text, platform_comment_id, content, digg_count
        FROM comments WHERE work_id = %s AND is_demand = true
        ORDER BY digg_count DESC, publish_time ASC NULLS LAST, platform_comment_id ASC
        """,
        (work_id,),
    ).fetchall()
    candidates = [
        {"id": row[0], "platform_comment_id": row[1], "content": (row[2] or "").strip(), "digg_count": int(row[3] or 0)}
        for row in rows
    ]
    groups: list[dict[str, Any]] = []
    for candidate in candidates:
        tokens = set(tokenize(candidate["content"]))
        demand_type = comment_service.demand_type_rule(candidate["content"])
        target = None
        for group in groups:
            if group["demand_type"] != demand_type:
                continue
            if _jaccard(tokens, group["tokens"]) >= DEMAND_SIMILARITY_THRESHOLD:
                target = group
                break
        if target is None:
            groups.append(
                {
                    "demand_type": demand_type,
                    "tokens": tokens,
                    "members": [candidate],
                    "representative": candidate,
                }
            )
        else:
            target["members"].append(candidate)
    groups.sort(key=lambda group: (-len(group["members"]), -int(group["representative"]["digg_count"]), group["representative"]["platform_comment_id"]))
    groups = groups[:MAX_DEMANDS]
    with conn.transaction():
        conn.execute("DELETE FROM comment_demands WHERE work_id = %s", (work_id,))
        for group in groups:
            representative = group["representative"]
            member_ids = [member["id"] for member in group["members"]]
            text = representative["content"][:120]
            conn.execute(
                """
                INSERT INTO comment_demands
                    (work_id, demand_text, demand_type, mention_count, representative_comment_id, comment_ids, generation_method)
                VALUES (%s, %s, %s, %s, %s, %s::uuid[], 'rule')
                """,
                (work_id, text, group["demand_type"], len(group["members"]), representative["id"], member_ids),
            )
    return [
        {
            "demand_text": group["representative"]["content"][:120],
            "demand_type": group["demand_type"],
            "mention_count": len(group["members"]),
            "representative_comment_id": group["representative"]["id"],
        }
        for group in groups
    ]


# --------------------------------------------------------------------------- 聚类任务


def _mark_cluster_failed(conn: Any, work_id: str, reason: str) -> None:
    try:
        conn.execute(
            "UPDATE works SET comment_cluster_status = 'failed', comment_cluster_error = %s WHERE id = %s",
            (reason[:1000], work_id),
        )
    except Exception:  # noqa: BLE001
        logger.exception("comment_cluster.mark_failed_error", extra={"event": "comment_cluster_mark_failed_error", "work_id": work_id})


def run_comment_cluster(
    conn: Any,
    job: JobRow,
    *,
    settings: Settings | None = None,
    llm_call: Callable[[list[dict[str, str]]], Any] | None = None,
    embedder: Any | None = None,
    now: datetime | None = None,
) -> HandlerResult:
    """comment_cluster 任务：嵌入 → 聚类 → LLM/规则簇标注 → 回写评论 → 需求清单 → 神评刷新。"""
    current = ensure_utc(now)
    settings = settings or get_settings()
    try:
        work_id = str(uuid.UUID(str(job.target_id)))
    except (ValueError, AttributeError, TypeError):
        raise PermanentJobError(f"comment_cluster job has invalid target_id: {job.target_id!r}") from None
    exists = conn.execute("SELECT 1 FROM works WHERE id = %s", (work_id,)).fetchone()
    if exists is None:
        raise PermanentJobError(f"work not found: {work_id}")
    conn.execute("UPDATE works SET comment_cluster_status = 'running', comment_cluster_error = NULL WHERE id = %s", (work_id,))
    try:
        comments = _load_comments(conn, work_id)
        effective = [item for item in comments if is_effective_comment(item["content"])]
        high_like_threshold = int(settings.comment_high_like_threshold)

        # 非有效评论：仅规则标注，不归簇
        non_effective_updates: list[tuple[Any, ...]] = []
        for item in comments:
            if is_effective_comment(item["content"]):
                continue
            intent, is_demand = comment_service.classify_intent_rule(item["content"])
            non_effective_updates.append((intent, is_demand, item["id"]))

        total = len(effective)
        cluster_infos: list[dict[str, Any]] = []
        comment_cluster_assign: dict[str, int] = {}
        vectors: dict[str, list[float]] = {}
        if total > 0:
            vectors = ensure_embeddings(conn, effective, embedder=embedder, now=current)
            max_k = max(1, int(settings.comment_cluster_max_k))
            if total < 3:
                k = 1
            else:
                k = min(max_k, max(2, int(round(math.sqrt(total / 2)))))
            order_vectors = [vectors[item["id"]] for item in effective]
            assignments = kmeans_spherical(order_vectors, k)
            for index, item in enumerate(effective):
                comment_cluster_assign[item["id"]] = assignments[index]
            group_count = max(assignments) + 1 if assignments else 0
            for cluster_index in range(group_count):
                members = [effective[i] for i, assigned in enumerate(assignments) if assigned == cluster_index]
                if not members:
                    continue
                members_sorted = sorted(members, key=lambda item: (-int(item["digg_count"]), item["platform_comment_id"]))
                rule_info = _cluster_label_rule(members_sorted)
                info = dict(rule_info)
                if llm_call is not None or llm_module.llm_is_configured(settings):
                    labelled = label_cluster_llm(conn, members_sorted, settings=settings, llm_call=llm_call)
                    if labelled is not None:
                        info = labelled
                info.update(
                    {
                        "index": cluster_index,
                        "members": members_sorted,
                        "sample_ids": [member["id"] for member in members_sorted[:3]],
                    }
                )
                cluster_infos.append(info)

        # 比率（保证合计 = 1.0000）
        ratios: list[float] = []
        running = 0.0
        for position, info in enumerate(cluster_infos):
            if position == len(cluster_infos) - 1:
                ratio = round(1.0 - running, 4)
            else:
                ratio = round(len(info["members"]) / total, 4) if total else 0.0
                running += ratio
            ratios.append(ratio)

        model_name = settings.llm_model if any(info["label_source"] == "llm" for info in cluster_infos) else None
        with conn.transaction():
            conn.execute("UPDATE comments SET cluster_id = NULL WHERE work_id = %s", (work_id,))
            conn.execute("DELETE FROM comment_clusters WHERE work_id = %s", (work_id,))
            cluster_rows: list[tuple[str, dict[str, Any]]] = []
            for position, info in enumerate(cluster_infos):
                row = conn.execute(
                    """
                    INSERT INTO comment_clusters
                        (work_id, label, summary, intent, comment_count, ratio, sample_comment_ids, model, label_source)
                    VALUES (%s, %s, %s, %s, %s, %s, %s::uuid[], %s, %s)
                    RETURNING id::text
                    """,
                    (
                        work_id,
                        info["label"],
                        info["summary"],
                        info["intent"],
                        len(info["members"]),
                        ratios[position],
                        info["sample_ids"],
                        model_name if info["label_source"] == "llm" else None,
                        info["label_source"],
                    ),
                ).fetchone()
                cluster_rows.append((str(row[0]), info))
            updates: list[tuple[Any, ...]] = []
            for cluster_id, info in cluster_rows:
                for member in info["members"]:
                    content = member["content"]
                    if int(member["digg_count"]) >= high_like_threshold and info["label_source"] == "llm":
                        intent = info["intent"]
                        is_demand = intent in comment_service.DEMAND_INTENTS
                        method = "llm"
                    else:
                        intent, is_demand = comment_service.classify_intent_rule(content)
                        method = "rule"
                    updates.append((cluster_id, intent, method, is_demand, member["id"]))
            for intent, is_demand, comment_id in non_effective_updates:
                updates.append((None, intent, "rule", is_demand, comment_id))
            if updates:
                with conn.cursor() as cur:
                    cur.executemany(
                        "UPDATE comments SET cluster_id = %s, intent_label = %s, intent_label_method = %s, "
                        "is_demand = %s WHERE id = %s",
                        updates,
                    )
            conn.execute(
                """
                UPDATE works SET comment_cluster_status = 'done', comment_cluster_error = NULL, comment_cluster_at = %s
                WHERE id = %s
                """,
                (current, work_id),
            )

        comment_service.recompute_top_comments(conn, work_id, ratio=settings.comment_top_ratio)
        demands = extract_demands(conn, work_id)
        llm_clusters = sum(1 for info in cluster_infos if info["label_source"] == "llm")
        info = {
            "work_id": work_id,
            "total_comments": len(comments),
            "effective_comments": total,
            "clusters": len(cluster_infos),
            "llm_clusters": llm_clusters,
            "rule_clusters": len(cluster_infos) - llm_clusters,
            "high_like_threshold": high_like_threshold,
            "demands": len(demands),
            "prompt_version": CLUSTER_PROMPT_VERSION,
        }
        logger.info("comment_cluster.done", extra={"event": "comment_cluster_done", **info})
        return HandlerResult(items_count=total, request_info={"comment_cluster": info})
    except PermanentJobError:
        raise
    except Exception as exc:  # noqa: BLE001
        reason = f"comment_cluster_failed: {type(exc).__name__}: {exc}"
        _mark_cluster_failed(conn, work_id, reason)
        raise PermanentJobError(reason[:1000]) from None


# --------------------------------------------------------------------------- 洞察聚合


def get_comment_insights(conn: Any, work_id: str, *, settings: Settings | None = None) -> dict[str, Any] | None:
    """评论洞察聚合：状态/计量 + 意图分布 + 聚类（含样本与代表评论）+ 神评 + 需求清单。"""
    settings = settings or get_settings()
    status = comment_service.get_comment_status(conn, work_id)
    if status is None:
        return None
    rows = conn.execute(
        """
        SELECT id::text, platform_comment_id, parent_id, author_name, content, digg_count, reply_count,
               ip_location, publish_time, is_author_reply, intent_label, intent_label_method, is_demand,
               is_top_comment, quote_mark, cluster_id::text
        FROM comments WHERE work_id = %s
        """,
        (work_id,),
    ).fetchall()
    comments = [
        {
            "id": r[0], "platform_comment_id": r[1], "parent_id": r[2], "author_name": r[3], "content": r[4],
            "digg_count": int(r[5] or 0), "reply_count": int(r[6] or 0), "ip_location": r[7], "publish_time": r[8],
            "is_author_reply": bool(r[9]), "intent_label": r[10], "intent_label_method": r[11] or "rule",
            "is_demand": bool(r[12]), "is_top_comment": bool(r[13]), "quote_mark": r[14], "cluster_id": r[15],
        }
        for r in rows
    ]
    effective = [c for c in comments if is_effective_comment(c["content"])]
    effective_main = [c for c in effective if c["parent_id"] is None]
    main_all = [c for c in comments if c["parent_id"] is None]
    replies = [c for c in comments if c["parent_id"] is not None]

    total_effective = len(effective)
    intent_counts: Counter[str] = Counter(c["intent_label"] or "other" for c in effective)
    intent_distribution = [
        {
            "intent": intent,
            "label": comment_service.INTENT_LABELS[intent],
            "count": int(intent_counts.get(intent, 0)),
            "ratio": round(intent_counts.get(intent, 0) / total_effective, 4) if total_effective else 0.0,
        }
        for intent in comment_service.INTENTS
    ]
    method_counts = Counter(c["intent_label_method"] for c in effective)
    demand_main_count = sum(1 for c in effective_main if c["is_demand"])
    demand_density = round(demand_main_count / len(effective_main), 4) if effective_main else None
    top_comments = [c for c in comments if c["is_top_comment"]]
    top_rate = round(len(top_comments) / len(main_all), 4) if main_all else None

    cluster_rows = conn.execute(
        """
        SELECT id::text, label, summary, intent, comment_count, ratio, sample_comment_ids, model, label_source, created_at
        FROM comment_clusters WHERE work_id = %s
        ORDER BY comment_count DESC, ratio DESC, id
        """,
        (work_id,),
    ).fetchall()
    comment_by_id = {c["id"]: c for c in comments}
    clusters: list[dict[str, Any]] = []
    for row in cluster_rows:
        sample_ids = [str(item) for item in (row[6] or [])]
        samples = [
            {
                "id": cid,
                "platform_comment_id": comment_by_id[cid]["platform_comment_id"],
                "content": comment_by_id[cid]["content"],
                "digg_count": comment_by_id[cid]["digg_count"],
                "author_name": comment_by_id[cid]["author_name"],
                "intent_label": comment_by_id[cid]["intent_label"],
                "intent_label_method": comment_by_id[cid]["intent_label_method"],
                "is_demand": comment_by_id[cid]["is_demand"],
            }
            for cid in sample_ids
            if cid in comment_by_id
        ]
        members = [c for c in comments if c["cluster_id"] == row[0]]
        representative = max(members, key=lambda c: (c["digg_count"], -len(c["platform_comment_id"]))) if members else None
        clusters.append(
            {
                "id": row[0],
                "label": row[1],
                "summary": row[2],
                "intent": row[3],
                "intent_label": comment_service.INTENT_LABELS.get(row[3] or "", None),
                "comment_count": int(row[4]),
                "ratio": float(row[5]) if row[5] is not None else 0.0,
                "sample_comment_ids": sample_ids,
                "samples": samples,
                "representative": (
                    {
                        "id": representative["id"],
                        "platform_comment_id": representative["platform_comment_id"],
                        "content": representative["content"],
                        "digg_count": representative["digg_count"],
                    }
                    if representative
                    else None
                ),
                "model": row[7],
                "label_source": row[8],
                "created_at": row[9],
            }
        )

    demand_rows = conn.execute(
        """
        SELECT d.id::text, d.demand_text, d.demand_type, d.mention_count, d.representative_comment_id::text,
               d.comment_ids, d.generation_method, d.created_at, rep.platform_comment_id
        FROM comment_demands d LEFT JOIN comments rep ON rep.id = d.representative_comment_id
        WHERE d.work_id = %s
        ORDER BY d.mention_count DESC, d.created_at ASC
        """,
        (work_id,),
    ).fetchall()
    demands: list[dict[str, Any]] = []
    for row in demand_rows:
        member_ids = [str(item) for item in (row[5] or [])]
        members = [comment_by_id[cid] for cid in member_ids if cid in comment_by_id]
        demands.append(
            {
                "id": row[0],
                "demand_text": row[1],
                "demand_type": row[2],
                "demand_type_label": comment_service.DEMAND_TYPE_LABELS.get(row[2], row[2]),
                "mention_count": int(row[3]),
                "representative_comment_id": row[4],
                "representative_platform_comment_id": row[8],
                "comment_ids": member_ids,
                "sample_comments": [
                    {
                        "id": c["id"],
                        "platform_comment_id": c["platform_comment_id"],
                        "content": c["content"],
                        "digg_count": c["digg_count"],
                        "author_name": c["author_name"],
                    }
                    for c in members[:5]
                ],
                "generation_method": row[6],
                "created_at": row[7],
            }
        )

    top_comment_items = sorted(
        (
            {
                "id": c["id"],
                "platform_comment_id": c["platform_comment_id"],
                "author_name": c["author_name"],
                "content": c["content"],
                "digg_count": c["digg_count"],
                "reply_count": c["reply_count"],
                "publish_time": c["publish_time"],
                "quote_mark": c["quote_mark"],
                "intent_label": c["intent_label"],
                "intent_label_method": c["intent_label_method"],
            }
            for c in top_comments
        ),
        key=lambda c: (-c["digg_count"], c["platform_comment_id"]),
    )
    return {
        **status,
        "counts": {
            "total": len(comments),
            "main": len(main_all),
            "replies": len(replies),
            "effective_total": total_effective,
            "effective_main": len(effective_main),
            "high_like_threshold": int(settings.comment_high_like_threshold),
        },
        "metrics": {
            "demand_density": demand_density,
            "demand_main_count": demand_main_count,
            "top_comment_count": len(top_comments),
            "top_comment_rate": top_rate,
            "top_ratio": float(settings.comment_top_ratio),
            "label_methods": {
                "rule": int(method_counts.get("rule", 0)),
                "llm": int(method_counts.get("llm", 0)),
            },
        },
        "intent_distribution": intent_distribution,
        "clusters": clusters,
        "top_comments": top_comment_items,
        "demands": demands,
        "prompts": {"cluster": CLUSTER_PROMPT_VERSION},
    }


__all__ = [
    "CLUSTER_PROMPT_VERSION",
    "is_effective_comment",
    "tokenize",
    "kmeans_spherical",
    "ensure_embeddings",
    "label_cluster_llm",
    "extract_demands",
    "run_comment_cluster",
    "get_comment_insights",
]
