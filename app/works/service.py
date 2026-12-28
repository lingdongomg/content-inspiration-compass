"""作品发现、详情补全与快照任务服务（T3-F1）。

三层任务：
- work_discover（target=account）：拉取 active 账号主页前 N 条作品（默认首页 20 条，必要时最多翻 3 页 / 60 条），
  按「已存在作品」截断实现增量发现；新作品 upsert 后入队 work_detail 与首轮 work_snapshot；
  已有但未补全详情（detail_synced_at IS NULL）的作品补入队 work_detail；
- work_detail（target=work）：调用采集器 work_detail 能力补全作品字段（文案/话题/时长/封面/音乐/统计等）；
- work_snapshot（target=work）：调用 work_detail 能力刷新当前互动数并写入 work_snapshots 快照（按 captured_at 幂等）。
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from app.collectors.models import Page, WorkBrief, WorkDetail, WorkStats
from app.jobs import queue
from app.jobs.handlers import HandlerResult, PermanentJobError
from app.jobs.queue import JobRow, ensure_utc
from app.metrics.thresholds import MetricThresholds
from app.works.metrics import compute_work_metrics
from app.works.repository import (
    apply_work_detail,
    update_work_stats,
    upsert_work_brief,
    upsert_work_snapshot,
)

logger = logging.getLogger("tracklens.works")

# 发现任务配置（P0 模块级常量；详见 docs/research/T3-F1.md）
DISCOVER_PAGE_SIZE = 20
DISCOVER_MAX_PAGES = 3

PRIORITY_WORK_DISCOVER = queue.JOB_PRIORITIES[queue.JOB_WORK_DISCOVER]
PRIORITY_WORK_DETAIL = queue.JOB_PRIORITIES[queue.JOB_WORK_DETAIL]
PRIORITY_WORK_SNAPSHOT = queue.JOB_PRIORITIES[queue.JOB_WORK_SNAPSHOT]


def _parse_target_uuid(raw: Any, *, job_type: str) -> str:
    try:
        return str(uuid.UUID(str(raw)))
    except (ValueError, AttributeError, TypeError):
        raise PermanentJobError(f"{job_type} job has invalid target_id: {raw!r}") from None


def _adapter_for(capability: str, platform: str | None = None) -> Any:
    from app.collectors import get_registry

    return get_registry().backend_for(capability, platform=platform)


def _check_account_active(conn: Any, account_id: str) -> None:
    row = conn.execute(
        "SELECT role, status, build_status FROM accounts WHERE id = %s", (account_id,)
    ).fetchone()
    if row is None:
        raise PermanentJobError(f"account not found: {account_id}")
    role, status, build_status = str(row[0]), str(row[1]), str(row[2])
    if role == "dropped":
        raise PermanentJobError(f"account is dropped: {account_id}")
    if status != "active":
        raise PermanentJobError(f"account is not active: {status}")
    if build_status != "ready":
        raise PermanentJobError(f"account is not built: {build_status}")


def _load_work_with_account(conn: Any, work_id: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT w.id::text, w.platform, w.platform_work_id, w.account_id::text,
               a.role, a.status, a.build_status
        FROM works w
        JOIN accounts a ON a.id = w.account_id
        WHERE w.id = %s
        """,
        (work_id,),
    ).fetchone()
    if row is None:
        raise PermanentJobError(f"work not found: {work_id}")
    work = {
        "id": str(row[0]),
        "platform": str(row[1]),
        "platform_work_id": str(row[2]),
        "account_id": str(row[3]),
        "role": str(row[4]),
        "status": str(row[5]),
        "build_status": str(row[6]),
    }
    if work["role"] == "dropped":
        raise PermanentJobError(f"account is dropped: {work['account_id']}")
    if work["status"] != "active":
        raise PermanentJobError(f"account is not active: {work['status']}")
    if work["build_status"] != "ready":
        raise PermanentJobError(f"account is not built: {work['build_status']}")
    return work


# --------------------------------------------------------------------------- work_discover


def run_work_discover(
    conn: Any,
    job: JobRow,
    *,
    adapter: Any | None = None,
    now: datetime | None = None,
) -> HandlerResult:
    """作品发现：增量扫描账号主页，upsert 新作品并为首轮任务入队。"""
    current = ensure_utc(now)
    account_id = _parse_target_uuid(job.target_id, job_type="work_discover")
    row = conn.execute(
        "SELECT platform, platform_uid, role, status, build_status FROM accounts WHERE id = %s",
        (account_id,),
    ).fetchone()
    if row is None:
        raise PermanentJobError(f"account not found: {account_id}")
    platform, sec_uid, role, status, build_status = (str(row[0]), str(row[1]), str(row[2]), str(row[3]), str(row[4]))
    if role == "dropped":
        raise PermanentJobError(f"account is dropped: {account_id}")
    if status != "active":
        raise PermanentJobError(f"account is not active: {status}")
    if build_status != "ready":
        raise PermanentJobError(f"account is not built: {build_status}")

    if adapter is None:
        adapter = _adapter_for("works", platform)
    adapter_name = getattr(adapter, "name", None)

    # 读取已有作品 id 集合，用于增量截断（出现已知作品即停止翻页）
    existing_before = {
        str(item[0])
        for item in conn.execute(
            "SELECT platform_work_id FROM works WHERE account_id = %s", (account_id,)
        ).fetchall()
    }

    fetched: list[WorkBrief] = []
    seen_ids: set[str] = set()
    cursor: str | None = None
    pages_fetched = 0
    while pages_fetched < DISCOVER_MAX_PAGES:
        page: Page[WorkBrief] = adapter.fetch_works(sec_uid, cursor=cursor, count=DISCOVER_PAGE_SIZE)
        pages_fetched += 1
        items = list(page.items or [])
        if not items:
            break
        page_has_existing = False
        for item in items:
            if item.work_id in existing_before:
                page_has_existing = True
            if item.work_id in seen_ids:
                continue
            seen_ids.add(item.work_id)
            fetched.append(item)
        # 增量截断：本页出现已知作品说明已到达历史边界，不再继续翻页
        if page_has_existing:
            break
        if not page.has_more or not page.next_cursor:
            break
        cursor = page.next_cursor

    new_work_ids: list[str] = []
    detail_candidates: list[str] = []
    snapshot_enqueued = 0
    detail_enqueued = 0

    with conn.transaction():
        existing_rows = conn.execute(
            "SELECT platform_work_id, id::text, detail_synced_at FROM works WHERE account_id = %s",
            (account_id,),
        ).fetchall()
        existing: dict[str, tuple[str, Any]] = {str(wid): (str(dbid), det) for wid, dbid, det in existing_rows}
        detail_candidate_set: set[str] = set()
        for work in fetched:
            if work.work_id not in existing:
                work_db_id = upsert_work_brief(conn, account_id, work, now=current)
                existing[work.work_id] = (work_db_id, None)
                new_work_ids.append(work_db_id)
                detail_candidate_set.add(work_db_id)
            else:
                work_db_id, detail_synced_at = existing[work.work_id]
                # 已存在作品也刷新基础字段/互动数（不改变 first_seen_at 与 detail 字段）
                upsert_work_brief(conn, account_id, work, now=current)
                if detail_synced_at is None:
                    detail_candidate_set.add(work_db_id)

        for work_db_id in new_work_ids:
            job_id = queue.enqueue(
                conn,
                job_type=queue.JOB_WORK_SNAPSHOT,
                target_type="work",
                target_id=work_db_id,
                dedupe_key=f"work_snapshot:{work_db_id}",
                priority=PRIORITY_WORK_SNAPSHOT,
                now=current,
            )
            if job_id:
                snapshot_enqueued += 1
        for work_db_id in sorted(detail_candidate_set):
            job_id = queue.enqueue(
                conn,
                job_type=queue.JOB_WORK_DETAIL,
                target_type="work",
                target_id=work_db_id,
                dedupe_key=f"work_detail:{work_db_id}",
                priority=PRIORITY_WORK_DETAIL,
                now=current,
            )
            if job_id:
                detail_enqueued += 1
                detail_candidates.append(work_db_id)

    if new_work_ids:
        logger.info(
            "works.discovered",
            extra={
                "event": "works_discovered",
                "account_id": account_id,
                "new": len(new_work_ids),
                "fetched": len(fetched),
                "pages": pages_fetched,
                "detail_enqueued": detail_enqueued,
                "snapshot_enqueued": snapshot_enqueued,
            },
        )
    return HandlerResult(
        items_count=len(new_work_ids),
        adapter=adapter_name,
        http_status=200,
        request_info={
            "work_discover": {
                "account_id": account_id,
                "platform": platform,
                "pages": pages_fetched,
                "fetched": len(fetched),
                "new": len(new_work_ids),
                "detail_enqueued": detail_enqueued,
                "snapshot_enqueued": snapshot_enqueued,
            }
        },
    )


# --------------------------------------------------------------------------- work_detail


def run_work_detail(
    conn: Any,
    job: JobRow,
    *,
    adapter: Any | None = None,
    now: datetime | None = None,
    thresholds: MetricThresholds | None = None,
) -> HandlerResult:
    """作品详情补全：拉取完整字段与音乐/统计并标记 detail_synced_at（幂等）；随后重算该作品指标。"""
    current = ensure_utc(now)
    work_id = _parse_target_uuid(job.target_id, job_type="work_detail")
    work = _load_work_with_account(conn, work_id)
    if adapter is None:
        adapter = _adapter_for("work_detail", work.get("platform"))
    adapter_name = getattr(adapter, "name", None)

    detail: WorkDetail = adapter.fetch_work(work["platform_work_id"])
    with conn.transaction():
        apply_work_detail(conn, work_id, detail, now=current)
        compute_work_metrics(conn, work_id, now=current, thresholds=thresholds)

    return HandlerResult(
        items_count=1,
        adapter=adapter_name,
        http_status=200,
        request_info={
            "work_detail": {
                "work_id": work["platform_work_id"],
                "music_title": detail.music_title,
            }
        },
    )


# --------------------------------------------------------------------------- work_snapshot


def run_work_snapshot(
    conn: Any,
    job: JobRow,
    *,
    adapter: Any | None = None,
    now: datetime | None = None,
    thresholds: MetricThresholds | None = None,
) -> HandlerResult:
    """作品快照：拉取最新互动数，按 captured_at 幂等写 work_snapshots 并更新 works 当前统计；随后重算指标。"""
    captured_at = ensure_utc(now)
    work_id = _parse_target_uuid(job.target_id, job_type="work_snapshot")
    work = _load_work_with_account(conn, work_id)
    if adapter is None:
        adapter = _adapter_for("work_detail", work.get("platform"))
    adapter_name = getattr(adapter, "name", None)

    detail: WorkDetail = adapter.fetch_work(work["platform_work_id"])
    stats: WorkStats = detail.stats
    with conn.transaction():
        update_work_stats(conn, work_id, stats, now=captured_at)
        snapshot = upsert_work_snapshot(conn, work_id, captured_at=captured_at, stats=stats)
        compute_work_metrics(conn, work_id, now=captured_at, thresholds=thresholds)

    return HandlerResult(
        items_count=1,
        adapter=adapter_name,
        http_status=200,
        request_info={
            "work_snapshot": {
                "work_id": work["platform_work_id"],
                "captured_at": captured_at.isoformat(),
                "digg": snapshot["digg"],
                "delta_digg": snapshot["delta_digg"],
            }
        },
    )


# --------------------------------------------------------------------------- 指标任务（T3-F2）


def run_work_metrics(
    conn: Any,
    job: JobRow,
    *,
    now: datetime | None = None,
    thresholds: MetricThresholds | None = None,
) -> HandlerResult:
    """单作品指标重算任务（手动重算 / 后续 hook 触发）。"""
    current = ensure_utc(now)
    work_id = _parse_target_uuid(job.target_id, job_type="work_metrics")
    result = compute_work_metrics(conn, work_id, now=current, thresholds=thresholds)
    if result is None:
        raise PermanentJobError(f"work not found: {work_id}")
    from app.comments.service import maybe_auto_enqueue_comment_sync

    comment_sync_enqueued = maybe_auto_enqueue_comment_sync(conn, [result], now=current)
    return HandlerResult(
        items_count=1,
        request_info={
            "work_metrics": {
                **{k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in result.items()},
                "comment_sync_enqueued": bool(comment_sync_enqueued),
            }
        },
    )


def run_metrics_recompute(
    conn: Any,
    job: JobRow,
    *,
    now: datetime | None = None,
    thresholds: MetricThresholds | None = None,
) -> HandlerResult:
    """全量指标重算任务（夜间定时 + 手动触发）。"""
    from app.works.metrics import recompute_all_metrics

    current = ensure_utc(now)
    summary = recompute_all_metrics(conn, now=current, thresholds=thresholds)
    from app.comments.service import maybe_auto_enqueue_comment_sync

    comment_sync_enqueued = maybe_auto_enqueue_comment_sync(conn, summary.get("items", []), now=current)
    info = {
        key: (value.isoformat() if isinstance(value, datetime) else value)
        for key, value in summary.items()
        if key != "items"
    }
    info["comment_sync_enqueued"] = len(comment_sync_enqueued)
    return HandlerResult(items_count=int(summary["total"]), request_info={"metrics_recompute": info})


__all__ = [
    "DISCOVER_PAGE_SIZE",
    "DISCOVER_MAX_PAGES",
    "PRIORITY_WORK_DISCOVER",
    "PRIORITY_WORK_DETAIL",
    "PRIORITY_WORK_SNAPSHOT",
    "run_work_discover",
    "run_work_detail",
    "run_work_snapshot",
    "run_work_metrics",
    "run_metrics_recompute",
]
