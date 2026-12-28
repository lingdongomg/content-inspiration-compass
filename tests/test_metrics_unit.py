"""T3-F2 指标引擎单元测试：百分位、速度、阈值集中、任务优先级与 WorkStats 缺失语义。"""

from __future__ import annotations

import pytest

from app.collectors.models import WorkStats
from app.config import Settings
from app.jobs import queue
from app.metrics.thresholds import (
    BURST_MIN_SAMPLE,
    IR_FOLLOWER_FLOOR,
    LOW_FAN_FOLLOWERS,
    MIN_POOL_SAMPLE,
    VIRAL_THRESHOLD,
    MetricThresholds,
)
from app.works.metrics import _speed_of, percentile_rank
from app.works.repository import _stats_tuple


def test_percentile_rank_midrank_and_ties():
    # 30 个池样本：1..26 各一个，27 两个（并列），30 两个 → n=30
    pool = [float(v) for v in range(1, 27)] + [27.0, 27.0, 30.0, 30.0]
    assert len(pool) == 30
    # E=27：less=26, equal=2 → (26+1)/30*100 = 90.0（爆款边界）
    assert percentile_rank(27.0, pool) == 90.0
    # E=26：less=25, equal=1 → 25.5/30*100 = 85.0
    assert percentile_rank(26.0, pool) == 85.0
    # E=30：less=28, equal=2 → 29/30*100 = 96.67
    assert percentile_rank(30.0, pool) == 96.67
    # 最小值：less=0, equal=1 → 0.5/30*100 = 1.67
    assert percentile_rank(1.0, pool) == 1.67
    # 全部并列：50.0（不会把并列值全部算成 100）
    assert percentile_rank(5.0, [5.0] * 30) == 50.0
    # 空池不输出
    assert percentile_rank(1.0, []) is None
    # 不修改传入序列
    unsorted = [3.0, 1.0, 2.0]
    assert percentile_rank(3.0, unsorted) == 83.33
    assert unsorted == [3.0, 1.0, 2.0]


def test_percentile_rank_boundary_8999_vs_9000():
    # BI=89.99 不爆款，BI=90.00 爆款（规格 Scenario：爆款指数边界判定）
    below = [0.0] * 8998 + [1.0, 1.0] + [2.0] * 1000
    assert percentile_rank(1.0, below) == 89.99
    assert percentile_rank(1.0, below) < VIRAL_THRESHOLD
    # n=10000, less=8999, equal=2 → 9000/10000 = 90.0
    at_boundary = [0.0] * 8999 + [1.0, 1.0] + [2.0] * 999
    assert len(at_boundary) == 10000
    assert percentile_rank(1.0, at_boundary) == 90.0
    assert percentile_rank(1.0, at_boundary) >= VIRAL_THRESHOLD


def test_thresholds_single_source_and_settings_override():
    settings = Settings(
        metrics_version=2,
        metrics_min_pool_sample=40,
        metrics_viral_threshold=85,
        metrics_low_fan_followers=10000,
    )
    thresholds = MetricThresholds.from_settings(settings)
    assert thresholds.metric_version == 2
    assert thresholds.min_pool_sample == 40
    assert thresholds.viral_threshold == 85
    assert thresholds.low_fan_followers == 10000
    # 未覆盖项保持集中定义的默认值
    assert thresholds.pool_window_days == 90
    assert thresholds.rising_threshold == 95.0
    assert thresholds.ir_follower_floor == IR_FOLLOWER_FLOOR == 1000
    assert thresholds.low_fan_viral_threshold == 95.0
    assert MIN_POOL_SAMPLE == 30 and LOW_FAN_FOLLOWERS == 50000 and BURST_MIN_SAMPLE == 5

    with pytest.raises(ValueError):
        Settings(metrics_min_pool_sample=1)
    with pytest.raises(ValueError):
        Settings(metrics_viral_threshold=101)


def test_speed_of_uses_24h_window_and_clamps_hours():
    from datetime import datetime, timedelta, timezone

    publish = datetime(2026, 12, 27, 0, 0, tzinfo=timezone.utc)
    last_at = publish + timedelta(hours=10)
    base_at = publish + timedelta(hours=5)

    def row(last_digg, base_digg, *, last=last_at, base=base_at, pub=publish):
        return (None, None, None, None, pub, 0, 0.0, last, last_digg, base, base_digg)

    # delta=100，已发布 10h → 10 likes/h
    assert _speed_of(row(150, 50)) == 10.0
    # 负增量按 0 处理
    assert _speed_of(row(50, 80)) == 0.0
    # 已发布不足 1 小时按 1 小时下限（不放大速度）
    short = publish + timedelta(minutes=20)
    assert _speed_of(row(30, 0, pub=publish, last=short, base=publish)) == 30.0
    # 缺少快照或 publish_time → 不可计算
    assert _speed_of(row(None, 10)) is None
    assert _speed_of(row(10, 10, base=last_at)) is None
    assert _speed_of(row(10, 1, pub=None)) is None


def test_work_stats_missing_values_stay_none_until_write_layer():
    stats = WorkStats(digg=10)
    assert stats.digg == 10
    assert stats.comment is None and stats.collect is None and stats.share is None and stats.play is None
    assert _stats_tuple(stats) == (10, None, None, None, None)
    assert _stats_tuple(WorkStats()) == (None, None, None, None, None)


def test_job_catalog_priority_single_source_and_new_metric_jobs():
    assert queue.JOB_TARGET_TYPES[queue.JOB_WORK_METRICS] == "work"
    assert queue.JOB_TARGET_TYPES[queue.JOB_METRICS_RECOMPUTE] == "all"
    assert set(queue.JOB_PRIORITIES) == set(queue.JOB_TARGET_TYPES)
    # 发现严格先于详情；详情不晚于快照/指标；指标单作品优先于全量重算
    assert queue.JOB_PRIORITIES[queue.JOB_WORK_DISCOVER] < queue.JOB_PRIORITIES[queue.JOB_WORK_DETAIL]
    assert queue.JOB_PRIORITIES[queue.JOB_WORK_DETAIL] <= queue.JOB_PRIORITIES[queue.JOB_WORK_SNAPSHOT]
    assert queue.JOB_PRIORITIES[queue.JOB_WORK_METRICS] < queue.JOB_PRIORITIES[queue.JOB_METRICS_RECOMPUTE]
    queue.validate_enqueue_args(
        job_type=queue.JOB_WORK_METRICS, target_type="work", target_id="w1", priority=7, max_attempts=3
    )
    queue.validate_enqueue_args(
        job_type=queue.JOB_METRICS_RECOMPUTE, target_type="all", target_id="*", priority=8, max_attempts=3
    )
    with pytest.raises(ValueError):
        queue.validate_enqueue_args(
            job_type=queue.JOB_WORK_METRICS, target_type="all", target_id="*", priority=7, max_attempts=3
        )
