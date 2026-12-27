"""账号添加与自动建档服务（T2-F1）。

- add_account：解析输入（主页链接 / 分享口令 / sec_uid）→ 幂等创建待建档账号并入队 account_sync；
- rebuild_account：重置建档状态并重新入队；
- get_account_detail：账号摘要 + 最近作品（≤10 条）；
- run_account_sync：account_sync 任务处理器核心逻辑（拉取资料 + 最近作品并落库）。
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from app.accounts.parsing import AccountInputError, ParsedAccountRef, parse_account_input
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
    "TrackNotFoundError",
    "ParsedAccountRef",
    "add_account",
    "rebuild_account",
    "get_account_detail",
    "run_account_sync",
]


class AccountNotFoundError(LookupError):
    pass


class AccountDroppedError(ValueError):
    pass


class TrackNotFoundError(ValueError):
    pass


def _account_from_row(row: tuple[Any, ...]) -> dict[str, Any]:
    return dict(zip(_ACCOUNT_KEYS, row))


def _get_account(conn: Any, account_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {_ACCOUNT_COLUMNS} FROM accounts WHERE id = %s",
        (account_id,),
    ).fetchone()
    return _account_from_row(row) if row else None


def _resolve_sec_uid(
    conn: Any,
    parsed: ParsedAccountRef,
    raw_input: str,
    *,
    adapter: Any | None,
) -> str:
    if parsed.sec_uid:
        return parsed.sec_uid
    if adapter is None:
        from app.collectors import CAP_PROFILE, get_registry

        adapter = get_registry().backend_for(CAP_PROFILE)
    resolver = getattr(adapter, "resolve_account_sec_uid", None)
    if not callable(resolver):
        raise AccountInputError("当前采集器不支持自动解析链接，请粘贴抖音主页链接（含 /user/）或 sec_uid")
    resolved = resolver(parsed.raw_url or raw_input)
    if not resolved or not isinstance(resolved, str) or len(resolved) < 24 or not resolved.startswith("MS4wLjABAAAA"):
        raise AccountInputError(
            "无法从该链接解析出抖音账号：请打开链接后粘贴最终的主页链接（含 /user/）或 sec_uid"
        )
    return resolved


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
    if role not in ROLE_ALLOWED:
        raise ValueError(f"invalid role: {role!r} (allowed: {', '.join(ROLE_ALLOWED)})")
    note_text = note.strip()[:500] if isinstance(note, str) and note.strip() else None

    parsed = parse_account_input(raw_input)
    sec_uid = _resolve_sec_uid(conn, parsed, raw_input, adapter=adapter)

    if track_id is not None:
        exists = conn.execute("SELECT 1 FROM tracks WHERE id = %s", (track_id,)).fetchone()
        if exists is None:
            raise TrackNotFoundError(f"track not found: {track_id}")

    with conn.transaction():
        existing = conn.execute(
            f"SELECT {_ACCOUNT_COLUMNS} FROM accounts WHERE platform = 'douyin' AND platform_uid = %s FOR UPDATE",
            (sec_uid,),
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
            VALUES ('douyin', %s, %s, 'active', 'pending', %s, %s)
            RETURNING id::text
            """,
            (sec_uid, role, note_text, track_id),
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
    if role == "dropped":
        raise PermanentJobError(f"account is dropped: {account_id}")
    if status == "login_required":
        raise PermanentJobError(f"account requires login: {account_id}")

    if adapter is None:
        from app.collectors import CAP_PROFILE, get_registry

        adapter = get_registry().backend_for(CAP_PROFILE)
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
