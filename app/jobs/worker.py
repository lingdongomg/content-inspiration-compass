"""Worker：认领并执行 collection_jobs（T1-F3/T1-F4）。"""

from __future__ import annotations

import logging
import time
from datetime import datetime

from app import db
from app.collectors.pacing import account_scope
from app.jobs import circuit, queue
from app.jobs.handlers import HandlerRegistry, HandlerResult, failure_info_from_exception

logger = logging.getLogger("tracklens.worker")


class Worker:
    """单任务串行执行的 worker；每次 run_once 认领并处理一条到期任务。"""

    def __init__(
        self,
        *,
        database_url: str,
        handlers: HandlerRegistry,
        poll_interval: float = 2.0,
    ) -> None:
        self._database_url = database_url
        self._handlers = handlers
        self._poll_interval = float(poll_interval)

    @property
    def poll_interval(self) -> float:
        return self._poll_interval

    def recover(self, *, now: datetime | None = None) -> int:
        """启动恢复：回收上次进程遗留的 running 任务。"""
        with db.connect(self._database_url, connect_timeout=5) as conn:
            count = queue.recover_interrupted(conn, now=now)
        if count:
            logger.warning(
                "worker.recovered_interrupted_jobs",
                extra={"event": "worker_recovered", "count": count},
            )
        return count

    def _finalize_terminal_failure(self, conn, job, error: str, *, now: datetime) -> None:
        """P0 遗留任务：Worker 把任务判为 nonretryable/耗尽（含账号熔断）时，同步业务表终态避免卡住 pending。"""
        if job.job_type == queue.JOB_COMMENT_REPLIES_SYNC:
            from app.comments.service import mark_comment_replies_sync_failed

            mark_comment_replies_sync_failed(conn, job.target_id, error)
        elif job.job_type == queue.JOB_ACCOUNT_RESOLVE:
            from app.accounts.service import mark_resolve_job_failed

            mark_resolve_job_failed(conn, (job.payload or {}).get("resolve_id"), error, now=now)

    def run_once(self, *, now: datetime | None = None) -> bool:
        """认领并执行一条到期任务；没有可执行任务时返回 False。"""
        current = queue.ensure_utc(now)
        with db.connect(self._database_url, connect_timeout=5) as conn:
            job = queue.claim_next(conn, now=current)
            if job is None:
                return False

            account_id = circuit.account_id_for_job(conn, job)
            handler = self._handlers.get(job.job_type)
            started = time.perf_counter()

            if handler is None:
                error = f"no handler registered for job_type '{job.job_type}'"
                queue.fail(conn, job, error=error, retryable=False, now=current, duration_ms=0)
                self._finalize_terminal_failure(conn, job, error, now=current)
                logger.error(
                    "worker.job.no_handler",
                    extra={
                        "event": "job_failed",
                        "job_id": job.id,
                        "job_type": job.job_type,
                        "job_status": "failed",
                        "error": error,
                    },
                )
                return True

            try:
                with account_scope(account_id):
                    result = handler(job) or HandlerResult()
            except Exception as exc:  # noqa: BLE001 - 任务失败必须落库并继续循环
                info = failure_info_from_exception(exc)
                duration_ms = int((time.perf_counter() - started) * 1000)

                if circuit.is_login_invalid_signal(exc):
                    cancelled = 0
                    if account_id:
                        cancelled = circuit.mark_account_login_required(
                            conn,
                            account_id,
                            now=current,
                            reason=info.error,
                        )
                    queue.fail(
                        conn,
                        job,
                        error=f"ACCOUNT_LOGIN_REQUIRED: {info.error}",
                        retryable=False,
                        http_status=info.http_status,
                        duration_ms=duration_ms,
                        now=current,
                    )
                    self._finalize_terminal_failure(conn, job, f"ACCOUNT_LOGIN_REQUIRED: {info.error}", now=current)
                    logger.error(
                        "worker.job.login_required",
                        extra={
                            "event": "account_login_required",
                            "job_id": job.id,
                            "job_type": job.job_type,
                            "account_id": account_id,
                            "cancelled_jobs": cancelled,
                            "error": info.error,
                        },
                    )
                    return True

                new_status = queue.fail(
                    conn,
                    job,
                    error=info.error,
                    retryable=info.retryable,
                    retry_after=info.retry_after,
                    http_status=info.http_status,
                    duration_ms=duration_ms,
                    now=current,
                )
                if new_status != "queued":
                    self._finalize_terminal_failure(conn, job, info.error, now=current)
                if circuit.is_collector_auth_error(exc):
                    logger.error(
                        "worker.job.collector_auth_error",
                        extra={
                            "event": "collector_auth_error",
                            "job_id": job.id,
                            "job_type": job.job_type,
                            "hint": "check COLLECTOR_API_KEY / API key scopes",
                            "error": info.error,
                        },
                    )
                log = logger.warning if new_status == "queued" else logger.error
                log(
                    "worker.job.failed",
                    extra={
                        "event": "job_failed",
                        "job_id": job.id,
                        "job_type": job.job_type,
                        "attempts": job.attempts,
                        "job_status": new_status,
                        "error": info.error,
                    },
                )
                return True

            duration_ms = int((time.perf_counter() - started) * 1000)
            queue.complete(
                conn,
                job,
                now=current,
                items_count=result.items_count,
                adapter=result.adapter,
                http_status=result.http_status,
                duration_ms=duration_ms,
                request_info=result.request_info,
            )
            logger.info(
                "worker.job.succeeded",
                extra={
                    "event": "job_succeeded",
                    "job_id": job.id,
                    "job_type": job.job_type,
                    "attempts": job.attempts,
                    "items_count": result.items_count,
                    "duration_ms": duration_ms,
                },
            )
            return True
