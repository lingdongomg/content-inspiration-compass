"""任务 Handler 契约与异常分类（T1-F3）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from app.collectors import CollectorError
from app.jobs.queue import JOB_TYPES, JobRow


@dataclass(frozen=True)
class HandlerResult:
    """handler 成功返回的执行元数据，写入 collection_attempts。"""

    items_count: int = 0
    adapter: str | None = None
    http_status: int | None = None
    request_info: dict[str, Any] | None = None


JobHandler = Callable[[JobRow], HandlerResult | None]


class PermanentJobError(Exception):
    """不可重试的业务性失败（如目标不存在/已弃用/状态不允许），任务直接进入 failed。"""


@dataclass(frozen=True)
class FailureInfo:
    error: str
    retryable: bool
    retry_after: float | None = None
    http_status: int | None = None


class HandlerRegistry:
    """job_type → handler 的注册表；同一 job_type 只允许注册一次。"""

    def __init__(self) -> None:
        self._handlers: dict[str, JobHandler] = {}

    def register(self, job_type: str, handler: JobHandler) -> None:
        if job_type not in JOB_TYPES:
            raise ValueError(f"unknown job_type: {job_type!r}")
        if not callable(handler):
            raise ValueError("handler must be callable")
        if job_type in self._handlers:
            raise ValueError(f"handler already registered for job_type '{job_type}'")
        self._handlers[job_type] = handler

    def get(self, job_type: str) -> JobHandler | None:
        return self._handlers.get(job_type)

    def job_types(self) -> frozenset[str]:
        return frozenset(self._handlers)

    def __contains__(self, job_type: object) -> bool:
        return job_type in self._handlers


def failure_info_from_exception(exc: BaseException) -> FailureInfo:
    """把 handler 抛出的异常转换为失败记录；CollectorError 沿用其 retryable/retry_after/status。"""
    if isinstance(exc, PermanentJobError):
        return FailureInfo(error=str(exc)[:2000], retryable=False)
    if isinstance(exc, CollectorError):
        return FailureInfo(
            error=f"{exc.code}: {exc.message}"[:2000],
            retryable=bool(exc.retryable),
            retry_after=float(exc.retry_after) if exc.retry_after is not None else None,
            http_status=getattr(exc, "status", None),
        )
    # 未知异常：按可重试处理（可能是临时故障），重试耗尽后进入 dead
    return FailureInfo(error=f"{type(exc).__name__}: {exc}"[:2000], retryable=True)


def register_default_handlers(registry: HandlerRegistry) -> None:
    """业务 handler 的默认注册点。

    - account_sync（T2-F1）：延迟导入避免模块循环依赖；
    - group_recompute（T2-F4）：定时/手动重算所有智能分组成员快照；
    - account_snapshot（T2-F5）：每日账号粉丝/获赞/作品数快照；
    - work_discover / work_detail / work_snapshot（T3-F1）与 work_metrics / metrics_recompute（T3-F2）；
    - hot_snapshot / hot_backfill（T4-F1）：热榜快照与缺失槽位补采；
    - hot_words_compute（T4-F3）：赛道热词周报计算（每周一为上一完整周入队，或手动重算指定赛道/周）；
    - work_transcript / work_analysis（T5）：本地 Whisper 转写与爆款拆解（按需 API 入队，无定时 tick）；
    - 其余 job_type（comment_sync 等）由 T6 模块实现后在此追加注册；
      调度器按 handler 存在与否自动启用对应定时 tick。
    """
    from app.accounts.handler import account_snapshot_handler, account_sync_handler, account_resolve_handler
    from app.analysis.handler import work_analysis_handler, work_transcript_handler
    from app.comments.handler import comment_cluster_handler, comment_replies_sync_handler, comment_sync_handler
    from app.groups.handler import group_recompute_handler
    from app.me.handler import my_review_scan_handler
    from app.reports.handler import weekly_report_handler
    from app.trends.handler import hot_backfill_handler, hot_snapshot_handler, hot_words_compute_handler
    from app.works.handler import (
        metrics_recompute_handler,
        work_detail_handler,
        work_discover_handler,
        work_metrics_handler,
        work_snapshot_handler,
    )

    registry.register("account_sync", account_sync_handler)
    registry.register("account_resolve", account_resolve_handler)
    registry.register("group_recompute", group_recompute_handler)
    registry.register("account_snapshot", account_snapshot_handler)
    registry.register("work_discover", work_discover_handler)
    registry.register("work_detail", work_detail_handler)
    registry.register("work_snapshot", work_snapshot_handler)
    registry.register("work_metrics", work_metrics_handler)
    registry.register("metrics_recompute", metrics_recompute_handler)
    registry.register("hot_snapshot", hot_snapshot_handler)
    registry.register("hot_backfill", hot_backfill_handler)
    registry.register("hot_words_compute", hot_words_compute_handler)
    registry.register("work_transcript", work_transcript_handler)
    registry.register("work_analysis", work_analysis_handler)
    registry.register("comment_sync", comment_sync_handler)
    registry.register("comment_replies_sync", comment_replies_sync_handler)
    registry.register("comment_cluster", comment_cluster_handler)
    registry.register("weekly_report", weekly_report_handler)
    registry.register("my_review_scan", my_review_scan_handler)


__all__ = [
    "HandlerResult",
    "JobHandler",
    "FailureInfo",
    "PermanentJobError",
    "HandlerRegistry",
    "failure_info_from_exception",
    "register_default_handlers",
]
