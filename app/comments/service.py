"""评论区挖掘基础服务（T6-F1/F2/F5）：主评论采集、状态与配额、
自动入队触发、评论列表/筛选、导出（CSV/XLSX + 脱敏）、神评标记与金句标记、规则意图分类。
"""

from __future__ import annotations

import csv
import io
import logging
import math
import re
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.collectors import CollectorError, CapabilityNotConfiguredError, get_registry
from app.collectors.base import CAP_COMMENTS
from app.collectors.models import CommentItem
from app.config import Settings, get_settings
from app.jobs import queue
from app.jobs.handlers import HandlerResult, PermanentJobError
from app.jobs.queue import JobRow, ensure_utc

logger = logging.getLogger("tracklens.comments")
SHANGHAI = ZoneInfo("Asia/Shanghai")

INTENTS = ("demand", "question", "resonance", "critique", "meme", "link_request", "info", "other")
INTENT_LABELS: dict[str, str] = {
    "demand": "需求",
    "question": "追问",
    "resonance": "共鸣/故事",
    "critique": "质疑/反对",
    "meme": "玩梗",
    "link_request": "求链接",
    "info": "补充信息",
    "other": "其他",
}
DEMAND_INTENTS = ("demand", "link_request")
DEMAND_TYPE_LABELS: dict[str, str] = {
    "tutorial": "求教程",
    "link": "求链接",
    "review": "求测评/推荐",
    "same_style": "求同款",
    "reason": "问原因",
    "other": "其他需求",
}
MAX_COMMENT_PAGE_SIZE = 100
MAX_EXPORT_ROWS = 5000

# --------------------------------------------------------------------------- 规则意图分类


_LINK_PATTERNS = re.compile(r"链接|哪里买|在哪买|哪买|哪能买|求地址|购买渠道|店铺|小黄车|橱窗|求个链接|发个链接|地址发")
_TUTORIAL_PATTERNS = re.compile(r"求教程|出教程|出个教程|教程|怎么做|怎么弄|怎么调|怎么学|怎么修|步骤|配方|手把手|教一下")
_REVIEW_PATTERNS = re.compile(r"求测评|测评|推荐|哪个好|怎么选|值不值|踩雷|避雷|哪款|好不好用|好用吗|求推荐")
_SAME_PATTERNS = re.compile(r"同款|求同款|链接同款")
_REASON_PATTERNS = re.compile(r"为什么|为啥|凭什么|怎么做到|原理|啥原因|什么原因")
_DEMAND_PATTERNS = re.compile(r"求|想要|希望|能不能出|出一期|安排|蹲|催更|求更|有没有|谁能|求问")
_QUESTION_PATTERNS = re.compile(r"[?？]|吗$|呢$|怎么|如何|为什么|为啥|能不能|可不可以|有没有|多少|哪里|哪个|是否|什么")
_CRITIQUE_PATTERNS = re.compile(r"假的|骗人|智商税|割韭菜|别买|不推荐|不同意|反对|不对|扯|吹的|夸大|营销|质疑|翻车|避雷")
_MEME_PATTERNS = re.compile(r"哈哈+|^h{3,}|笑死|xswl|绝了|233|666|狗头|doge|awsl|绷不住")
_RESONANCE_PATTERNS = re.compile(r"同款经历|我也是|说到心坎|共鸣|太真实|确实|真的|我也是|一样|感同身受|经历")
_INFO_PATTERNS = re.compile(r"补充|其实|另外|科普|纠正|数据显示|准确说|顺便|再说一下|补充一下")


def classify_intent_rule(text: str) -> tuple[str, bool]:
    """规则意图分类（中低赞评论唯一标注方式；高赞评论在 LLM 不可用时也回退到规则）。

    返回 (intent_label, is_demand)。`is_demand` 仅在明确诉求（需求 / 求链接）或带诉求词的追问时为 True。
    """
    cleaned = unicodedata.normalize("NFKC", text or "").strip()
    if not cleaned:
        return "other", False
    if _LINK_PATTERNS.search(cleaned):
        return "link_request", True
    if _TUTORIAL_PATTERNS.search(cleaned) or _REVIEW_PATTERNS.search(cleaned) or _REASON_PATTERNS.search(cleaned) or _SAME_PATTERNS.search(cleaned):
        return "demand", True
    if _DEMAND_PATTERNS.search(cleaned):
        return "demand", True
    if _CRITIQUE_PATTERNS.search(cleaned):
        return "critique", False
    if _MEME_PATTERNS.search(cleaned):
        return "meme", False
    if _QUESTION_PATTERNS.search(cleaned):
        return "question", bool(_DEMAND_PATTERNS.search(cleaned))
    if _RESONANCE_PATTERNS.search(cleaned):
        return "resonance", False
    if _INFO_PATTERNS.search(cleaned):
        return "info", False
    return "other", False


def demand_type_rule(text: str) -> str:
    cleaned = text or ""
    if _LINK_PATTERNS.search(cleaned):
        return "link"
    if _SAME_PATTERNS.search(cleaned):
        return "same_style"
    if re.search(r"测评|推荐|哪个好|怎么选|值不值|哪款", cleaned):
        return "review"
    if _TUTORIAL_PATTERNS.search(cleaned):
        return "tutorial"
    if _REASON_PATTERNS.search(cleaned):
        return "reason"
    return "other"


# --------------------------------------------------------------------------- 状态 / 自动触发


def _work_for_comment(conn: Any, work_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT w.id::text, w.platform_work_id, w.title, w.digg, w.viral_index, w.is_viral, w.is_rising,
               w.comment_sync_status, w.comment_sync_error, w.comments_collected_at,
               w.comment_cluster_status, w.comment_cluster_error, w.comment_cluster_at,
               a.platform_uid AS author_uid, w.platform
        FROM works w JOIN accounts a ON a.id = w.account_id
        WHERE w.id = %s
        """,
        (work_id,),
    ).fetchone()
    if row is None:
        return None
    keys = (
        "id", "platform_work_id", "title", "digg", "viral_index", "is_viral", "is_rising",
        "comment_sync_status", "comment_sync_error", "comments_collected_at",
        "comment_cluster_status", "comment_cluster_error", "comment_cluster_at", "author_uid", "platform",
    )
    data = dict(zip(keys, row))
    counts = conn.execute(
        "SELECT count(*)::int, count(*) FILTER (WHERE parent_id IS NULL)::int FROM comments WHERE work_id = %s",
        (work_id,),
    ).fetchone()
    data["collected_total"] = int(counts[0] or 0)
    data["collected_main"] = int(counts[1] or 0)
    return data


def get_comment_status(conn: Any, work_id: str) -> dict[str, Any] | None:
    work = _work_for_comment(conn, work_id)
    if work is None:
        return None
    return {
        "work_id": work["id"],
        "status": work["comment_sync_status"],
        "error": work["comment_sync_error"],
        "collected_total": work["collected_total"],
        "collected_main": work["collected_main"],
        "collected_at": work["comments_collected_at"],
        "cluster_status": work["comment_cluster_status"],
        "cluster_error": work["comment_cluster_error"],
        "cluster_at": work["comment_cluster_at"],
    }


def enqueue_comment_sync(conn: Any, work_id: str, *, now: datetime | None = None) -> dict[str, Any] | None:
    """手动/批量触发评论采集：入队 comment_sync（dedupe=comment_sync:<work>），状态置 pending。"""
    work = _work_for_comment(conn, work_id)
    if work is None:
        return None
    current = ensure_utc(now)
    job_id = queue.enqueue(
        conn,
        job_type=queue.JOB_COMMENT_SYNC,
        target_type="work",
        target_id=work_id,
        dedupe_key=f"comment_sync:{work_id}",
        priority=queue.JOB_PRIORITIES[queue.JOB_COMMENT_SYNC],
        now=current,
    )
    if job_id is not None:
        conn.execute(
            "UPDATE works SET comment_sync_status = 'pending', comment_sync_error = NULL WHERE id = %s", (work_id,)
        )
        return {"work_id": work_id, "job_id": job_id, "already_running": False, "status": "pending"}
    return {
        "work_id": work_id,
        "job_id": None,
        "already_running": True,
        "status": work["comment_sync_status"],
    }


def _shanghai_day_start(now: datetime) -> datetime:
    local = ensure_utc(now).astimezone(SHANGHAI)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(timezone.utc)


def maybe_auto_enqueue_comment_sync(
    conn: Any,
    results: dict[str, Any] | list[dict[str, Any]],
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> list[str]:
    """指标计算后的自动入队 hook：BI ≥ 90 或处于起飞榜且未采过评论的作品入队 comment_sync。

    - 每日配额 `comment_daily_quota`（按 Asia/Shanghai 自然日统计已创建的 comment_sync 任务数）；
    - 仅 `comment_sync_status='none'` 的作品自动触发（已采/采集中/失败的作品走手动补采）；
    - 返回本次真正入队的 work_id 列表。
    """
    settings = settings or get_settings()
    current = ensure_utc(now)
    values = results.values() if isinstance(results, dict) else results
    candidates: list[str] = []
    for item in values:
        if not isinstance(item, dict):
            continue
        work_id = item.get("work_id")
        if not work_id:
            continue
        try:
            bi = float(item["viral_index"]) if item.get("viral_index") is not None else None
        except (TypeError, ValueError):
            bi = None
        qualifies = (bi is not None and bi >= settings.metrics_viral_threshold) or bool(item.get("is_rising"))
        if qualifies and work_id not in candidates:
            candidates.append(str(work_id))
    if not candidates:
        return []
    used = int(
        conn.execute(
            "SELECT count(*) FROM collection_jobs WHERE job_type = 'comment_sync' AND created_at >= %s",
            (_shanghai_day_start(current),),
        ).fetchone()[0]
    )
    quota = int(settings.comment_daily_quota)
    enqueued: list[str] = []
    for work_id in candidates:
        if used >= quota:
            logger.info("comment_sync.quota_reached", extra={"event": "comment_sync_quota_reached", "used": used, "quota": quota})
            break
        row = conn.execute(
            "SELECT comment_sync_status FROM works WHERE id = %s", (work_id,)
        ).fetchone()
        if row is None or row[0] != "none":
            continue
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_COMMENT_SYNC,
            target_type="work",
            target_id=work_id,
            dedupe_key=f"comment_sync:{work_id}",
            priority=queue.JOB_PRIORITIES[queue.JOB_COMMENT_SYNC],
            now=current,
        )
        if job_id is None:
            continue
        conn.execute(
            "UPDATE works SET comment_sync_status = 'pending', comment_sync_error = NULL WHERE id = %s", (work_id,)
        )
        used += 1
        enqueued.append(work_id)
    return enqueued


def enqueue_auto_comment_sync(
    conn: Any,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """自动采集评论：按「爆款指数 → 互动量 → 发布时间」挑选尚未采过评论的高价值作品入队 comment_sync。

    - 受每日配额 `comment_daily_quota` 约束（按 Asia/Shanghai 自然日统计已创建的 comment_sync 任务数）；
    - 仅挑选 `comment_sync_status='none'` 且平台评论数 >0 的作品；
    - 跳过演示账号（is_demo）、已弃用/非 active/未建档账号与 90 天窗口外作品；
    - `limit` 可进一步限制本次入队数量（供手动「立即自动采集」使用）。
    返回 {enqueued: [work_id...], used, quota, remaining}。
    """
    settings = settings or get_settings()
    current = ensure_utc(now)
    used = int(
        conn.execute(
            "SELECT count(*) FROM collection_jobs WHERE job_type = 'comment_sync' AND created_at >= %s",
            (_shanghai_day_start(current),),
        ).fetchone()[0]
    )
    quota = int(settings.comment_daily_quota)
    batch = max(0, quota - used)
    if limit is not None:
        batch = min(batch, max(0, int(limit)))
    if batch <= 0:
        return {"enqueued": [], "used": used, "quota": quota, "remaining": 0}
    rows = conn.execute(
        """
        SELECT w.id::text
        FROM works w JOIN accounts a ON a.id = w.account_id
        WHERE w.comment_sync_status = 'none'
          AND COALESCE(w.comment_count, 0) > 0
          AND a.status = 'active' AND a.role <> 'dropped' AND a.build_status = 'ready' AND NOT a.is_demo
          AND (w.publish_time IS NULL OR (w.publish_time >= %s AND w.publish_time <= %s))
        ORDER BY COALESCE(w.viral_index, -1) DESC, COALESCE(w.engagement, 0) DESC,
                 w.publish_time DESC NULLS LAST, w.id ASC
        LIMIT %s
        """,
        (current - timedelta(days=90), current, batch),
    ).fetchall()
    enqueued: list[str] = []
    for (work_id,) in rows:
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_COMMENT_SYNC,
            target_type="work",
            target_id=work_id,
            dedupe_key=f"comment_sync:{work_id}",
            priority=queue.JOB_PRIORITIES[queue.JOB_COMMENT_SYNC],
            now=current,
        )
        if job_id is None:
            continue
        conn.execute(
            "UPDATE works SET comment_sync_status = 'pending', comment_sync_error = NULL WHERE id = %s", (work_id,)
        )
        enqueued.append(work_id)
    return {"enqueued": enqueued, "used": used + len(enqueued), "quota": quota, "remaining": max(0, quota - used - len(enqueued))}


def recompute_top_comments(conn: Any, work_id: str, *, ratio: float | None = None) -> int:
    """物化神评标记：主评论、非作者回复、作品点赞 > 0 且 评论点赞 ≥ 作品点赞 × 5%。返回神评数。"""
    settings = get_settings()
    resolved_ratio = settings.comment_top_ratio if ratio is None else ratio
    row = conn.execute("SELECT digg FROM works WHERE id = %s", (work_id,)).fetchone()
    if row is None:
        return 0
    work_digg = int(row[0] or 0)
    if work_digg <= 0:
        conn.execute("UPDATE comments SET is_top_comment = false WHERE work_id = %s", (work_id,))
        return 0
    threshold = work_digg * float(resolved_ratio)
    conn.execute(
        """
        UPDATE comments
        SET is_top_comment = (parent_id IS NULL AND NOT is_author_reply AND digg_count >= %s)
        WHERE work_id = %s
        """,
        (threshold, work_id),
    )
    return int(
        conn.execute("SELECT count(*) FROM comments WHERE work_id = %s AND is_top_comment", (work_id,)).fetchone()[0]
    )


# --------------------------------------------------------------------------- 评论采集任务


def _upsert_comment(
    conn: Any,
    work_id: str,
    item: CommentItem,
    *,
    parent_fallback: str | None,
    is_author_reply: bool,
    now: datetime,
) -> str:
    parent_id = item.parent_id or parent_fallback
    if parent_id == item.comment_id:
        parent_id = None
    row = conn.execute(
        """
        INSERT INTO comments
            (platform, platform_comment_id, work_id, parent_id, author_name, author_platform_id, content,
             digg_count, reply_count, publish_time, is_author_reply, source, fetched_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'collector', %s)
        ON CONFLICT (work_id, platform_comment_id) DO UPDATE SET
            parent_id = COALESCE(EXCLUDED.parent_id, comments.parent_id),
            author_name = COALESCE(EXCLUDED.author_name, comments.author_name),
            author_platform_id = COALESCE(EXCLUDED.author_platform_id, comments.author_platform_id),
            content = EXCLUDED.content,
            digg_count = EXCLUDED.digg_count,
            reply_count = EXCLUDED.reply_count,
            publish_time = COALESCE(EXCLUDED.publish_time, comments.publish_time),
            is_author_reply = EXCLUDED.is_author_reply,
            fetched_at = EXCLUDED.fetched_at
        RETURNING id::text
        """,
        (
            item.platform or "douyin",
            str(item.comment_id),
            work_id,
            parent_id,
            item.author_name,
            item.author_sec_uid,
            (item.text or "").strip() or "（空评论）",
            max(0, int(item.digg_count or 0)),
            max(0, int(item.reply_count or 0)),
            item.created_at,
            is_author_reply,
            now,
        ),
    ).fetchone()
    return str(row[0])


def _mark_sync_failed(conn: Any, work_id: str, reason: str) -> None:
    try:
        conn.execute(
            "UPDATE works SET comment_sync_status = 'failed', comment_sync_error = %s WHERE id = %s",
            (reason[:1000], work_id),
        )
    except Exception:  # noqa: BLE001
        logger.exception("comment_sync.mark_failed_error", extra={"event": "comment_sync_mark_failed_error", "work_id": work_id})


def run_comment_sync(
    conn: Any,
    job: JobRow,
    *,
    adapter: Any | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> HandlerResult:
    """comment_sync 任务：仅采集主评论 Top N（分页），不采集二级回复。"""
    current = ensure_utc(now)
    settings = settings or get_settings()
    try:
        work_id = str(uuid.UUID(str(job.target_id)))
    except (ValueError, AttributeError, TypeError):
        raise PermanentJobError(f"comment_sync job has invalid target_id: {job.target_id!r}") from None
    work = _work_for_comment(conn, work_id)
    if work is None:
        raise PermanentJobError(f"work not found: {work_id}")
    platform_work_id = str(work["platform_work_id"])
    author_uid = work.get("author_uid")
    conn.execute("UPDATE works SET comment_sync_status = 'running', comment_sync_error = NULL WHERE id = %s", (work_id,))
    try:
        if adapter is None:
            adapter = get_registry().backend_for(CAP_COMMENTS, platform=work.get("platform"))
        adapter_name = getattr(adapter, "name", None)
        main_limit = max(1, int(settings.comment_main_limit))
        page_size = min(50, main_limit)
        main_items: list[CommentItem] = []
        seen: set[str] = set()
        cursor: str | None = None
        pages = 0
        while len(main_items) < main_limit and pages < 20:
            page = adapter.fetch_comments(platform_work_id, cursor=cursor, count=page_size)
            pages += 1
            batch = list(getattr(page, "items", None) or [])
            for item in batch:
                cid = str(getattr(item, "comment_id", "") or "")
                if not cid or cid in seen:
                    continue
                seen.add(cid)
                main_items.append(item)
                if len(main_items) >= main_limit:
                    break
            cursor = getattr(page, "next_cursor", None)
            if not cursor or not getattr(page, "has_more", False) or not batch:
                break

        upserted_ids: list[str] = []
        with conn.transaction():
            for item in main_items:
                is_author = bool(author_uid and item.author_sec_uid and str(item.author_sec_uid) == str(author_uid))
                upserted_ids.append(_upsert_comment(conn, work_id, item, parent_fallback=None, is_author_reply=is_author, now=current))
            conn.execute(
                """
                UPDATE works
                SET comment_sync_status = 'done', comment_sync_error = NULL, comments_collected_at = %s
                WHERE id = %s
                """,
                (current, work_id),
            )
        recompute_top_comments(conn, work_id, ratio=settings.comment_top_ratio)
        # 采集完成后自动入队聚类与意图标注，评论洞察（意图分布/需求/神评）无需再手动点击
        cluster_job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_COMMENT_CLUSTER,
            target_type="work",
            target_id=work_id,
            dedupe_key=f"comment_cluster:{work_id}",
            priority=queue.JOB_PRIORITIES[queue.JOB_COMMENT_CLUSTER],
            now=current,
        )
        if cluster_job_id is not None:
            conn.execute(
                "UPDATE works SET comment_cluster_status = 'pending', comment_cluster_error = NULL WHERE id = %s",
                (work_id,),
            )
        info = {
            "work_id": work_id,
            "main_collected": len(main_items),
            "pages": pages,
            "upserted": len(upserted_ids),
            "cluster_enqueued": cluster_job_id is not None,
        }
        logger.info("comment_sync.done", extra={"event": "comment_sync_done", **info})
        return HandlerResult(
            items_count=len(upserted_ids),
            adapter=adapter_name,
            http_status=200,
            request_info={"comment_sync": info},
        )
    except PermanentJobError:
        raise
    except CollectorError as exc:
        reason = f"collector_error: {exc.code}: {exc.message}"
        _mark_sync_failed(conn, work_id, reason)
        raise
    except Exception as exc:  # noqa: BLE001
        reason = f"comment_sync_failed: {type(exc).__name__}: {exc}"
        _mark_sync_failed(conn, work_id, reason)
        raise PermanentJobError(reason[:1000]) from None


# --------------------------------------------------------------------------- 列表 / 导出 / 标记


def _serialize_comment(row: tuple[Any, ...], keys: tuple[str, ...]) -> dict[str, Any]:
    item = dict(zip(keys, row))
    item["is_author_reply"] = bool(item.get("is_author_reply"))
    item["is_demand"] = bool(item.get("is_demand"))
    item["is_top_comment"] = bool(item.get("is_top_comment"))
    item["intent_label_label"] = INTENT_LABELS.get(item.get("intent_label") or "", None)
    return item


_COMMENT_COLUMNS = (
    "c.id::text, c.platform_comment_id, c.parent_id, c.author_name, c.content, c.digg_count, c.reply_count, "
    "c.ip_location, c.publish_time, c.is_author_reply, c.intent_label, c.intent_label_method, c.is_demand, "
    "c.is_top_comment, c.quote_mark, c.cluster_id::text, c.source, c.fetched_at"
)
_COMMENT_KEYS = (
    "id", "platform_comment_id", "parent_id", "author_name", "content", "digg_count", "reply_count",
    "ip_location", "publish_time", "is_author_reply", "intent_label", "intent_label_method", "is_demand",
    "is_top_comment", "quote_mark", "cluster_id", "source", "fetched_at",
)


def _filter_conditions(
    work_id: str,
    *,
    q: str | None = None,
    min_digg: int | None = None,
    intent_label: str | None = None,
    cluster_id: str | None = None,
    top_only: bool = False,
) -> tuple[list[str], list[Any]]:
    conditions = ["c.work_id = %s"]
    params: list[Any] = [work_id]
    if q and q.strip():
        like = f"%{q.strip()}%"
        conditions.append("(c.content ILIKE %s OR COALESCE(c.author_name, '') ILIKE %s)")
        params.extend([like, like])
    if min_digg is not None:
        conditions.append("c.digg_count >= %s")
        params.append(int(min_digg))
    if intent_label:
        if intent_label not in INTENTS:
            raise ValueError(f"不支持的意图标签：{intent_label!r}")
        conditions.append("c.intent_label = %s")
        params.append(intent_label)
    if cluster_id:
        try:
            normalized_cluster = str(uuid.UUID(cluster_id))
        except (ValueError, AttributeError, TypeError):
            raise ValueError(f"cluster_id 不是合法 UUID：{cluster_id!r}") from None
        conditions.append("c.cluster_id = %s")
        params.append(normalized_cluster)
    if top_only:
        conditions.append("c.is_top_comment = true")
    return conditions, params


_SORT_SQL = {
    "digg_desc": "c.digg_count DESC, c.publish_time DESC NULLS LAST, c.platform_comment_id ASC",
    "time_desc": "c.publish_time DESC NULLS LAST, c.digg_count DESC, c.platform_comment_id ASC",
    "time_asc": "c.publish_time ASC NULLS LAST, c.digg_count DESC, c.platform_comment_id ASC",
}


def list_work_comments(
    conn: Any,
    work_id: str,
    *,
    sort: str = "digg_desc",
    q: str | None = None,
    min_digg: int | None = None,
    intent_label: str | None = None,
    cluster_id: str | None = None,
    top_only: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any] | None:
    """作品主评论列表：支持排序/搜索/高赞阈值/意图/聚类/神评筛选与分页（仅主评论）。"""
    exists = conn.execute("SELECT 1 FROM works WHERE id = %s", (work_id,)).fetchone()
    if exists is None:
        return None
    if sort not in _SORT_SQL:
        raise ValueError(f"不支持的排序：{sort!r}（允许 digg_desc / time_desc / time_asc）")
    if page < 1 or page_size < 1 or page_size > MAX_COMMENT_PAGE_SIZE:
        raise ValueError(f"page 需 ≥1，page_size 需在 1–{MAX_COMMENT_PAGE_SIZE} 之间")
    conditions, params = _filter_conditions(
        work_id, q=q, min_digg=min_digg, intent_label=intent_label, cluster_id=cluster_id, top_only=top_only
    )
    conditions = list(conditions) + ["c.parent_id IS NULL"]
    matched_total = int(conn.execute(f"SELECT count(*) FROM comments c WHERE {' AND '.join(conditions)}", params).fetchone()[0])
    rows = conn.execute(
        f"SELECT {_COMMENT_COLUMNS} FROM comments c WHERE {' AND '.join(conditions)} "
        f"ORDER BY {_SORT_SQL[sort]} LIMIT %s OFFSET %s",
        [*params, page_size, (page - 1) * page_size],
    ).fetchall()
    items = [_serialize_comment(row, _COMMENT_KEYS) for row in rows]
    return {
        "work_id": work_id,
        "view": "list",
        "items": items,
        "total": matched_total,
        "matched_total": matched_total,
        "page": page,
        "page_size": page_size,
        "pages": (matched_total + page_size - 1) // page_size if matched_total else 0,
    }


def export_work_comments(
    conn: Any,
    work_id: str,
    *,
    fmt: str = "csv",
    mask: bool = False,
    sort: str = "digg_desc",
    q: str | None = None,
    min_digg: int | None = None,
    intent_label: str | None = None,
    cluster_id: str | None = None,
    top_only: bool = False,
) -> dict[str, Any] | None:
    """导出作品主评论（扁平行；行数 = 与列表一致的筛选命中总数 matched_total）。支持 CSV/XLSX 与脱敏。"""
    exists = conn.execute("SELECT 1 FROM works WHERE id = %s", (work_id,)).fetchone()
    if exists is None:
        return None
    if fmt not in ("csv", "xlsx"):
        raise ValueError("format 仅支持 csv 或 xlsx")
    if sort not in _SORT_SQL:
        raise ValueError(f"不支持的排序：{sort!r}")
    conditions, params = _filter_conditions(
        work_id, q=q, min_digg=min_digg, intent_label=intent_label, cluster_id=cluster_id, top_only=top_only
    )
    conditions = list(conditions) + ["c.parent_id IS NULL"]
    rows = conn.execute(
        f"SELECT {_COMMENT_COLUMNS} FROM comments c WHERE {' AND '.join(conditions)} "
        f"ORDER BY {_SORT_SQL[sort]} LIMIT %s",
        [*params, MAX_EXPORT_ROWS + 1],
    ).fetchall()
    if len(rows) > MAX_EXPORT_ROWS:
        raise ValueError(f"导出超过 {MAX_EXPORT_ROWS} 行上限，请缩小筛选范围")
    items = [_serialize_comment(row, _COMMENT_KEYS) for row in rows]
    header = ["评论ID", "评论者", "正文", "点赞数", "回复数", "IP属地", "发布时间", "意图标签", "标注方式", "是否需求", "是否神评", "引用标记"]
    table: list[list[Any]] = []
    for index, item in enumerate(items, start=1):
        author = "匿名用户" if mask else (item["author_name"] or "")
        table.append([
            f"R{index:04d}" if mask else item["platform_comment_id"],
            author,
            item["content"],
            int(item["digg_count"] or 0),
            int(item["reply_count"] or 0),
            item["ip_location"] or "",
            item["publish_time"].isoformat() if isinstance(item["publish_time"], datetime) else "",
            INTENT_LABELS.get(item["intent_label"] or "", item["intent_label"] or ""),
            item["intent_label_method"] or "rule",
            "是" if item["is_demand"] else "否",
            "是" if item["is_top_comment"] else "否",
            item["quote_mark"] or "",
        ])
    if fmt == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(table)
        data = ("\ufeff" + buffer.getvalue()).encode("utf-8")
        media_type = "text/csv; charset=utf-8"
        suffix = "csv"
    else:
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "comments"
        sheet.append(header)
        for row in table:
            sheet.append(row)
        output = io.BytesIO()
        workbook.save(output)
        data = output.getvalue()
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        suffix = "xlsx"
    return {
        "filename": f"comments_{work_id[:8]}{'_masked' if mask else ''}.{suffix}",
        "media_type": media_type,
        "content": data,
        "rows": len(table),
    }


_ALL_COMMENT_COLUMNS = (
    _COMMENT_COLUMNS
    + ", c.work_id::text, w.title, w.platform_work_id, a.nickname"
)
_ALL_COMMENT_KEYS = _COMMENT_KEYS + ("work_id", "work_title", "work_platform_work_id", "work_author")


def _all_filter_conditions(
    *,
    q: str | None = None,
    min_digg: int | None = None,
    intent_label: str | None = None,
    top_only: bool = False,
) -> tuple[list[str], list[Any]]:
    conditions = ["1=1"]
    params: list[Any] = []
    if q and q.strip():
        like = f"%{q.strip()}%"
        conditions.append("(c.content ILIKE %s OR COALESCE(c.author_name, '') ILIKE %s OR COALESCE(w.title, '') ILIKE %s)")
        params.extend([like, like, like])
    if min_digg is not None:
        conditions.append("c.digg_count >= %s")
        params.append(int(min_digg))
    if intent_label:
        if intent_label not in INTENTS:
            raise ValueError(f"不支持的意图标签：{intent_label!r}")
        conditions.append("c.intent_label = %s")
        params.append(intent_label)
    if top_only:
        conditions.append("c.is_top_comment = true")
    return conditions, params


def _all_comment_summary(conn: Any) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT count(*)::int,
               count(*) FILTER (WHERE c.parent_id IS NULL)::int,
               count(*) FILTER (WHERE c.parent_id IS NOT NULL)::int,
               count(DISTINCT c.work_id)::int,
               (SELECT count(*)::int FROM works)
        FROM comments c
        """
    ).fetchone()
    intent_rows = conn.execute(
        "SELECT COALESCE(c.intent_label, 'other'), count(*)::int FROM comments c GROUP BY 1"
    ).fetchall()
    counts = {str(row[0]): int(row[1]) for row in intent_rows}
    total = int(row[0] or 0)
    distribution = [
        {
            "intent": name,
            "label": INTENT_LABELS.get(name, name),
            "count": counts.get(name, 0),
            "ratio": round(counts.get(name, 0) / total, 4) if total else 0.0,
        }
        for name in INTENTS
    ]
    return {
        "total_comments": total,
        "main_comments": int(row[1] or 0),
        "works_with_comments": int(row[3] or 0),
        "total_works": int(row[4] or 0),
        "intent_distribution": distribution,
    }


def list_all_comments(
    conn: Any,
    *,
    sort: str = "digg_desc",
    q: str | None = None,
    min_digg: int | None = None,
    intent_label: str | None = None,
    top_only: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """全部作品评论（跨作品主评论扁平列表），带全局统计摘要。"""
    if sort not in _SORT_SQL:
        raise ValueError(f"不支持的排序：{sort!r}（允许 digg_desc / time_desc / time_asc）")
    if page < 1 or page_size < 1 or page_size > MAX_COMMENT_PAGE_SIZE:
        raise ValueError(f"page 需 ≥1，page_size 需在 1–{MAX_COMMENT_PAGE_SIZE} 之间")
    conditions, params = _all_filter_conditions(
        q=q, min_digg=min_digg, intent_label=intent_label, top_only=top_only
    )
    where_sql = " AND ".join(conditions)
    from_sql = "FROM comments c JOIN works w ON w.id = c.work_id JOIN accounts a ON a.id = w.account_id"
    matched_total = int(conn.execute(f"SELECT count(*) {from_sql} WHERE {where_sql}", params).fetchone()[0])
    rows = conn.execute(
        f"SELECT {_ALL_COMMENT_COLUMNS} {from_sql} WHERE {where_sql} ORDER BY {_SORT_SQL[sort]} LIMIT %s OFFSET %s",
        [*params, page_size, (page - 1) * page_size],
    ).fetchall()
    items = [_serialize_comment(row, _ALL_COMMENT_KEYS) for row in rows]
    return {
        "view": "all",
        "items": items,
        "total": matched_total,
        "matched_total": matched_total,
        "page": page,
        "page_size": page_size,
        "pages": (matched_total + page_size - 1) // page_size if matched_total else 0,
        "summary": _all_comment_summary(conn),
    }


def export_all_comments(
    conn: Any,
    *,
    fmt: str = "csv",
    mask: bool = False,
    sort: str = "digg_desc",
    q: str | None = None,
    min_digg: int | None = None,
    intent_label: str | None = None,
    top_only: bool = False,
) -> dict[str, Any]:
    """导出全部作品主评论（扁平行，支持 CSV/XLSX 与脱敏）。"""
    if fmt not in ("csv", "xlsx"):
        raise ValueError("format 仅支持 csv 或 xlsx")
    if sort not in _SORT_SQL:
        raise ValueError(f"不支持的排序：{sort!r}")
    conditions, params = _all_filter_conditions(
        q=q, min_digg=min_digg, intent_label=intent_label, top_only=top_only
    )
    from_sql = "FROM comments c JOIN works w ON w.id = c.work_id JOIN accounts a ON a.id = w.account_id"
    rows = conn.execute(
        f"SELECT {_ALL_COMMENT_COLUMNS} {from_sql} WHERE {' AND '.join(conditions)} "
        f"ORDER BY {_SORT_SQL[sort]} LIMIT %s",
        [*params, MAX_EXPORT_ROWS + 1],
    ).fetchall()
    if len(rows) > MAX_EXPORT_ROWS:
        raise ValueError(f"导出超过 {MAX_EXPORT_ROWS} 行上限，请缩小筛选范围")
    items = [_serialize_comment(row, _ALL_COMMENT_KEYS) for row in rows]
    header = ["所属作品", "作品ID", "评论ID", "评论者", "正文", "点赞数", "回复数", "IP属地", "发布时间", "意图标签", "标注方式", "是否需求", "是否神评", "引用标记"]
    table: list[list[Any]] = []
    for index, item in enumerate(items, start=1):
        author = "匿名用户" if mask else (item["author_name"] or "")
        table.append([
            item.get("work_title") or "",
            item.get("work_platform_work_id") or "",
            f"R{index:04d}" if mask else item["platform_comment_id"],
            author,
            item["content"],
            int(item["digg_count"] or 0),
            int(item["reply_count"] or 0),
            item["ip_location"] or "",
            item["publish_time"].isoformat() if isinstance(item["publish_time"], datetime) else "",
            INTENT_LABELS.get(item["intent_label"] or "", item["intent_label"] or ""),
            item["intent_label_method"] or "rule",
            "是" if item["is_demand"] else "否",
            "是" if item["is_top_comment"] else "否",
            item["quote_mark"] or "",
        ])
    if fmt == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(table)
        data = ("\ufeff" + buffer.getvalue()).encode("utf-8")
        media_type = "text/csv; charset=utf-8"
        suffix = "csv"
    else:
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "comments"
        sheet.append(header)
        for row in table:
            sheet.append(row)
        output = io.BytesIO()
        workbook.save(output)
        data = output.getvalue()
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        suffix = "xlsx"
    return {
        "filename": f"comments_all{'_masked' if mask else ''}.{suffix}",
        "media_type": media_type,
        "content": data,
        "rows": len(table),
    }


def update_comment_quote_mark(conn: Any, comment_id: str, quote_mark: str | None) -> dict[str, Any] | None:
    """标记评论为「可复用金句 / 钩子」（quote_mark ∈ golden_line / hook / null）。"""
    if quote_mark not in (None, "golden_line", "hook"):
        raise ValueError("quote_mark 仅支持 golden_line / hook 或 null")
    row = conn.execute("SELECT id::text FROM comments WHERE id = %s", (comment_id,)).fetchone()
    if row is None:
        return None
    conn.execute("UPDATE comments SET quote_mark = %s WHERE id = %s", (quote_mark, comment_id))
    detail = conn.execute(
        f"SELECT {_COMMENT_COLUMNS} FROM comments c WHERE c.id = %s", (comment_id,)
    ).fetchone()
    return _serialize_comment(detail, _COMMENT_KEYS)


__all__ = [
    "INTENTS", "INTENT_LABELS", "DEMAND_INTENTS", "DEMAND_TYPE_LABELS", "SHANGHAI",
    "classify_intent_rule", "demand_type_rule",
    "get_comment_status", "enqueue_comment_sync", "maybe_auto_enqueue_comment_sync", "enqueue_auto_comment_sync",
    "recompute_top_comments", "run_comment_sync",
    "list_work_comments", "export_work_comments", "list_all_comments", "export_all_comments",
    "update_comment_quote_mark",
]
