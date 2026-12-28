"""热榜快照与看板服务（T4-F1）。

- 槽位约定：每 30 分钟一个批次槽位（UTC 整点 :00 / :30），一天共 48 个；`snapshot_at` 统一存槽位起点（UTC）。
- `run_hot_snapshot`：调用 `hot_board` 能力抓取当前热榜，按 `(platform, board_type, snapshot_at)` 先删后插写入
  `hot_items`（同一槽位重跑幂等、不残留过期名次）；`rank` 按返回顺序 1..N（上游 rank 可能为空/重复）。
- `run_hot_backfill`：按槽位清单找出缺失批次，为每个缺失槽位入队一条 `hot_snapshot`（payload 指定 `snapshot_at`，
  活跃去重）；受热榜接口只返回「当前」榜单的限制，补采数据是补采时刻的榜单，仅用于补齐缺口。
- `get_hot_board_overview` / `get_hot_board_items`：看板查询（日期/槽位/批次条目），缺采槽位明示。
"""

from __future__ import annotations

import json
import logging
from datetime import date as date_cls
from datetime import datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.collectors.errors import CollectorResponseError
from app.jobs import queue
from app.jobs.handlers import HandlerResult, PermanentJobError
from app.jobs.queue import JobRow, ensure_utc
from app.trends import keywords as keyword_service

logger = logging.getLogger("tracklens.trends")

SHANGHAI = ZoneInfo("Asia/Shanghai")
DEFAULT_BOARD_TYPE = "trending"
BOARD_LABELS: dict[str, str] = {"trending": "抖音热榜"}
HOT_SLOT_MINUTES = 30
SLOTS_PER_DAY = 24 * 60 // HOT_SLOT_MINUTES
DEFAULT_BACKFILL_LOOKBACK_HOURS = 24
MAX_BACKFILL_SLOTS_PER_RUN = 12


class HotBoardQueryError(ValueError):
    """看板查询参数非法。"""


def floor_slot(value: datetime) -> datetime:
    """把时间向下取整到 30 分钟槽位（UTC，:00 / :30）。"""
    current = ensure_utc(value)
    return current.replace(minute=(current.minute // HOT_SLOT_MINUTES) * HOT_SLOT_MINUTES, second=0, microsecond=0)


def shanghai_today(now: datetime | None = None) -> date_cls:
    return ensure_utc(now).astimezone(SHANGHAI).date()


def local_day_bounds(day: date_cls) -> tuple[datetime, datetime]:
    """Asia/Shanghai 自然日 → [start_utc, end_utc)。"""
    start_local = datetime.combine(day, time(0, 0), tzinfo=SHANGHAI)
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def slots_between(start_utc: datetime, end_utc: datetime) -> list[datetime]:
    """[start_utc, end_utc) 内所有 30 分钟槽位（升序）；start/end 应落在槽位边界上。"""
    start = ensure_utc(start_utc)
    end = ensure_utc(end_utc)
    slots: list[datetime] = []
    cursor = start
    while cursor < end:
        slots.append(cursor)
        cursor = cursor + timedelta(minutes=HOT_SLOT_MINUTES)
    return slots


def expected_day_slots(day: date_cls, *, now: datetime | None = None) -> list[datetime]:
    """某个本地日的「应采」槽位：历史日 = 48 个；今天 = 00:00 至当前槽位（含）；未来日 = 空。"""
    today = shanghai_today(now)
    if day > today:
        return []
    start_utc, end_utc = local_day_bounds(day)
    if day == today:
        current_slot = floor_slot(now or datetime.now(timezone.utc))
        end_utc = min(end_utc, current_slot + timedelta(minutes=HOT_SLOT_MINUTES))
    return slots_between(start_utc, end_utc)


def _payload_slot(payload: Any, now: datetime) -> datetime:
    """任务 payload 中的 snapshot_at（ISO）→ 槽位；缺省取执行时刻所在槽位。"""
    if isinstance(payload, dict):
        raw = payload.get("snapshot_at")
        if raw:
            try:
                parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            except ValueError:
                raise PermanentJobError(f"hot_snapshot job has invalid snapshot_at: {raw!r}") from None
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return floor_slot(parsed)
    return floor_slot(now)


def _adapter_for_hot_board() -> Any:
    from app.collectors import get_registry

    return get_registry().backend_for("hot_board")


def run_hot_snapshot(
    conn: Any,
    job: JobRow,
    *,
    adapter: Any | None = None,
    now: datetime | None = None,
) -> HandlerResult:
    """执行一条热榜快照任务：抓取当前榜单 → 同槽位先删后插写入 hot_items。"""
    current = ensure_utc(now)
    board_type = (job.target_id or "").strip()
    if not board_type or board_type == "*":
        raise PermanentJobError(f"hot_snapshot job has invalid target_id: {job.target_id!r}")
    snapshot_at = _payload_slot(job.payload, current)

    if adapter is None:
        adapter = _adapter_for_hot_board()
    board = adapter.fetch_hot_board()
    board_name = str(getattr(board, "board", "") or "")
    if board_name != board_type:
        raise PermanentJobError(f"hot board mismatch: expected {board_type!r}, got {board_name!r}")

    platform = str(getattr(board, "platform", None) or "douyin")
    # T4-F4：写入快照时按「订阅词优先、同类型最长优先」匹配标题，命中词落 matched_keyword（单值）
    matcher = keyword_service.load_matcher(conn)
    rows: list[tuple[Any, ...]] = []
    for item in list(board.items or []):
        word = str(getattr(item, "word", "") or "").strip()
        if not word:
            continue
        raw: dict[str, Any] = {}
        if getattr(item, "content_count", None) is not None:
            raw["content_count"] = item.content_count
        if getattr(item, "cover_url", None):
            raw["cover_url"] = item.cover_url
        rows.append(
            (
                platform,
                board_type,
                snapshot_at,
                len(rows) + 1,  # rank 按返回顺序编号（上游 rank 可能为 null / 重复）
                word,
                getattr(item, "hot_value", None),
                None,
                getattr(item, "web_url", None),
                matcher.match_text(word) if matcher else None,
                json.dumps(raw, ensure_ascii=False),
            )
        )
    if not rows:
        raise CollectorResponseError("hot board returned no items", retryable=True)
    matched_count = sum(1 for row in rows if row[8])

    with conn.transaction():
        deleted = conn.execute(
            "DELETE FROM hot_items WHERE platform = %s AND board_type = %s AND snapshot_at = %s",
            (platform, board_type, snapshot_at),
        ).rowcount
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO hot_items
                    (platform, board_type, snapshot_at, rank, title, heat, category, item_url, matched_keyword, raw)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                """,
                rows,
            )

    logger.info(
        "hot_snapshot.stored",
        extra={
            "event": "hot_snapshot_stored",
            "board_type": board_type,
            "snapshot_at": snapshot_at.isoformat(),
            "items": len(rows),
            "replaced": int(deleted or 0),
            "matched": matched_count,
        },
    )
    return HandlerResult(
        items_count=len(rows),
        adapter=getattr(adapter, "name", None),
        http_status=200,
        request_info={
            "hot_snapshot": {
                "board_type": board_type,
                "snapshot_at": snapshot_at.isoformat(),
                "items": len(rows),
                "replaced": int(deleted or 0),
                "matched": matched_count,
            }
        },
    )


def _backfill_expected_slots(conn: Any, *, board_type: str, payload: Any, now: datetime) -> tuple[list[datetime], date_cls | None]:
    """补采任务的应采槽位：payload.date 存在 → 该本地日（今天则截至当前槽位）；否则最近 24 小时（不含 24h 前那一刻）。"""
    day_raw = payload.get("date") if isinstance(payload, dict) else None
    if day_raw:
        try:
            day = date_cls.fromisoformat(str(day_raw))
        except ValueError:
            raise PermanentJobError(f"hot_backfill job has invalid date: {day_raw!r}") from None
        if day > shanghai_today(now):
            raise PermanentJobError(f"hot_backfill job date is in the future: {day.isoformat()}")
        return expected_day_slots(day, now=now), day
    current_slot = floor_slot(now)
    start = current_slot - timedelta(hours=DEFAULT_BACKFILL_LOOKBACK_HOURS) + timedelta(minutes=HOT_SLOT_MINUTES)
    return slots_between(start, current_slot + timedelta(minutes=HOT_SLOT_MINUTES)), None


def run_hot_backfill(
    conn: Any,
    job: JobRow,
    *,
    now: datetime | None = None,
    max_slots: int = MAX_BACKFILL_SLOTS_PER_RUN,
) -> HandlerResult:
    """补采任务：找出缺失槽位并按活跃去重为每个槽位入队 hot_snapshot（单次最多 max_slots 个）。"""
    current = ensure_utc(now)
    payload = job.payload if isinstance(job.payload, dict) else {}
    board_type = str(payload.get("board_type") or DEFAULT_BOARD_TYPE).strip() or DEFAULT_BOARD_TYPE
    expected, day = _backfill_expected_slots(conn, board_type=board_type, payload=payload, now=current)
    if not expected:
        return HandlerResult(items_count=0, request_info={"hot_backfill": {"board_type": board_type, "enqueued": 0, "missing_total": 0}})

    rows = conn.execute(
        """
        SELECT DISTINCT snapshot_at FROM hot_items
        WHERE platform = 'douyin' AND board_type = %s AND snapshot_at >= %s AND snapshot_at < %s
        """,
        (board_type, expected[0], expected[-1] + timedelta(minutes=HOT_SLOT_MINUTES)),
    ).fetchall()
    filled = {floor_slot(row[0]) for row in rows}
    missing = [slot for slot in expected if slot not in filled]
    # 最近的缺口优先补
    candidates = list(reversed(missing))[: max(0, int(max_slots))]
    enqueued: list[str] = []
    for slot in candidates:
        job_id = queue.enqueue(
            conn,
            job_type=queue.JOB_HOT_SNAPSHOT,
            target_type="hot_board",
            target_id=board_type,
            dedupe_key=f"hot_snapshot:{board_type}:{slot.isoformat()}",
            priority=queue.JOB_PRIORITIES[queue.JOB_HOT_SNAPSHOT],
            payload={"snapshot_at": slot.isoformat()},
            now=current,
        )
        if job_id:
            enqueued.append(job_id)

    info = {
        "board_type": board_type,
        "date": day.isoformat() if day else None,
        "window_start": expected[0].isoformat(),
        "window_end": expected[-1].isoformat(),
        "expected": len(expected),
        "filled": len(expected) - len(missing),
        "missing_total": len(missing),
        "enqueued": len(enqueued),
    }
    logger.info("hot_backfill.done", extra={"event": "hot_backfill_done", **info})
    return HandlerResult(items_count=len(enqueued), request_info={"hot_backfill": info})


# --------------------------------------------------------------------------- 看板查询

def _validate_board_type(raw: str | None) -> str:
    value = (raw or DEFAULT_BOARD_TYPE).strip()
    if not value or len(value) > 40 or not all(ch.isalnum() or ch == "_" for ch in value):
        raise HotBoardQueryError(f"不支持的榜单类型：{raw!r}")
    return value


def _parse_date(raw: str | None, *, today: date_cls) -> date_cls:
    if raw is None or not str(raw).strip():
        return today
    text = str(raw).strip()
    try:
        if len(text) != 10:
            raise ValueError
        parsed = date_cls.fromisoformat(text)
    except ValueError:
        raise HotBoardQueryError(f"date 不是合法日期（YYYY-MM-DD）：{raw!r}") from None
    if parsed > today:
        raise HotBoardQueryError("date 不能晚于今天")
    return parsed


def get_hot_board_overview(
    conn: Any,
    *,
    board_type: str | None = None,
    date: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """某榜单某本地日的槽位总览：48 个候选槽位（今天只到当前槽位）、已采/缺采、最近快照时间。"""
    current = ensure_utc(now)
    today = shanghai_today(current)
    resolved_board = _validate_board_type(board_type)
    day = _parse_date(date, today=today)
    expected = expected_day_slots(day, now=current)
    start_utc, end_utc = local_day_bounds(day)

    count_rows = conn.execute(
        """
        SELECT snapshot_at, count(*)::int,
               count(*) FILTER (WHERE matched_keyword IS NOT NULL)::int
        FROM hot_items
        WHERE platform = 'douyin' AND board_type = %s AND snapshot_at >= %s AND snapshot_at < %s
        GROUP BY snapshot_at
        """,
        (resolved_board, start_utc, end_utc),
    ).fetchall()
    counts = {floor_slot(row[0]): (int(row[1]), int(row[2])) for row in count_rows}
    slots = []
    for slot in expected:
        total_items, matched_items = counts.get(slot, (0, 0))
        slots.append(
            {
                "snapshot_at": slot.isoformat(),
                "filled": total_items > 0,
                "count": total_items,
                "matched": matched_items if total_items > 0 else 0,
            }
        )
    filled_count = sum(1 for slot in slots if slot["filled"])
    matched_count = sum(slot["matched"] for slot in slots)
    missing_slots = [slot["snapshot_at"] for slot in slots if not slot["filled"]]
    latest_row = conn.execute(
        "SELECT max(snapshot_at) FROM hot_items WHERE platform = 'douyin' AND board_type = %s",
        (resolved_board,),
    ).fetchone()
    known_boards = conn.execute(
        "SELECT DISTINCT board_type FROM hot_items WHERE platform = 'douyin' ORDER BY board_type"
    ).fetchall()
    board_types = list(dict.fromkeys([*BOARD_LABELS.keys(), *(row[0] for row in known_boards)]))
    latest_in_day = max((slot["snapshot_at"] for slot in slots if slot["filled"]), default=None)
    return {
        "board_type": resolved_board,
        "label": BOARD_LABELS.get(resolved_board, resolved_board),
        "date": day.isoformat(),
        "timezone": "Asia/Shanghai",
        "interval_minutes": HOT_SLOT_MINUTES,
        "expected_slots": len(expected),
        "filled_slots": filled_count,
        "matched_count": matched_count,
        "missing_slots": missing_slots,
        "latest_snapshot_at": ensure_utc(latest_row[0]).isoformat() if latest_row and latest_row[0] else None,
        "latest_in_day": latest_in_day,
        "slots": slots,
        "board_types": [{"value": value, "label": BOARD_LABELS.get(value, value)} for value in board_types],
    }


def parse_snapshot_at(raw: str | None) -> datetime:
    if raw is None or not str(raw).strip():
        raise HotBoardQueryError("snapshot_at 不能为空")
    try:
        parsed = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except ValueError:
        raise HotBoardQueryError(f"snapshot_at 不是合法的 ISO 时间：{raw!r}") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return floor_slot(parsed)


def get_hot_board_items(
    conn: Any,
    *,
    board_type: str | None = None,
    snapshot_at: str | datetime,
    platform: str = "douyin",
) -> dict[str, Any] | None:
    """某个批次的条目（按 rank 升序）；该批次不存在返回 None。"""
    resolved_board = _validate_board_type(board_type)
    slot = snapshot_at if isinstance(snapshot_at, datetime) else parse_snapshot_at(snapshot_at)
    slot = floor_slot(slot)
    rows = conn.execute(
        """
        SELECT id, rank, title, heat, category, item_url, matched_keyword, raw
        FROM hot_items
        WHERE platform = %s AND board_type = %s AND snapshot_at = %s
        ORDER BY rank ASC, id ASC
        """,
        (platform, resolved_board, slot),
    ).fetchall()
    if not rows:
        return None
    items = [
        {
            "id": int(row[0]),
            "rank": int(row[1]),
            "title": row[2],
            "heat": row[3],
            "category": row[4],
            "item_url": row[5],
            "matched_keyword": row[6],
            "content_count": (row[7] or {}).get("content_count") if isinstance(row[7], dict) else None,
            "cover_url": (row[7] or {}).get("cover_url") if isinstance(row[7], dict) else None,
        }
        for row in rows
    ]
    return {
        "board_type": resolved_board,
        "snapshot_at": slot.isoformat(),
        "total": len(items),
        "items": items,
    }


__all__ = [
    "DEFAULT_BOARD_TYPE",
    "HOT_SLOT_MINUTES",
    "SLOTS_PER_DAY",
    "HotBoardQueryError",
    "floor_slot",
    "shanghai_today",
    "local_day_bounds",
    "slots_between",
    "expected_day_slots",
    "run_hot_snapshot",
    "run_hot_backfill",
    "get_hot_board_overview",
    "get_hot_board_items",
    "parse_snapshot_at",
]
