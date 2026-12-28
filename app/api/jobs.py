"""采集任务中心 API（T1-F6）。

- `GET  /api/jobs/meta`             任务类型/手动触发能力元数据
- `GET  /api/jobs`                  列表（状态/类型/目标筛选 + 分页 + 状态汇总）
- `GET  /api/jobs/{id}`             单任务详情
- `GET  /api/jobs/{id}/attempts`    尝试记录（成功/失败/耗时/错误/返回条目数）
- `POST /api/jobs`                  手动触发指定能力（按 target_type 校验目标存在性与状态）
- `POST /api/jobs/{id}/retry`       对 failed/dead 任务新建一次尝试（新任务行，原任务保留）
- `POST /api/jobs/{id}/cancel`      取消排队中的任务（置 failed + `cancelled_by_user`，worker 不会再认领）
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field

from app import db
from app.config import Settings
from app.errors import AppError, bad_request, conflict, not_found
from app.jobs import queue
from app.trends import service as trends_service

router = APIRouter(prefix="/api/jobs", tags=["jobs"])

JOB_TYPE_LABELS: dict[str, str] = {
    "account_sync": "账号同步 / 自动建档",
    "account_snapshot": "账号粉丝快照",
    "work_discover": "作品发现",
    "work_detail": "作品详情补全",
    "work_snapshot": "作品快照",
    "work_metrics": "单作品指标计算",
    "metrics_recompute": "全量指标重算",
    "group_recompute": "智能分组重算",
    "hot_snapshot": "平台热榜快照",
    "hot_backfill": "热榜缺采补采",
    "hot_words_compute": "赛道热词计算",
    "work_transcript": "文案转写（Whisper）",
    "work_analysis": "爆款拆解（LLM）",
    "comment_sync": "评论采集（T6）",
    "my_account_sync": "我的账号同步",
}

#: 支持在任务中心手动触发的能力（handler 已实现且目标语义明确）
MANUAL_TRIGGERS: tuple[dict[str, str], ...] = (
    {"job_type": "account_sync", "target_type": "account", "note": "同步账号资料与最近作品（含重新建档）"},
    {"job_type": "work_discover", "target_type": "account", "note": "拉取主页最新作品并按边界截断"},
    {"job_type": "account_snapshot", "target_type": "account", "note": "写入当日粉丝/获赞/作品数快照"},
    {"job_type": "work_detail", "target_type": "work", "note": "补全标题/文案/话题/时长/音乐/封面等详情"},
    {"job_type": "work_snapshot", "target_type": "work", "note": "写入一次作品互动快照"},
    {"job_type": "work_metrics", "target_type": "work", "note": "重新计算 E / IR / BI / 起飞指数"},
    {"job_type": "work_transcript", "target_type": "work", "note": "本地 Whisper 转写口播文案"},
    {"job_type": "work_analysis", "target_type": "work", "note": "LLM 爆款拆解（需配置 LLM_API_KEY）"},
    {"job_type": "hot_snapshot", "target_type": "hot_board", "note": "抓取当前 30 分钟槽位的平台热榜"},
    {"job_type": "hot_backfill", "target_type": "all", "note": "扫描最近 24h 缺失热榜槽位并补采"},
    {"job_type": "hot_words_compute", "target_type": "all", "note": "计算指定周（缺省上一完整周）赛道热词"},
    {"job_type": "metrics_recompute", "target_type": "all", "note": "全量作品指标重算"},
    {"job_type": "group_recompute", "target_type": "all", "note": "全量智能分组成员重算"},
)
_MANUAL_BY_TYPE: dict[str, dict[str, str]] = {item["job_type"]: item for item in MANUAL_TRIGGERS}

_JOB_COLUMNS = (
    "j.id::text, j.job_type, j.target_type, j.target_id, j.dedupe_key, j.priority, j.status, j.attempts, "
    "j.max_attempts, j.scheduled_for, j.started_at, j.finished_at, j.last_error, j.payload, j.adapter, "
    "j.created_at, j.updated_at"
)
_JOB_KEYS = (
    "id", "job_type", "target_type", "target_id", "dedupe_key", "priority", "status", "attempts",
    "max_attempts", "scheduled_for", "started_at", "finished_at", "last_error", "payload", "adapter",
    "created_at", "updated_at",
)
_ATTEMPT_COLUMNS = (
    "id, attempt_no, adapter, ok, http_status, error, duration_ms, items_count, request_info, created_at"
)
_ATTEMPT_KEYS = (
    "id", "attempt_no", "adapter", "ok", "http_status", "error", "duration_ms", "items_count", "request_info",
    "created_at",
)


class JobCreateRequest(BaseModel):
    job_type: str = Field(min_length=1, max_length=60)
    target_id: str | None = Field(default=None, max_length=200, description="account/work 的 UUID；hot_board 的 board_type；all 可省略")
    payload: dict[str, Any] = Field(default_factory=dict)


def _connect(request: Request):
    settings: Settings = request.app.state.settings
    return db.connect(settings.database_url, connect_timeout=3)


def _parse_job_id(job_id: str) -> str:
    try:
        return str(uuid.UUID(job_id))
    except (ValueError, AttributeError, TypeError):
        raise not_found("job", job_id) from None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return queue.ensure_utc(value).isoformat()
    return value


def _shape_job(row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    item["job_type_label"] = JOB_TYPE_LABELS.get(item["job_type"], item["job_type"])
    item["triggerable"] = item["job_type"] in _MANUAL_BY_TYPE
    for key in ("scheduled_for", "started_at", "finished_at", "created_at", "updated_at"):
        item[key] = _iso(item.get(key))
    item["payload"] = dict(item.get("payload") or {})
    return item


def _attach_target_labels(conn: Any, items: list[dict[str, Any]]) -> None:
    account_ids = list({item["target_id"] for item in items if item["target_type"] == "account" and item["target_id"]})
    work_ids: list[str] = []
    for item in items:
        if item["target_type"] == "work" and item["target_id"]:
            try:
                work_ids.append(str(uuid.UUID(item["target_id"])))
            except ValueError:
                continue
    accounts: dict[str, str] = {}
    works: dict[str, str] = {}
    if account_ids:
        for row in conn.execute("SELECT id::text, nickname FROM accounts WHERE id::text = ANY(%s)", (account_ids,)).fetchall():
            accounts[row[0]] = row[1]
    if work_ids:
        for row in conn.execute(
            "SELECT id::text, COALESCE(NULLIF(title, ''), platform_work_id) FROM works WHERE id::text = ANY(%s)",
            (list(set(work_ids)),),
        ).fetchall():
            works[row[0]] = row[1]
    for item in items:
        if item["target_type"] == "account":
            item["target_label"] = accounts.get(item["target_id"])
        elif item["target_type"] == "work":
            item["target_label"] = works.get(str(item["target_id"]))
        elif item["target_type"] == "hot_board":
            item["target_label"] = trends_service.BOARD_LABELS.get(item["target_id"], item["target_id"])
        else:
            item["target_label"] = None


def _serialize_attempt(row: tuple[Any, ...]) -> dict[str, Any]:
    item = dict(zip(_ATTEMPT_KEYS, row))
    item["request_info"] = dict(item.get("request_info") or {})
    item["created_at"] = _iso(item.get("created_at"))
    return item


@router.get("/meta")
def jobs_meta() -> dict:
    """任务类型标签与手动触发能力说明（前端筛选/触发面板用）。"""
    return {
        "job_type_labels": JOB_TYPE_LABELS,
        "manual_triggers": [dict(item) for item in MANUAL_TRIGGERS],
        "statuses": ["queued", "running", "succeeded", "failed", "dead"],
        "target_types": ["account", "work", "hot_board", "all"],
        "defaults": {"page_size": 20, "max_page_size": 100, "manual_priority": queue.JOB_PRIORITIES},
    }


@router.get("")
def list_jobs(
    request: Request,
    status: str | None = Query(default=None, description="queued / running / succeeded / failed / dead"),
    job_type: str | None = Query(default=None),
    target_type: str | None = Query(default=None),
    target_id: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    """任务列表（筛选 + 分页 + 按当前筛选条件的各状态计数）。"""
    if status is not None and status not in ("queued", "running", "succeeded", "failed", "dead"):
        raise bad_request(f"不支持的 status：{status!r}（允许 queued / running / succeeded / failed / dead）")
    if job_type is not None and job_type not in queue.JOB_TYPES:
        raise bad_request(f"不支持的 job_type：{job_type!r}")
    if target_type is not None and target_type not in ("account", "work", "hot_board", "all"):
        raise bad_request(f"不支持的 target_type：{target_type!r}")

    conditions: list[str] = []
    params: list[Any] = []
    if job_type:
        conditions.append("j.job_type = %s")
        params.append(job_type)
    if target_type:
        conditions.append("j.target_type = %s")
        params.append(target_type)
    if target_id:
        conditions.append("j.target_id = %s")
        params.append(target_id)
    base_where = ("WHERE " + " AND ".join(conditions)) if conditions else ""

    with _connect(request) as conn:
        summary_rows = conn.execute(
            f"SELECT j.status, count(*)::int FROM collection_jobs j {base_where} GROUP BY j.status",
            params,
        ).fetchall()
        summary = {key: 0 for key in ("queued", "running", "succeeded", "failed", "dead")}
        for row in summary_rows:
            summary[str(row[0])] = int(row[1])

        where_sql = base_where
        where_params = list(params)
        if status:
            where_sql = f"{base_where} {'AND' if base_where else 'WHERE'} j.status = %s"
            where_params.append(status)
        total = int(conn.execute(f"SELECT count(*) FROM collection_jobs j {where_sql}", where_params).fetchone()[0])
        cursor = conn.execute(
            f"SELECT {_JOB_COLUMNS} FROM collection_jobs j {where_sql} "
            "ORDER BY j.created_at DESC, j.id DESC LIMIT %s OFFSET %s",
            [*where_params, page_size, (page - 1) * page_size],
        )
        columns = [desc.name for desc in cursor.description]
        items = [_shape_job(dict(zip(columns, row))) for row in cursor.fetchall()]
        _attach_target_labels(conn, items)

    pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": pages,
        "summary": summary,
        "generated_at": _now().isoformat(),
    }


@router.get("/{job_id}")
def get_job(job_id: str, request: Request) -> dict:
    normalized = _parse_job_id(job_id)
    with _connect(request) as conn:
        cursor = conn.execute(f"SELECT {_JOB_COLUMNS} FROM collection_jobs j WHERE j.id = %s", (normalized,))
        row = cursor.fetchone()
        if row is None:
            raise not_found("job", job_id)
        columns = [desc.name for desc in cursor.description]
        item = _shape_job(dict(zip(columns, row)))
        _attach_target_labels(conn, [item])
    return item


@router.get("/{job_id}/attempts")
def job_attempts(job_id: str, request: Request) -> dict:
    normalized = _parse_job_id(job_id)
    with _connect(request) as conn:
        exists = conn.execute("SELECT 1 FROM collection_jobs WHERE id = %s", (normalized,)).fetchone()
        if exists is None:
            raise not_found("job", job_id)
        rows = conn.execute(
            f"SELECT {_ATTEMPT_COLUMNS} FROM collection_attempts WHERE job_id = %s ORDER BY attempt_no DESC, id DESC",
            (normalized,),
        ).fetchall()
    items = [_serialize_attempt(row) for row in rows]
    return {"job_id": normalized, "items": items, "total": len(items)}


def _validate_and_prepare(
    conn: Any, payload: JobCreateRequest, now: datetime
) -> tuple[str, str, str, str, dict[str, Any]]:
    """校验手动触发入参并返回 (job_type, target_type, target_id, dedupe_key, payload)。"""
    job_type = payload.job_type.strip()
    if job_type not in _MANUAL_BY_TYPE:
        raise AppError(
            "JOB_TYPE_NOT_ALLOWED",
            f"该任务类型不支持手动触发：{job_type!r}",
            status_code=400,
            details={"allowed": [item["job_type"] for item in MANUAL_TRIGGERS]},
        )
    target_type = queue.JOB_TARGET_TYPES[job_type]
    raw_target = (payload.target_id or "").strip()
    extra = dict(payload.payload or {})

    if target_type == "account":
        if not raw_target:
            raise bad_request("该任务需要提供 target_id（账号 UUID）")
        try:
            account_id = str(uuid.UUID(raw_target))
        except ValueError:
            raise bad_request(f"target_id 不是合法的账号 UUID：{raw_target!r}") from None
        row = conn.execute(
            "SELECT role, status, build_status FROM accounts WHERE id = %s", (account_id,)
        ).fetchone()
        if row is None:
            raise not_found("account", raw_target)
        role, status, build_status = row[0], row[1], row[2]
        if role == "dropped":
            raise conflict("账号已弃用（dropped），不会产生采集任务")
        if status != "active":
            raise AppError(
                "ACCOUNT_NOT_ACTIVE",
                f"账号当前状态为 {status}，请先在账号池恢复为 active 后再触发采集",
                status_code=409,
                details={"account_id": account_id, "status": status},
            )
        if build_status == "pending" and job_type != "account_sync":
            raise conflict("账号正在建档中（pending），请等待建档完成或先触发 account_sync")
        dedupe_key = f"{job_type}:{account_id}"
        return job_type, target_type, account_id, dedupe_key, extra

    if target_type == "work":
        if not raw_target:
            raise bad_request("该任务需要提供 target_id（作品 UUID）")
        try:
            work_id = str(uuid.UUID(raw_target))
        except ValueError:
            raise bad_request(f"target_id 不是合法的作品 UUID：{raw_target!r}") from None
        exists = conn.execute("SELECT 1 FROM works WHERE id = %s", (work_id,)).fetchone()
        if exists is None:
            raise not_found("work", raw_target)
        if job_type == "work_transcript":
            extra = {"force": bool(extra.get("force", False))}
        else:
            extra = {}
        dedupe_key = f"{job_type}:{work_id}"
        return job_type, target_type, work_id, dedupe_key, extra

    if target_type == "hot_board":
        board_type = raw_target or trends_service.DEFAULT_BOARD_TYPE
        try:
            board_type = trends_service._validate_board_type(board_type)
        except trends_service.HotBoardQueryError as exc:
            raise bad_request(str(exc)) from None
        slot = trends_service.floor_slot(now)
        dedupe_key = f"hot_snapshot:{board_type}:{slot.isoformat()}"
        return job_type, target_type, board_type, dedupe_key, {"snapshot_at": slot.isoformat()}

    # target_type == "all"
    if job_type == "hot_backfill":
        board_type = str(extra.get("board_type") or raw_target or trends_service.DEFAULT_BOARD_TYPE)
        try:
            board_type = trends_service._validate_board_type(board_type)
        except trends_service.HotBoardQueryError as exc:
            raise bad_request(str(exc)) from None
        return job_type, "all", "*", f"hot_backfill:{board_type}:recent", {"board_type": board_type}
    if job_type == "hot_words_compute":
        from app.trends.hot_words import HotWordQueryError, current_week_start, parse_week

        body: dict[str, Any] = {}
        raw_week = extra.get("stat_week")
        if raw_week:
            try:
                stat_week = parse_week(str(raw_week), field="stat_week")
                body["stat_week"] = stat_week.isoformat()
            except HotWordQueryError as exc:
                raise bad_request(str(exc)) from None
            if stat_week > current_week_start(now):
                raise bad_request("stat_week 不能晚于本周")
        else:
            body["stat_week"] = (current_week_start(now) - timedelta(days=7)).isoformat()
        if extra.get("track_id"):
            body["track_id"] = str(extra["track_id"])
            dedupe = f"hot_words:{body['track_id']}:{body['stat_week']}"
        else:
            dedupe = f"hot_words:all:{body['stat_week']}"
        return job_type, "all", "*", dedupe, body
    if job_type == "metrics_recompute":
        return job_type, "all", "*", "metrics_recompute:all", {}
    if job_type == "group_recompute":
        return job_type, "all", "*", "group_recompute:all", {}
    return job_type, "all", "*", f"{job_type}:all", {}


@router.post("")
def create_job(payload: JobCreateRequest, request: Request, response: Response) -> dict:
    """手动触发指定能力：新建任务入队（活跃去重键命中时返回已有任务，200）。"""
    now = _now()
    with _connect(request) as conn:
        job_type, target_type, target_id, dedupe_key, body = _validate_and_prepare(conn, payload, now)
        job_id = queue.enqueue(
            conn,
            job_type=job_type,
            target_type=target_type,
            target_id=target_id,
            dedupe_key=dedupe_key,
            priority=queue.JOB_PRIORITIES[job_type],
            payload=body,
            now=now,
        )
        if job_id is not None:
            response.status_code = 201
            return {"job_id": job_id, "created": True, "already_running": False, "job_type": job_type, "dedupe_key": dedupe_key}
        existing = conn.execute(
            "SELECT id::text FROM collection_jobs WHERE dedupe_key = %s AND status IN ('queued', 'running') LIMIT 1",
            (dedupe_key,),
        ).fetchone()
        response.status_code = 200
        return {
            "job_id": str(existing[0]) if existing else None,
            "created": False,
            "already_running": True,
            "job_type": job_type,
            "dedupe_key": dedupe_key,
        }


@router.post("/{job_id}/retry")
def retry_job(job_id: str, request: Request, response: Response) -> dict:
    """对 failed / dead 任务新建一次尝试（新任务行，沿用类型/目标/payload/去重键；原任务保留）。"""
    normalized = _parse_job_id(job_id)
    now = _now()
    with _connect(request) as conn:
        row = conn.execute(
            "SELECT job_type, target_type, target_id, dedupe_key, priority, max_attempts, status, payload "
            "FROM collection_jobs WHERE id = %s",
            (normalized,),
        ).fetchone()
        if row is None:
            raise not_found("job", job_id)
        job_type, target_type, target_id, dedupe_key, priority, max_attempts, status, payload = row
        if status in ("queued", "running"):
            raise conflict("任务仍在排队/运行中，无法重试", details={"status": status})
        if status == "succeeded":
            raise conflict("已成功的任务不支持重试（如需再次执行请新建手动任务）", details={"status": status})
        new_id = queue.enqueue(
            conn,
            job_type=job_type,
            target_type=target_type,
            target_id=target_id,
            dedupe_key=dedupe_key,
            priority=int(priority),
            max_attempts=int(max_attempts),
            payload=dict(payload or {}),
            now=now,
        )
        if new_id is None:
            raise conflict("已存在同去重键的活跃任务，请稍后重试", details={"dedupe_key": dedupe_key})
        response.status_code = 201
        return {
            "job_id": new_id,
            "retried_from": normalized,
            "status": "queued",
            "dedupe_key": dedupe_key,
            "job_type": job_type,
        }


@router.post("/{job_id}/cancel")
def cancel_job(job_id: str, request: Request) -> dict:
    """取消排队中的任务：置 failed + `cancelled_by_user`，worker 之后不会再认领。"""
    normalized = _parse_job_id(job_id)
    now = _now()
    with _connect(request) as conn:
        row = conn.execute("SELECT status FROM collection_jobs WHERE id = %s", (normalized,)).fetchone()
        if row is None:
            raise not_found("job", job_id)
        status = row[0]
        if status == "running":
            raise AppError(
                "JOB_RUNNING",
                "运行中的任务无法取消，请等待执行结束（或结束后重试）",
                status_code=409,
                details={"status": status},
            )
        if status != "queued":
            raise AppError(
                "JOB_NOT_CANCELLABLE",
                f"仅排队中的任务可以取消（当前状态：{status}）",
                status_code=409,
                details={"status": status},
            )
        updated = conn.execute(
            "UPDATE collection_jobs SET status = 'failed', finished_at = %s, last_error = 'cancelled_by_user' "
            "WHERE id = %s AND status = 'queued' RETURNING id::text",
            (now, normalized),
        ).fetchone()
        if updated is None:
            raise conflict("任务状态已变化（可能已被 worker 认领），取消未生效")
    return {"job_id": normalized, "status": "failed", "cancelled": True, "last_error": "cancelled_by_user"}
