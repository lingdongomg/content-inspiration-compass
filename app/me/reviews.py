"""P1-F7 T+3/T+7 自动复盘占位与回写。

- 占位：我的作品有 publish_time 时自动建 T+3（+72h）与 T+7（+168h）两个 slot（pending）；
- 扫描：pending →（due_at ≤ now）due →（due_at + 7 天 < now）missed；已 filled/missed 不被静默覆盖；
- 回填：录入 72h/7d 阶段快照（显式覆盖对应 slot）、manual/import 快照（回填最早未回填且已到期的 slot）、
  导入/新建/编辑作品时用当前互动量回填已到期（due）的 slot（source='current'）；
- 判定：相对个人基线（同账号近 20 条其他作品互动量中位数）ratio ≥1.5 above、<0.7 below、其余 on_track、样本不足 unknown。
"""

from __future__ import annotations

import statistics
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.me import service as me_service

SLOT_STAGES: tuple[str, ...] = ("3d", "7d")
SLOT_STAGE_LABELS: dict[str, str] = {"3d": "T+3 复盘", "7d": "T+7 复盘"}
SLOT_STAGE_DELTAS: dict[str, timedelta] = {"3d": timedelta(hours=72), "7d": timedelta(hours=168)}
SNAPSHOT_TO_SLOT: dict[str, str] = {"72h": "3d", "7d": "7d"}
SLOT_STATUSES: tuple[str, ...] = ("pending", "due", "filled", "missed")
SLOT_STATUS_LABELS: dict[str, str] = {"pending": "待到期", "due": "已到期", "filled": "已回填", "missed": "已错过"}
VERDICT_LABELS: dict[str, str] = {"above": "超预期", "on_track": "符合预期", "below": "低于预期", "unknown": "样本不足"}
MISS_AFTER = timedelta(days=7)
BASELINE_SAMPLE_SIZE = me_service.BASELINE_SAMPLE_SIZE


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_aware(value: datetime | None) -> datetime:
    if value is None:
        return _now()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_uuid(value: Any) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        return None


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _ensure_aware(value)
    try:
        text = str(value)
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return _ensure_aware(parsed)


def _fetch_work(conn: Any, my_work_id: Any) -> dict[str, Any] | None:
    normalized = _parse_uuid(my_work_id)
    if normalized is None:
        return None
    row = conn.execute(
        """
        SELECT id::text, account_id::text, title, publish_time,
               digg_count, comment_count, collect_count, share_count
        FROM my_works WHERE id = %s
        """,
        (normalized,),
    ).fetchone()
    if row is None:
        return None
    work = {
        "id": row[0],
        "account_id": row[1],
        "title": row[2],
        "publish_time": _ensure_aware(row[3]) if row[3] is not None else None,
        "digg_count": row[4],
        "comment_count": row[5],
        "collect_count": row[6],
        "share_count": row[7],
    }
    work["engagement"] = me_service._engagement_from_counts(work)
    return work


def _slot_row(row: tuple[Any, ...]) -> dict[str, Any]:
    keys = (
        "id", "my_work_id", "stage", "due_at", "status", "snapshot_id", "engagement",
        "baseline_median", "baseline_sample_size", "ratio", "verdict", "filled_at",
        "filled_source", "created_at", "updated_at",
    )
    return dict(zip(keys, row))


_SLOT_COLUMNS = (
    "id, my_work_id::text, stage, due_at, status, snapshot_id, engagement, baseline_median, "
    "baseline_sample_size, ratio, verdict, filled_at, filled_source, created_at, updated_at"
)


def ensure_slots_for_work(conn: Any, work: Any, *, now: datetime | None = None) -> int:
    """为指定我的作品幂等补齐 T+3 / T+7 占位；无 publish_time 不创建。返回新建的占位数。"""
    if not isinstance(work, dict):
        work = _fetch_work(conn, work)
    if work is None:
        return 0
    publish_time = work.get("publish_time")
    if isinstance(publish_time, str):
        publish_time = _parse_dt(publish_time)
    if publish_time is None:
        return 0
    current = _ensure_aware(now)
    created = 0
    for stage in SLOT_STAGES:
        due_at = publish_time + SLOT_STAGE_DELTAS[stage]
        before = conn.execute(
            "SELECT id, status, due_at FROM my_work_review_slots WHERE my_work_id = %s AND stage = %s",
            (work["id"], stage),
        ).fetchone()
        if before is None:
            conn.execute(
                """
                INSERT INTO my_work_review_slots (my_work_id, stage, due_at, status, created_at, updated_at)
                VALUES (%s, %s, %s, 'pending', %s, %s)
                ON CONFLICT (my_work_id, stage) DO NOTHING
                """,
                (work["id"], stage, due_at, current, current),
            )
            created += 1
        elif before[1] != "filled" and _ensure_aware(before[2]) != due_at:
            conn.execute(
                """
                UPDATE my_work_review_slots
                SET due_at = %s,
                    status = CASE WHEN status = 'missed' THEN 'pending' ELSE status END,
                    updated_at = %s
                WHERE id = %s
                """,
                (due_at, current, before[0]),
            )
    return created


def scan_review_slots(conn: Any, *, account_id: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    """补齐占位并把到期的 pending 标为 due、超期 7 天的 due 标为 missed（幂等）。"""
    current = _ensure_aware(now)
    normalized_account = _parse_uuid(account_id) if account_id else None
    if account_id and normalized_account is None:
        raise me_service.MeError("account_id 不是合法 UUID")

    conditions = ["publish_time IS NOT NULL"]
    params: list[Any] = []
    if normalized_account:
        conditions.append("account_id = %s")
        params.append(normalized_account)
    rows = conn.execute(
        f"SELECT id::text, account_id::text, title, publish_time, digg_count, comment_count, collect_count, share_count "
        f"FROM my_works WHERE {' AND '.join(conditions)}",
        params,
    ).fetchall()
    ensured = 0
    for row in rows:
        work = _fetch_work(conn, row[0])
        if work is not None:
            ensured += ensure_slots_for_work(conn, work, now=current)

    account_clause = ""
    account_params_due: list[Any] = []
    account_params_missed: list[Any] = []
    if normalized_account:
        account_clause = " AND EXISTS (SELECT 1 FROM my_works m WHERE m.id = s.my_work_id AND m.account_id = %s)"
        account_params_due.append(normalized_account)
        account_params_missed.append(normalized_account)

    marked_due = conn.execute(
        f"""
        UPDATE my_work_review_slots s SET status = 'due', updated_at = %s
        WHERE s.status = 'pending' AND s.due_at <= %s{account_clause}
        """,
        [current, current, *account_params_due],
    ).rowcount
    marked_missed = conn.execute(
        f"""
        UPDATE my_work_review_slots s SET status = 'missed', updated_at = %s
        WHERE s.status = 'due' AND s.due_at + interval '7 days' < %s{account_clause}
        """,
        [current, current, *account_params_missed],
    ).rowcount
    return {
        "ensured": ensured,
        "marked_due": int(marked_due or 0),
        "marked_missed": int(marked_missed or 0),
        "scanned_at": current.isoformat(),
    }


def _baseline_median(conn: Any, work: dict[str, Any]) -> tuple[float | None, int]:
    """个人基线：同账号其他作品近 20 条互动量中位数（不足 20 条返回 (None, 样本数)）。"""
    others = conn.execute(
        """
        SELECT id::text, digg_count, comment_count, collect_count, share_count
        FROM my_works WHERE account_id = %s AND id <> %s
        ORDER BY publish_time DESC NULLS LAST, created_at DESC, id DESC
        LIMIT %s
        """,
        (work["account_id"], work["id"], BASELINE_SAMPLE_SIZE),
    ).fetchall()
    sample: list[int] = []
    for other_id, digg, comment, collect, share in others:
        snap_engagement, _captured = me_service._latest_snapshot_engagement(conn, str(other_id))
        value = snap_engagement if snap_engagement is not None else me_service._engagement_from_counts(
            {"digg_count": digg, "comment_count": comment, "collect_count": collect, "share_count": share}
        )
        if value is not None:
            sample.append(int(value))
    if len(sample) < BASELINE_SAMPLE_SIZE:
        return None, len(sample)
    return float(statistics.median(sample)), len(sample)


def _verdict_for_ratio(ratio: float | None) -> str:
    if ratio is None:
        return "unknown"
    if ratio >= me_service.BASELINE_ABOVE:
        return "above"
    if ratio < me_service.BASELINE_BELOW:
        return "below"
    return "on_track"


def _fill_slot(
    conn: Any,
    slot: dict[str, Any],
    engagement: int,
    *,
    snapshot_id: int | None,
    source: str,
    work: dict[str, Any],
    now: datetime,
    overwrite: bool = False,
) -> bool:
    status = slot["status"]
    if not overwrite and status not in ("pending", "due"):
        return False
    median, sample_size = _baseline_median(conn, work)
    ratio = round(float(engagement) / float(median), 3) if (median is not None and median > 0 and engagement is not None) else None
    verdict = _verdict_for_ratio(ratio)
    conn.execute(
        """
        UPDATE my_work_review_slots
        SET status = 'filled', engagement = %s, baseline_median = %s, baseline_sample_size = %s,
            ratio = %s, verdict = %s, snapshot_id = COALESCE(%s, snapshot_id),
            filled_at = %s, filled_source = %s, updated_at = %s
        WHERE id = %s
        """,
        (
            int(engagement), median, sample_size, ratio, verdict, snapshot_id,
            now, source, now, slot["id"],
        ),
    )
    return True


def _get_slot(conn: Any, my_work_id: str, stage: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {_SLOT_COLUMNS} FROM my_work_review_slots WHERE my_work_id = %s AND stage = %s",
        (my_work_id, stage),
    ).fetchone()
    return _slot_row(row) if row else None


def backfill_from_snapshot(
    conn: Any,
    work_id: Any,
    snapshot: dict[str, Any],
    *,
    work: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """按快照回填复盘占位；返回被回填的 slot（未触发返回 None）。

    - 72h → T+3，7d → T+7：显式阶段快照允许覆盖已有回填（手动重新录入）；
    - manual/import：captured_at ≥ due_at 时回填最早未回填（pending/due）的占位；
    - 其他阶段（2h/24h）：不回填。
    """
    current = _ensure_aware(now)
    if work is None:
        work = _fetch_work(conn, work_id)
    if work is None or work.get("publish_time") is None:
        return None
    normalized = work["id"]
    ensure_slots_for_work(conn, work, now=current)
    engagement = snapshot.get("engagement")
    if engagement is None:
        return None
    stage = str(snapshot.get("stage") or "")
    snapshot_id = snapshot.get("id")
    captured_at = _parse_dt(snapshot.get("captured_at")) or current

    if stage in SNAPSHOT_TO_SLOT:
        target_stage = SNAPSHOT_TO_SLOT[stage]
        slot = _get_slot(conn, normalized, target_stage)
        if slot is None:
            return None
        filled = _fill_slot(
            conn,
            slot,
            int(engagement),
            snapshot_id=int(snapshot_id) if snapshot_id is not None else None,
            source=f"snapshot:{stage}",
            work=work,
            now=current,
            overwrite=True,
        )
        return _get_slot(conn, normalized, target_stage) if filled else None

    if stage in ("manual", "import"):
        row = conn.execute(
            f"""
            SELECT {_SLOT_COLUMNS} FROM my_work_review_slots
            WHERE my_work_id = %s AND status IN ('pending', 'due')
            ORDER BY due_at ASC, id ASC
            """,
            (normalized,),
        ).fetchall()
        for raw in row:
            slot = _slot_row(raw)
            if captured_at < _ensure_aware(slot["due_at"]):
                continue
            filled = _fill_slot(
                conn,
                slot,
                int(engagement),
                snapshot_id=int(snapshot_id) if snapshot_id is not None else None,
                source=f"snapshot:{stage}",
                work=work,
                now=current,
                overwrite=False,
            )
            if filled:
                return _get_slot(conn, normalized, slot["stage"])
            break
    return None


def sync_work_slots(conn: Any, my_work_id: Any, *, now: datetime | None = None, source: str = "current") -> dict[str, Any]:
    """作品新建/编辑/导入后同步占位：补齐 → 扫描到期/错过 → 用当前互动量回填仍为 due 的占位。"""
    current = _ensure_aware(now)
    work = _fetch_work(conn, my_work_id)
    if work is None:
        return {"synced": False, "filled": []}
    if work.get("publish_time") is None:
        return {"synced": False, "filled": []}
    normalized = work["id"]
    ensure_slots_for_work(conn, work, now=current)
    conn.execute(
        "UPDATE my_work_review_slots SET status = 'due', updated_at = %s "
        "WHERE my_work_id = %s AND status = 'pending' AND due_at <= %s",
        (current, normalized, current),
    )
    conn.execute(
        "UPDATE my_work_review_slots SET status = 'missed', updated_at = %s "
        "WHERE my_work_id = %s AND status = 'due' AND due_at + interval '7 days' < %s",
        (current, normalized, current),
    )
    filled: list[dict[str, Any]] = []
    engagement = work.get("engagement")
    if engagement is not None:
        rows = conn.execute(
            f"SELECT {_SLOT_COLUMNS} FROM my_work_review_slots "
            "WHERE my_work_id = %s AND status = 'due' ORDER BY due_at ASC, id ASC",
            (normalized,),
        ).fetchall()
        for raw in rows:
            slot = _slot_row(raw)
            if _fill_slot(
                conn, slot, int(engagement), snapshot_id=None, source=source, work=work, now=current, overwrite=False
            ):
                filled.append(_get_slot(conn, normalized, slot["stage"]) or slot)
    return {
        "synced": True,
        "ensured": 2,
        "filled": [item["stage"] for item in filled],
        "filled_slots": filled,
    }


def get_summary(conn: Any, account_id: str | None) -> dict[str, int]:
    summary = {status: 0 for status in SLOT_STATUSES}
    if not account_id:
        return summary
    rows = conn.execute(
        """
        SELECT s.status, count(*)::int
        FROM my_work_review_slots s JOIN my_works m ON m.id = s.my_work_id
        WHERE m.account_id = %s
        GROUP BY s.status
        """,
        (account_id,),
    ).fetchall()
    for status, count in rows:
        if status in summary:
            summary[str(status)] = int(count)
    return summary


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return _ensure_aware(value).isoformat()
    return value


def list_reviews(
    conn: Any,
    *,
    account_id: str | None = None,
    status: str | None = None,
    stage: str | None = None,
    now: datetime | None = None,  # noqa: ARG001 - 预留时间参数
) -> dict[str, Any]:
    """按账号列出复盘占位与汇总计数，支持 status / stage 过滤。"""
    if status and status not in SLOT_STATUSES:
        raise me_service.MeError(f"不支持的 status：{status!r}（允许：{', '.join(SLOT_STATUSES)}）")
    if stage and stage not in SLOT_STAGES:
        raise me_service.MeError(f"不支持的 stage：{stage!r}（允许：{', '.join(SLOT_STAGES)}）")
    if account_id:
        account = None
        normalized_account = _parse_uuid(account_id)
        if normalized_account is not None:
            row = conn.execute(
                "SELECT id::text, platform, platform_uid, nickname, role FROM accounts WHERE id = %s",
                (normalized_account,),
            ).fetchone()
            if row is not None and row[4] == "me":
                account = {"id": row[0], "platform": row[1], "platform_uid": row[2], "nickname": row[3]}
        if account is None:
            raise me_service.NotFoundError(f"account not found: {account_id}")
    else:
        account = me_service._get_me_account(conn)
    if account is None:
        return {
            "account_id": None,
            "items": [],
            "summary": {status_key: 0 for status_key in SLOT_STATUSES},
            "generated_at": _ensure_aware(now).isoformat(),
        }
    conditions = ["m.account_id = %s"]
    params: list[Any] = [account["id"]]
    if status:
        conditions.append("s.status = %s")
        params.append(status)
    if stage:
        conditions.append("s.stage = %s")
        params.append(stage)
    rows = conn.execute(
        f"""
        SELECT s.id, s.my_work_id::text, m.title, m.publish_time, s.stage, s.due_at, s.status,
               s.engagement, s.baseline_median, s.baseline_sample_size, s.ratio, s.verdict,
               s.filled_at, s.filled_source, s.snapshot_id
        FROM my_work_review_slots s JOIN my_works m ON m.id = s.my_work_id
        WHERE {' AND '.join(conditions)}
        ORDER BY s.due_at ASC, s.stage ASC, s.id ASC
        """,
        params,
    ).fetchall()
    items: list[dict[str, Any]] = []
    for row in rows:
        item_stage = row[4]
        item_status = row[6]
        verdict = row[11]
        items.append(
            {
                "id": int(row[0]),
                "my_work_id": row[1],
                "my_work_title": row[2] or "未命名作品",
                "publish_time": _iso(row[3]),
                "stage": item_stage,
                "stage_label": SLOT_STAGE_LABELS.get(item_stage, item_stage),
                "due_at": _iso(row[5]),
                "status": item_status,
                "status_label": SLOT_STATUS_LABELS.get(item_status, item_status),
                "engagement": int(row[7]) if row[7] is not None else None,
                "baseline_median": float(row[8]) if row[8] is not None else None,
                "baseline_sample_size": int(row[9]) if row[9] is not None else None,
                "ratio": float(row[10]) if row[10] is not None else None,
                "verdict": verdict,
                "verdict_label": VERDICT_LABELS.get(verdict, verdict) if verdict else None,
                "filled_at": _iso(row[12]),
                "filled_source": row[13],
                "snapshot_id": int(row[14]) if row[14] is not None else None,
            }
        )
    return {
        "account_id": account["id"],
        "items": items,
        "summary": get_summary(conn, account["id"]),
        "generated_at": _ensure_aware(now).isoformat(),
    }


__all__ = [
    "SLOT_STAGES",
    "SLOT_STAGE_LABELS",
    "SLOT_STATUSES",
    "SLOT_STATUS_LABELS",
    "VERDICT_LABELS",
    "ensure_slots_for_work",
    "scan_review_slots",
    "backfill_from_snapshot",
    "sync_work_slots",
    "get_summary",
    "list_reviews",
]