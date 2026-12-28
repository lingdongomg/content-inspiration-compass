"""T4-F1 热榜槽位工具单元测试。"""

from __future__ import annotations

from datetime import date, datetime, timezone

from app.jobs import queue
from app.trends.service import (
    HOT_SLOT_MINUTES,
    SLOTS_PER_DAY,
    expected_day_slots,
    floor_slot,
    local_day_bounds,
    slots_between,
)


def test_floor_slot_and_day_bounds_in_shanghai():
    assert HOT_SLOT_MINUTES == 30 and SLOTS_PER_DAY == 48
    assert floor_slot(datetime(2026, 12, 27, 12, 7, 33, tzinfo=timezone.utc)) == datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    assert floor_slot(datetime(2026, 12, 27, 12, 59, 59, tzinfo=timezone.utc)) == datetime(2026, 12, 27, 12, 30, tzinfo=timezone.utc)
    # 带 +08:00 的本地时间换算为 UTC 槽位
    assert floor_slot(datetime.fromisoformat("2026-12-27T18:45:00+08:00")) == datetime(2026, 12, 27, 10, 30, tzinfo=timezone.utc)
    start, end = local_day_bounds(date(2026, 12, 27))
    assert start == datetime(2026, 12, 26, 16, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 27, 16, 0, tzinfo=timezone.utc)
    assert len(slots_between(start, end)) == 48
    assert slots_between(start, end)[0] == start and slots_between(start, end)[-1] == datetime(2026, 12, 27, 15, 30, tzinfo=timezone.utc)


def test_expected_day_slots_for_past_today_and_future():
    now = datetime(2026, 12, 27, 12, 7, 0, tzinfo=timezone.utc)  # 上海时间 20:07
    past = expected_day_slots(date(2026, 12, 26), now=now)
    assert len(past) == 48
    assert past[0] == datetime(2026, 12, 25, 16, 0, tzinfo=timezone.utc)
    assert past[-1] == datetime(2026, 12, 26, 15, 30, tzinfo=timezone.utc)

    today = expected_day_slots(date(2026, 12, 27), now=now)
    # 00:00（= 前一天 16:00Z）到当前槽位 12:00Z（含）：40 个间隔 + 1 = 41 个槽位
    assert len(today) == 41
    assert today[0] == datetime(2026, 12, 26, 16, 0, tzinfo=timezone.utc)
    assert today[-1] == datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)

    # 本地日与 UTC 日不同：UTC 仍是 12-26 16:30 时，上海已进入 12-27 00:30
    now2 = datetime(2026, 12, 26, 16, 35, tzinfo=timezone.utc)
    today2 = expected_day_slots(date(2026, 12, 27), now=now2)
    assert len(today2) == 2 and today2[-1] == datetime(2026, 12, 26, 16, 30, tzinfo=timezone.utc)

    assert expected_day_slots(date(2026, 12, 28), now=now) == []


def test_hot_backfill_job_catalog():
    assert queue.JOB_TARGET_TYPES[queue.JOB_HOT_BACKFILL] == "all"
    assert set(queue.JOB_PRIORITIES) == set(queue.JOB_TARGET_TYPES)
    assert queue.JOB_PRIORITIES[queue.JOB_HOT_SNAPSHOT] < queue.JOB_PRIORITIES[queue.JOB_HOT_BACKFILL]
    queue.validate_enqueue_args(
        job_type=queue.JOB_HOT_BACKFILL, target_type="all", target_id="*", priority=4, max_attempts=3
    )
