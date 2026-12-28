"""账号添加与自动建档服务（T2-F1）。

- add_account：解析输入（主页链接 / 分享口令 / sec_uid）→ 幂等创建待建档账号并入队 account_sync；
- rebuild_account：重置建档状态并重新入队；
- get_account_detail：账号摘要 + 最近作品（≤10 条）；
- run_account_sync：account_sync 任务处理器核心逻辑（拉取资料 + 最近作品并落库）。
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime
from typing import Any

from app.accounts.parsing import AccountInputError, ParsedAccountRef, parse_account_input
from app.collectors import (
    CAP_PROFILE,
    CapabilityNotConfiguredError,
    CollectorError,
    get_registry,
)
from app.collectors.models import (
    AccountProfile,
    Page,
    WorkBrief,
)
from app.jobs import queue
from app.jobs.handlers import HandlerResult, PermanentJobError, failure_info_from_exception
from app.jobs.queue import JobRow, ensure_utc
from app.works.repository import upsert_work_brief

logger = logging.getLogger("tracklens.accounts")

ROLE_ALLOWED = ("me", "benchmark", "cross", "observe")
ROLE_VALUES = ("me", "benchmark", "cross", "observe", "dropped")
STATUS_PATCHABLE = ("active", "paused")
_UNSET: Any = object()

_ACCOUNT_COLUMNS = (
    "id::text, platform, platform_uid, nickname, avatar_url, douyin_id, bio, verified, "
    "followers, following_count, total_likes, works_count, role, status, build_status, "
    "build_error, note, track_id::text, last_synced_at"
)
_ACCOUNT_KEYS = (
    "id",
    "platform",
    "sec_uid",
    "nickname",
    "avatar_url",
    "douyin_id",
    "bio",
    "verified",
    "followers",
    "following_count",
    "total_likes",
    "works_count",
    "role",
    "status",
    "build_status",
    "build_error",
    "note",
    "track_id",
    "last_synced_at",
)

# 兼容以旧名字导入
__all__ = [
    "AccountInputError",
    "AccountNotFoundError",
    "AccountDroppedError",
    "AccountStateError",
    "TrackNotFoundError",
    "ParsedAccountRef",
    "ROLE_VALUES",
    "add_account",
    "submit_account_input",
    "get_resolve_request",
    "mark_resolve_job_failed",
    "run_account_resolve",
    "rebuild_account",
    "get_account_detail",
    "get_account_summary",
    "update_account",
    "me_binding",
    "run_account_sync",
]


class AccountNotFoundError(LookupError):
    pass


class AccountDroppedError(ValueError):
    pass


class TrackNotFoundError(ValueError):
    pass


class AccountStateError(ValueError):
    """账号当前状态不允许该操作（API 层映射为 409 CONFLICT）。"""


def _account_from_row(row: tuple[Any, ...]) -> dict[str, Any]:
    return dict(zip(_ACCOUNT_KEYS, row))


def _get_account(conn: Any, account_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {_ACCOUNT_COLUMNS} FROM accounts WHERE id = %s",
        (account_id,),
    ).fetchone()
    return _account_from_row(row) if row else None


def get_account_summary(conn: Any, account_id: str) -> dict[str, Any] | None:
    """账号摘要（不含 recent_works）；不存在返回 None。供画像卡/快照等模块复用。"""
    return _get_account(conn, account_id)


def _validate_resolved_sec_uid(platform: str, resolved: Any) -> str:
    if platform == "douyin":
        if not resolved or not isinstance(resolved, str) or len(resolved) < 24 or not resolved.startswith("MS4wLjABAAAA"):
            raise AccountInputError(
                "无法从该链接解析出抖音账号：请打开链接后粘贴最终的主页链接（含 /user/）或 sec_uid"
            )
        return resolved
    if not resolved or not isinstance(resolved, str) or not resolved.strip():
        raise AccountInputError(
            f"无法从该链接解析出{platform}账号：请打开链接后粘贴最终的主页链接或账号 ID"
        )
    return resolved.strip()


def _resolver_for(adapter: Any) -> Any:
    return getattr(adapter, "resolve_account_sec_uid", None) or getattr(adapter, "resolve_account_identity", None)


def _resolve_sec_uid(
    conn: Any,
    parsed: ParsedAccountRef,
    raw_input: str,
    *,
    adapter: Any | None,
) -> str:
    if parsed.sec_uid:
        return parsed.sec_uid
    platform = parsed.platform
    if adapter is None:
        adapter = get_registry().backend_for(CAP_PROFILE, platform=platform)
    resolver = _resolver_for(adapter)
    if not callable(resolver):
        raise AccountInputError(
            f"当前采集器不支持自动解析链接，请粘贴主页链接（含账号路径）或账号 ID（{platform}）"
        )
    resolved = resolver(parsed.raw_url or raw_input)
    return _validate_resolved_sec_uid(platform, resolved)


def _normalize_add_args(role: str, note: str | None) -> str | None:
    if role not in ROLE_ALLOWED:
        raise ValueError(f"invalid role: {role!r} (allowed: {', '.join(ROLE_ALLOWED)})")
    return note.strip()[:500] if isinstance(note, str) and note.strip() else None


def _ensure_track_exists(conn: Any, track_id: str | None) -> None:
    if track_id is None:
        return
    exists = conn.execute("SELECT 1 FROM tracks WHERE id = %s", (track_id,)).fetchone()
    if exists is None:
        raise TrackNotFoundError(f"track not found: {track_id}")


def add_account(
    conn: Any,
    raw_input: str,
    *,
    role: str = "benchmark",
    note: str | None = None,
    track_id: str | None = None,
    adapter: Any | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """添加账号：解析输入 → 幂等创建/复用账号 → 入队 account_sync；返回 {account, created, job_id, resolved_sec_uid}。"""
    note_text = _normalize_add_args(role, note)
    parsed = parse_account_input(raw_input)
    sec_uid = _resolve_sec_uid(conn, parsed, raw_input, adapter=adapter)
    _ensure_track_exists(conn, track_id)
    return _add_account_with_identity(
        conn,
        platform=parsed.platform,
        sec_uid=sec_uid,
        role=role,
        note_text=note_text,
        track_id=track_id,
        now=now,
    )


def _add_account_with_identity(
    conn: Any,
    *,
    platform: str,
    sec_uid: str,
    role: str,
    note_text: str | None,
    track_id: str | None,
    now: datetime | None,
) -> dict[str, Any]:
    """已知 (platform, sec_uid) 时幂等创建/复用账号并确保 pending 账号有 account_sync 任务。"""
    _ensure_track_exists(conn, track_id)
    with conn.transaction():
        existing = conn.execute(
            f"SELECT {_ACCOUNT_COLUMNS} FROM accounts WHERE platform = %s AND platform_uid = %s FOR UPDATE",
            (platform, sec_uid),
        ).fetchone()

        if existing is not None:
            account = _account_from_row(existing)
            job_id: str | None = None
            if account["build_status"] == "failed":
                conn.execute(
                    "UPDATE accounts SET build_status = 'pending', build_error = NULL WHERE id = %s",
                    (account["id"],),
                )
                account["build_status"] = "pending"
                account["build_error"] = None
            if account["build_status"] == "pending":
                job_id = queue.enqueue(
                    conn,
                    job_type=queue.JOB_ACCOUNT_SYNC,
                    target_type="account",
                    target_id=account["id"],
                    dedupe_key=f"account_sync:{account['id']}",
                    priority=5,
                    payload={"trigger": "onboarding"},
                    now=now,
                )
                account = _get_account(conn, account["id"]) or account
            return {
                "account": account,
                "created": False,
                "job_id": job_id,
                "resolved_sec_uid": sec_uid,
            }

        inserted = conn.execute(
            """
            INSERT INTO accounts (platform, platform_uid, role, status, build_status, note, track_id)
            VALUES (%s, %s, %s, 'active', 'pending', %s, %s)
            RETURNING id::text
            """,
            (platform, sec_uid, role, note_text, track_id),
        ).fetchone()
        account_id = str(inserted[0])
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_ACCOUNT_SYNC,
            target_type="account",
            target_id=account_id,
            dedupe_key=f"account_sync:{account_id}",
            priority=5,
            payload={"trigger": "onboarding"},
            now=now,
        )
        account = _get_account(conn, account_id)
        assert account is not None
        return {
            "account": account,
            "created": True,
            "job_id": job_id,
            "resolved_sec_uid": sec_uid,
        }


# --------------------------------------------------------------------------- P0-4 异步链接解析


_RESOLVE_COLUMNS = (
    "id::text, input, platform, role, note, track_id::text, status, sec_uid, account_id::text, "
    "account_created, result_job_id::text, error_code, error_message, created_at, finished_at"
)
_RESOLVE_KEYS = (
    "resolve_id", "input", "platform", "role", "note", "track_id", "status", "sec_uid", "account_id",
    "account_created", "job_id", "error_code", "error_message", "created_at", "finished_at",
)


def _resolve_from_row(row: tuple[Any, ...]) -> dict[str, Any]:
    data = dict(zip(_RESOLVE_KEYS, row))
    data["created"] = bool(data.pop("account_created"))
    return data


def _active_resolve_job_id(conn: Any, resolve_id: str) -> str | None:
    row = conn.execute(
        "SELECT id::text FROM collection_jobs WHERE dedupe_key = %s AND status IN ('queued', 'running')",
        (f"account_resolve:{resolve_id}",),
    ).fetchone()
    return str(row[0]) if row else None


def _resolving_payload(resolve_id: str, *, job_id: str | None, input_text: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": "resolving",
        "resolve_id": resolve_id,
        "job_id": job_id,
        "created": False,
        "account": None,
        "resolved_sec_uid": None,
        "message": "链接解析已转入后台任务，解析完成后自动加入账号列表并开始建档",
    }
    if input_text is not None:
        payload["input"] = input_text
    return payload


def submit_account_input(
    conn: Any,
    raw_input: str,
    *,
    role: str = "benchmark",
    note: str | None = None,
    track_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """账号添加入口（API 使用）：可直接识别的主页链接/ID 同步建档；短链/分享口令提交后台解析。

    P0-4：网络解析（采集器 resolve-url / 短链跳转解析）不在 HTTP 请求线程内执行；
    返回 `status='resolving'` + resolve_id，配合 GET /api/accounts/resolves/{id} 轮询。
    """
    note_text = _normalize_add_args(role, note)
    parsed = parse_account_input(raw_input)
    if parsed.sec_uid:
        result = add_account(
            conn,
            raw_input,
            role=role,
            note=note,
            track_id=track_id,
            now=now,
        )
        result["status"] = "resolved"
        return result

    _ensure_track_exists(conn, track_id)
    raw_text = raw_input.strip()
    input_hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()

    with conn.transaction():
        existing = conn.execute(
            f"SELECT {_RESOLVE_COLUMNS} FROM account_resolve_requests "
            "WHERE input_hash = %s AND status IN ('pending', 'resolving') FOR UPDATE",
            (input_hash,),
        ).fetchone()
        if existing is not None:
            data = _resolve_from_row(existing)
            job_id = _active_resolve_job_id(conn, data["resolve_id"])
            if job_id is None:
                job_id = queue.enqueue(
                    conn,
                    job_type=queue.JOB_ACCOUNT_RESOLVE,
                    target_type="all",
                    target_id="*",
                    dedupe_key=f"account_resolve:{data['resolve_id']}",
                    priority=queue.JOB_PRIORITIES[queue.JOB_ACCOUNT_RESOLVE],
                    payload={"resolve_id": data["resolve_id"]},
                    now=now,
                )
            return _resolving_payload(data["resolve_id"], job_id=job_id, input_text=raw_text)

        inserted = conn.execute(
            """
            INSERT INTO account_resolve_requests (input, input_hash, platform, role, note, track_id)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id::text
            """,
            (raw_text, input_hash, parsed.platform, role, note_text, track_id),
        ).fetchone()
        assert inserted is not None
        resolve_id = str(inserted[0])
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_ACCOUNT_RESOLVE,
            target_type="all",
            target_id="*",
            dedupe_key=f"account_resolve:{resolve_id}",
            priority=queue.JOB_PRIORITIES[queue.JOB_ACCOUNT_RESOLVE],
            payload={"resolve_id": resolve_id},
            now=now,
        )
    return _resolving_payload(resolve_id, job_id=job_id, input_text=raw_text)


def mark_resolve_job_failed(conn: Any, resolve_id: Any, error: str, *, now: datetime | None = None) -> None:
    """Worker 终端失败回调：任务 failed/dead 或账号熔断时，将解析请求同步为 failed，避免永久 pending。"""
    try:
        normalized = str(uuid.UUID(str(resolve_id)))
    except (ValueError, AttributeError, TypeError):
        return
    _mark_resolve_failed(
        conn,
        normalized,
        "ACCOUNT_RESOLVE_FAILED",
        str(error)[:1000],
        now=ensure_utc(now),
    )


def get_resolve_request(conn: Any, resolve_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {_RESOLVE_COLUMNS} FROM account_resolve_requests WHERE id = %s",
        (resolve_id,),
    ).fetchone()
    if row is None:
        return None
    data = _resolve_from_row(row)
    account = _get_account(conn, data["account_id"]) if data.get("account_id") else None
    data["account"] = account
    return data


def _mark_resolve_failed(conn: Any, resolve_id: str, code: str, message: str, *, now: datetime) -> None:
    conn.execute(
        """
        UPDATE account_resolve_requests
        SET status = 'failed', error_code = %s, error_message = %s, finished_at = %s
        WHERE id = %s AND status <> 'succeeded'
        """,
        (code[:100], message[:1000], now, resolve_id),
    )


def _mark_resolve_retryable(conn: Any, resolve_id: str, message: str) -> None:
    conn.execute(
        """
        UPDATE account_resolve_requests
        SET status = CASE WHEN status = 'resolving' THEN 'pending' ELSE status END,
            error_message = %s
        WHERE id = %s AND status NOT IN ('succeeded', 'failed')
        """,
        (message[:1000], resolve_id),
    )


def run_account_resolve(
    conn: Any,
    job: JobRow,
    *,
    adapter: Any | None = None,
    now: datetime | None = None,
) -> HandlerResult:
    """account_resolve 任务（Worker）：在后台用采集器解析短链/分享口令，成功后自动建档并入队 account_sync。"""
    current = ensure_utc(now)
    resolve_id_raw = (job.payload or {}).get("resolve_id")
    try:
        resolve_id = str(uuid.UUID(str(resolve_id_raw)))
    except (ValueError, AttributeError, TypeError):
        raise PermanentJobError(f"account_resolve job has invalid resolve_id: {resolve_id_raw!r}") from None
    row = conn.execute(
        f"SELECT {_RESOLVE_COLUMNS} FROM account_resolve_requests WHERE id = %s",
        (resolve_id,),
    ).fetchone()
    if row is None:
        raise PermanentJobError(f"account resolve request not found: {resolve_id}")
    data = _resolve_from_row(row)
    if data["status"] == "succeeded" and data.get("account_id"):
        return HandlerResult(
            items_count=1,
            request_info={"resolve_id": resolve_id, "account_id": data["account_id"], "created": data["created"], "idempotent": True},
        )
    if data["status"] == "failed":
        raise PermanentJobError(data.get("error_message") or "账号链接解析失败")

    conn.execute(
        "UPDATE account_resolve_requests SET status = 'resolving', error_code = NULL, error_message = NULL WHERE id = %s",
        (resolve_id,),
    )
    try:
        parsed = parse_account_input(data["input"])
    except AccountInputError as exc:
        _mark_resolve_failed(conn, resolve_id, "INVALID_ACCOUNT_INPUT", str(exc), now=current)
        raise PermanentJobError(str(exc)) from None

    adapter_name: str | None = None
    try:
        if adapter is None:
            adapter = get_registry().backend_for(CAP_PROFILE, platform=parsed.platform)
        adapter_name = getattr(adapter, "name", None)
        resolver = _resolver_for(adapter)
        if not callable(resolver):
            message = f"当前采集器不支持自动解析链接，请粘贴主页链接（含账号路径）或账号 ID（{parsed.platform}）"
            _mark_resolve_failed(conn, resolve_id, "ACCOUNT_RESOLVE_UNSUPPORTED", message, now=current)
            raise PermanentJobError(message)
        try:
            resolved = resolver(parsed.raw_url or data["input"])
        except (CapabilityNotConfiguredError, CollectorError) as exc:
            message = f"{getattr(exc, 'code', type(exc).__name__)}: {getattr(exc, 'message', str(exc))}"
            retryable = bool(getattr(exc, "retryable", False)) and job.attempts < job.max_attempts
            if retryable:
                _mark_resolve_retryable(conn, resolve_id, message)
            else:
                _mark_resolve_failed(conn, resolve_id, str(getattr(exc, "code", "ACCOUNT_RESOLVE_FAILED")), message, now=current)
            raise
        try:
            sec_uid = _validate_resolved_sec_uid(parsed.platform, resolved)
        except AccountInputError as exc:
            _mark_resolve_failed(conn, resolve_id, "ACCOUNT_RESOLVE_FAILED", str(exc), now=current)
            raise PermanentJobError(str(exc)) from None

        result = _add_account_with_identity(
            conn,
            platform=parsed.platform,
            sec_uid=sec_uid,
            role=data["role"],
            note_text=data.get("note"),
            track_id=data.get("track_id"),
            now=current,
        )
        account = result["account"]
        conn.execute(
            """
            UPDATE account_resolve_requests
            SET status = 'succeeded', sec_uid = %s, account_id = %s, account_created = %s,
                result_job_id = %s, error_code = NULL, error_message = NULL, finished_at = %s
            WHERE id = %s
            """,
            (sec_uid, account["id"], bool(result["created"]), result["job_id"], current, resolve_id),
        )
        return HandlerResult(
            items_count=1,
            adapter=adapter_name,
            http_status=200,
            request_info={
                "resolve_id": resolve_id,
                "account_id": account["id"],
                "created": bool(result["created"]),
                "job_id": result["job_id"],
            },
        )
    except PermanentJobError:
        raise
    except CollectorError:
        raise
    except Exception as exc:  # noqa: BLE001
        message = f"{type(exc).__name__}: {exc}"
        if job.attempts >= job.max_attempts:
            _mark_resolve_failed(conn, resolve_id, "ACCOUNT_RESOLVE_FAILED", message, now=current)
        else:
            _mark_resolve_retryable(conn, resolve_id, message)
        raise


def rebuild_account(conn: Any, account_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    """重试建档：重置 build_status=pending 并重新入队 account_sync（活跃任务已存在时 job_id 为 None）。"""
    with conn.transaction():
        row = conn.execute(
            "SELECT id::text, role FROM accounts WHERE id = %s FOR UPDATE",
            (account_id,),
        ).fetchone()
        if row is None:
            raise AccountNotFoundError(account_id)
        if row[1] == "dropped":
            raise AccountDroppedError(account_id)
        conn.execute(
            "UPDATE accounts SET build_status = 'pending', build_error = NULL WHERE id = %s",
            (account_id,),
        )
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_ACCOUNT_SYNC,
            target_type="account",
            target_id=str(row[0]),
            dedupe_key=f"account_sync:{row[0]}",
            priority=5,
            payload={"trigger": "rebuild"},
            now=now,
        )
    return {"account_id": str(row[0]), "job_id": job_id, "build_status": "pending"}


def get_account_detail(conn: Any, account_id: str) -> dict[str, Any] | None:
    """返回账号摘要 + 最近作品（按发布时间倒序最多 10 条）；不存在返回 None。"""
    account = _get_account(conn, account_id)
    if account is None:
        return None
    rows = conn.execute(
        """
        SELECT platform_work_id, title, cover_url, share_url, publish_time, duration_sec,
               digg, comment_count, collect_count, share_count
        FROM works
        WHERE account_id = %s
        ORDER BY publish_time DESC NULLS LAST, first_seen_at DESC, platform_work_id DESC
        LIMIT 10
        """,
        (account_id,),
    ).fetchall()
    account["recent_works"] = [
        {
            "work_id": row[0],
            "title": row[1],
            "cover_url": row[2],
            "web_url": row[3],
            "publish_time": row[4],
            "duration_sec": row[5],
            "stats": {
                "digg": int(row[6] or 0),
                "comment": int(row[7] or 0),
                "collect": int(row[8] or 0),
                "share": int(row[9] or 0),
            },
        }
        for row in rows
    ]
    return account


def _cancel_queued_jobs(conn: Any, account_id: str, *, reason: str, now: datetime) -> int:
    """取消该账号的排队任务（account 目标 + 归属该账号的 work 目标），标记 failed 并写原因。"""
    error_text = reason[:2000]
    result = conn.execute(
        """
        UPDATE collection_jobs
        SET status = 'failed', finished_at = %s, last_error = %s, scheduled_for = NULL
        WHERE status = 'queued'
          AND (
                (target_type = 'account' AND target_id = %s)
             OR (target_type = 'work' AND (
                    payload->>'account_id' = %s
                 OR target_id IN (SELECT id::text FROM works WHERE account_id = %s)
                ))
          )
        """,
        (now, error_text, account_id, account_id, account_id),
    )
    return int(result.rowcount or 0)


def me_binding(conn: Any) -> dict[str, Any]:
    """当前「我的账号」（role='me'）绑定情况；未设置时返回提示文案。"""
    row = conn.execute(
        "SELECT id::text FROM accounts WHERE role = 'me' ORDER BY created_at ASC LIMIT 1"
    ).fetchone()
    if row is None:
        return {
            "me_account_id": None,
            "hint": "尚未设置「我的账号」：请把自有账号的角色设为 me，之后才能进行自有账号数据复盘。",
        }
    return {"me_account_id": str(row[0]), "hint": None}


def update_account(
    conn: Any,
    account_id: str,
    *,
    role: Any = _UNSET,
    status: Any = _UNSET,
    note: Any = _UNSET,
    now: datetime | None = None,
) -> dict[str, Any]:
    """部分更新账号的角色 / 采集状态 / 备注。

    - role=me：把其它已有的 me 自动降为 benchmark（previous_me_account_id 返回被降级账号）；
    - role=dropped：取消该账号排队任务（account_dropped: ...），历史保留；
    - status 仅允许 active/paused 互转：active→paused 取消排队任务（account_paused: ...）；
      login_required/error 状态须走 /resume，不能通过本接口改写；
    - note：None 或空白字符串清空，否则去首尾空白且 ≤500 字符。
    返回 {account, previous_me_account_id, me_account_id, hint}。
    """
    current = ensure_utc(now)

    new_role: str | None = None
    if role is not _UNSET:
        if role not in ROLE_VALUES:
            raise ValueError(f"invalid role: {role!r}")
        new_role = str(role)

    new_status: str | None = None
    if status is not _UNSET:
        if status not in STATUS_PATCHABLE:
            raise ValueError(f"invalid status: {status!r} (only 'active' or 'paused' can be patched)")
        new_status = str(status)

    new_note: str | None = None
    note_changed = note is not _UNSET
    if note_changed:
        if note is None:
            new_note = None
        elif isinstance(note, str):
            stripped = note.strip()
            if len(stripped) > 500:
                raise ValueError("note must be at most 500 characters")
            new_note = stripped or None
        else:
            raise ValueError("note must be a string or null")

    previous_me: str | None = None
    cancelled_jobs = 0

    with conn.transaction():
        row = conn.execute(
            "SELECT id::text, role, status FROM accounts WHERE id = %s FOR UPDATE",
            (account_id,),
        ).fetchone()
        if row is None:
            raise AccountNotFoundError(account_id)
        current_role, current_status = str(row[1]), str(row[2])
        final_role = new_role if new_role is not None else current_role

        if new_status is not None and (final_role == "dropped" or current_role == "dropped"):
            raise AccountStateError("已弃用的账号不参与采集，不能设置采集状态")

        if new_status is not None and new_status != current_status:
            if new_status == "paused":
                if current_status != "active":
                    raise AccountStateError("当前账号不是可暂停状态；登录态异常请先在采集器重新登录并恢复")
                conn.execute("UPDATE accounts SET status = 'paused' WHERE id = %s", (account_id,))
                cancelled_jobs += _cancel_queued_jobs(
                    conn, account_id, reason=f"account_paused: {current.isoformat()}", now=current
                )
            else:  # active
                if current_status != "paused":
                    raise AccountStateError("当前账号登录态异常，请使用恢复采集接口（POST /api/accounts/{id}/resume）")
                conn.execute("UPDATE accounts SET status = 'active' WHERE id = %s", (account_id,))

        if new_role is not None and new_role != current_role:
            if new_role == "me":
                others = conn.execute(
                    "SELECT id::text FROM accounts WHERE role = 'me' AND id <> %s ORDER BY created_at ASC",
                    (account_id,),
                ).fetchall()
                if others:
                    previous_me = str(others[0][0])
                    conn.execute(
                        "UPDATE accounts SET role = 'benchmark' WHERE role = 'me' AND id <> %s",
                        (account_id,),
                    )
            conn.execute("UPDATE accounts SET role = %s WHERE id = %s", (new_role, account_id))
            if new_role == "dropped":
                cancelled_jobs += _cancel_queued_jobs(
                    conn, account_id, reason=f"account_dropped: {current.isoformat()}", now=current
                )

        if note_changed:
            conn.execute("UPDATE accounts SET note = %s WHERE id = %s", (new_note, account_id))

        account = _get_account(conn, account_id)
        binding = me_binding(conn)

    if cancelled_jobs:
        logger.info(
            "account.jobs_cancelled",
            extra={"event": "account_jobs_cancelled", "account_id": account_id, "cancelled_jobs": cancelled_jobs},
        )
    return {
        "account": account,
        "previous_me_account_id": previous_me,
        "me_account_id": binding["me_account_id"],
        "hint": binding["hint"],
    }


def run_account_sync(
    conn: Any,
    job: JobRow,
    *,
    adapter: Any | None = None,
    now: datetime | None = None,
) -> HandlerResult:
    """account_sync 任务核心：拉取账号资料与最近 10 条作品，更新 accounts 并 upsert works。"""
    current = ensure_utc(now)
    try:
        account_id = str(uuid.UUID(str(job.target_id)))
    except (ValueError, AttributeError, TypeError):
        raise PermanentJobError(f"account_sync job has invalid target_id: {job.target_id!r}") from None

    row = conn.execute(
        "SELECT id::text, platform, platform_uid, role, status FROM accounts WHERE id = %s",
        (account_id,),
    ).fetchone()
    if row is None:
        raise PermanentJobError(f"account not found: {account_id}")
    sec_uid, role, status = str(row[2]), str(row[3]), str(row[4])
    platform = str(row[1] or "douyin")
    if role == "dropped":
        raise PermanentJobError(f"account is dropped: {account_id}")
    if status != "active":
        raise PermanentJobError(f"account is not active: {status}")

    if adapter is None:
        from app.collectors import CAP_PROFILE, get_registry

        adapter = get_registry().backend_for(CAP_PROFILE, platform=platform)
    adapter_name = getattr(adapter, "name", None)

    try:
        profile: AccountProfile = adapter.fetch_profile(sec_uid)
        page: Page[WorkBrief] = adapter.fetch_works(sec_uid, count=10)
        works = list(page.items[:10])
        nickname = (profile.nickname or "").strip() or "未命名账号"

        with conn.transaction():
            conn.execute(
                """
                UPDATE accounts
                SET nickname = %s, avatar_url = %s, douyin_id = %s, bio = %s, verified = %s,
                    followers = %s, following_count = %s, total_likes = %s, works_count = %s,
                    build_status = 'ready', build_error = NULL, last_synced_at = %s
                WHERE id = %s
                """,
                (
                    nickname,
                    profile.avatar_url,
                    profile.unique_id,
                    profile.signature,
                    bool(profile.verified),
                    profile.follower_count,
                    profile.following_count,
                    profile.total_likes,
                    profile.works_count,
                    current,
                    account_id,
                ),
            )
            for work in works:
                upsert_work_brief(conn, account_id, work, now=current)
        try:
            from app.tags.service import recompute_account_tags

            recompute_account_tags(conn, account_id, now=current)
        except Exception:  # noqa: BLE001 - 标签计算失败不应让建档回滚/失败
            logger.exception(
                "account.system_tags_failed",
                extra={"event": "account_tags_failed", "account_id": account_id},
            )
        try:
            from app.accounts.snapshots import capture_account_snapshot

            capture_account_snapshot(conn, account_id, now=current)
        except Exception:  # noqa: BLE001 - 快照写入失败不应让建档回滚/失败
            logger.exception(
                "account.snapshot_failed",
                extra={"event": "account_snapshot_failed", "account_id": account_id},
            )
        return HandlerResult(
            items_count=1 + len(works),
            adapter=adapter_name,
            http_status=200,
            request_info={"account_sync": {"sec_uid": sec_uid, "works": len(works)}},
        )
    except PermanentJobError:
        raise
    except Exception as exc:  # noqa: BLE001 - 需要记录建档失败原因后再交给 Worker 处理
        info = failure_info_from_exception(exc)
        terminal = (not info.retryable) or job.attempts >= job.max_attempts
        build_status = "failed" if terminal else "pending"
        try:
            conn.execute(
                "UPDATE accounts SET build_status = %s, build_error = %s WHERE id = %s",
                (build_status, info.error[:2000], account_id),
            )
        except Exception:  # noqa: BLE001
            logger.exception("account.build_status_update_failed", extra={"event": "account_build_update_failed", "account_id": account_id})
        logger.warning(
            "account.sync_failed",
            extra={
                "event": "account_sync_failed",
                "account_id": account_id,
                "build_status": build_status,
                "attempts": job.attempts,
                "error": info.error[:200],
            },
        )
        raise
