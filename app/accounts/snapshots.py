"""账号每日快照与粉丝走势（T2-F5）。

- 业务日按 Asia/Shanghai 计算（stat_date），每个账号每个业务日仅一行（主键 account_id + stat_date）；
- 同一天多次抓取（如 02:05 / 14:05 账号同步 + 03:10 快照任务）幂等更新当天行，captured_at 取最后一次；
- delta_followers 相对「上一业务日快照」（stat_date < 当天最近一行）计算；无上一行或任一粉丝数缺失时为 NULL；
- 走势查询只返回窗口内真实存在的快照行，缺失日期不补造数据点；少于 2 个点提示「历史快照不足，持续采集后显示走势」。
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.accounts.service import AccountNotFoundError
from app.jobs.handlers import HandlerResult, PermanentJobError
from app.jobs.queue import JobRow, ensure_utc

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
TREND_DAYS = (7, 30, 90)
INSUFFICIENT_HISTORY_HINT = "历史快照不足，持续采集后显示走势"
_MIN_POINTS_FOR_TREND = 2


def business_date(now: datetime | None = None) -> date:
    """当前时刻对应的业务日（Asia/Shanghai）。"""
    current = ensure_utc(now) if now is not None else datetime.now(ZoneInfo("UTC"))
    return current.astimezone(SHANGHAI_TZ).date()


def capture_account_snapshot(
    conn: Any,
    account_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """把账号当前 followers/total_likes/works_count 写入当天快照（幂等 upsert）并计算 delta_followers。"""
    current = ensure_utc(now)
    stat_date = business_date(current)
    row = conn.execute(
        "SELECT followers, total_likes, works_count FROM accounts WHERE id = %s",
        (account_id,),
    ).fetchone()
    if row is None:
        raise AccountNotFoundError(account_id)
    followers, total_likes, works_count = row[0], row[1], row[2]

    with conn.transaction():
        previous = conn.execute(
            """
            SELECT followers FROM account_snapshots
            WHERE account_id = %s AND stat_date < %s
            ORDER BY stat_date DESC
            LIMIT 1
            """,
            (account_id, stat_date),
        ).fetchone()
        delta: int | None = None
        if previous is not None and previous[0] is not None and followers is not None:
            delta = int(followers) - int(previous[0])
        conn.execute(
            """
            INSERT INTO account_snapshots
                (account_id, stat_date, followers, total_likes, works_count, delta_followers, captured_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (account_id, stat_date) DO UPDATE SET
                followers = EXCLUDED.followers,
                total_likes = EXCLUDED.total_likes,
                works_count = EXCLUDED.works_count,
                delta_followers = EXCLUDED.delta_followers,
                captured_at = EXCLUDED.captured_at
            """,
            (account_id, stat_date, followers, total_likes, works_count, delta, current),
        )
    return {
        "account_id": account_id,
        "stat_date": stat_date,
        "followers": int(followers) if followers is not None else None,
        "total_likes": int(total_likes) if total_likes is not None else None,
        "works_count": int(works_count) if works_count is not None else None,
        "delta_followers": delta,
        "captured_at": current,
    }


def get_follower_trend(
    conn: Any,
    account_id: str,
    *,
    days: int = 30,
    now: datetime | None = None,
) -> dict[str, Any]:
    """返回近 N 个自然日（含当天业务日）的真实快照点；缺失日期不补造。"""
    if days not in TREND_DAYS:
        raise ValueError(f"days must be one of {TREND_DAYS}")
    current = ensure_utc(now)
    end_date = business_date(current)
    start_date = end_date - timedelta(days=days - 1)
    rows = conn.execute(
        """
        SELECT stat_date, followers, total_likes, works_count, delta_followers, captured_at
        FROM account_snapshots
        WHERE account_id = %s AND stat_date >= %s AND stat_date <= %s
        ORDER BY stat_date ASC
        """,
        (account_id, start_date, end_date),
    ).fetchall()
    points = [
        {
            "stat_date": row[0],
            "followers": int(row[1]) if row[1] is not None else None,
            "total_likes": int(row[2]) if row[2] is not None else None,
            "works_count": int(row[3]) if row[3] is not None else None,
            "delta_followers": int(row[4]) if row[4] is not None else None,
            "captured_at": row[5],
        }
        for row in rows
    ]
    insufficient = len(points) < _MIN_POINTS_FOR_TREND
    return {
        "days": days,
        "start_date": start_date,
        "end_date": end_date,
        "points": points,
        "point_count": len(points),
        "insufficient_history": insufficient,
        "hint": INSUFFICIENT_HISTORY_HINT if insufficient else None,
    }


def run_account_snapshot(
    conn: Any,
    job: JobRow,
    *,
    now: datetime | None = None,
) -> HandlerResult:
    """account_snapshot 任务：为 active 账号写入当天快照（本地数据库读取，不调用采集器）。"""
    current = ensure_utc(now)
    try:
        account_id = str(uuid.UUID(str(job.target_id)))
    except (ValueError, AttributeError, TypeError):
        raise PermanentJobError(f"account_snapshot job has invalid target_id: {job.target_id!r}") from None
    row = conn.execute(
        "SELECT role, status, build_status FROM accounts WHERE id = %s",
        (account_id,),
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
    snapshot = capture_account_snapshot(conn, account_id, now=current)
    return HandlerResult(
        items_count=1,
        http_status=None,
        request_info={
            "account_snapshot": {
                "stat_date": str(snapshot["stat_date"]),
                "followers": snapshot["followers"],
                "delta_followers": snapshot["delta_followers"],
            }
        },
    )
