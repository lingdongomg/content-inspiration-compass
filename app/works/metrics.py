"""作品指标计算引擎（T3-F2）：E / IR / BI / 起飞指数 / 爆款与低粉爆款判定。

口径（详见 docs/research/T3-F2.md 与 docs/research/T3-F2.md 的边界样例）：

- 互动量 E = 点赞 + 评论 + 收藏 + 分享（各列缺失按 0 计，列本身为 NOT NULL DEFAULT 0）；
- 互动率 IR = E / max(作者粉丝数, 1000)，保留 4 位小数；
- 爆款指数 BI = 作品 E 在同平台、近 90 天已采作品池中的百分位 × 100（midrank 百分位）：
      BI = 100 × (#池内 E 严格小于当前值 + 0.5 × #池内 E 等于当前值) / 池样本数
  池样本数 < `min_pool_sample`（默认 30）时 BI 为 NULL（不输出误导性数值）；
  账号带 track_id 时池 = 同 track 的作品，否则为同平台全部作品（全赛道池）；
- 爆款：BI ≥ 90 → is_viral = true；
- 低粉爆款：作者粉丝数 < 5w 且 BI ≥ 95 → is_low_fan_viral = true；
- 起飞指数 rising_score = 近 24h 点赞增量 ÷ 截至最新快照的已发布小时数，再取同池速度的百分位：
  * 近 24h 点赞增量 = 最新快照 digg − 基准快照 digg；基准快照取「不晚于最新快照 − 24h 的最近一条」，
    若不存在（作品较新或快照跨度不足 24h）则退化为「最早一条早于最新快照的快照」；
  * 已发布小时数 = (最新快照时间 − publish_time) / 3600，下限 1 小时；
  * 速度池样本 < min_pool_sample、或缺少两条可比快照 / publish_time 时为 NULL；
- 所有派生数值写入 metric_version 与 metrics_computed_at；重算只覆盖近 90 天窗口内作品，
  窗口外历史作品保留原计算结果。
"""

from __future__ import annotations

import bisect
import logging
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Sequence

from app.jobs.queue import ensure_utc
from app.metrics.thresholds import MetricThresholds

logger = logging.getLogger("tracklens.metrics")

_ENGAGEMENT_SQL = (
    "(COALESCE(w.digg, 0)::float8 + COALESCE(w.comment_count, 0) + "
    "COALESCE(w.collect_count, 0) + COALESCE(w.share_count, 0))"
)

_POOL_ROWS_SQL = f"""
    SELECT w.id::text, w.platform, a.track_id::text, a.followers,
           w.publish_time, w.digg, {_ENGAGEMENT_SQL} AS engagement,
           s_last.captured_at, s_last.digg,
           COALESCE(s_base.captured_at, s_first.captured_at),
           COALESCE(s_base.digg, s_first.digg)
    FROM works w
    JOIN accounts a ON a.id = w.account_id
    LEFT JOIN LATERAL (
        SELECT captured_at, digg FROM work_snapshots
        WHERE work_id = w.id AND digg IS NOT NULL
        ORDER BY captured_at DESC
        LIMIT 1
    ) s_last ON TRUE
    LEFT JOIN LATERAL (
        SELECT captured_at, digg FROM work_snapshots
        WHERE work_id = w.id AND digg IS NOT NULL
          AND s_last.captured_at IS NOT NULL
          AND captured_at <= s_last.captured_at - make_interval(hours => %s)
        ORDER BY captured_at DESC
        LIMIT 1
    ) s_base ON TRUE
    LEFT JOIN LATERAL (
        SELECT captured_at, digg FROM work_snapshots
        WHERE work_id = w.id AND digg IS NOT NULL
          AND s_last.captured_at IS NOT NULL
          AND captured_at < s_last.captured_at
        ORDER BY captured_at ASC
        LIMIT 1
    ) s_first ON TRUE
    WHERE w.publish_time IS NOT NULL
      AND w.publish_time >= %s
      AND w.publish_time <= %s
"""

_UPDATE_METRICS_SQL = """
    UPDATE works SET
        engagement = %s,
        interaction_rate = %s,
        viral_index = %s,
        is_viral = %s,
        rising_score = %s,
        is_rising = %s,
        is_low_fan_viral = %s,
        metric_version = %s,
        metrics_computed_at = %s
    WHERE id = %s
"""

_UPDATE_BASIC_SQL = """
    UPDATE works SET
        engagement = %s,
        interaction_rate = %s,
        metric_version = %s,
        metrics_computed_at = %s
    WHERE id = %s
"""


def percentile_rank(value: float, pool: Sequence[float]) -> float | None:
    """midrank 百分位（0–100，保留 2 位小数）；pool 为空返回 None。

    并列值取相同分数（各占一半权重）：既不会把并列值全部推到 100，也保证单调不减。
    """
    n = len(pool)
    if n == 0:
        return None
    ordered = sorted(pool)
    less = bisect.bisect_left(ordered, value)
    equal = bisect.bisect_right(ordered, value) - less
    return round(100.0 * (less + 0.5 * equal) / n, 2)


def _pool_key(platform: str, track_id: str | None) -> tuple[str, str]:
    return (platform, track_id if track_id else "*")


def _speed_of(row: tuple[Any, ...]) -> float | None:
    """由池查询行计算点赞速度（likes/hour）；缺少可比快照返回 None。"""
    publish_time = row[4]
    last_at, last_digg, base_at, base_digg = row[7], row[8], row[9], row[10]
    if publish_time is None or last_at is None or base_at is None or last_digg is None or base_digg is None:
        return None
    if last_at <= base_at:
        return None
    hours = max((last_at - publish_time).total_seconds() / 3600.0, 1.0)
    delta = max(0, int(last_digg) - int(base_digg))
    return delta / hours


def _compute_metrics(
    conn: Any,
    *,
    now: datetime,
    thresholds: MetricThresholds,
    target_ids: set[str] | None,
) -> dict[str, dict[str, Any]]:
    since = now - timedelta(days=thresholds.pool_window_days)
    rows = conn.execute(
        _POOL_ROWS_SQL,
        (thresholds.rising_window_hours, since, now),
    ).fetchall()

    bi_pools: dict[tuple[str, str], list[float]] = defaultdict(list)
    speed_pools: dict[tuple[str, str], list[float]] = defaultdict(list)
    speeds: dict[str, float | None] = {}
    for row in rows:
        work_id, platform, track_id = str(row[0]), str(row[1]), row[2]
        # 全局池（无赛道账号使用）包含所有作品；赛道池只含同赛道账号作品
        keys = [(platform, "*")]
        if track_id:
            keys.append((platform, str(track_id)))
        speed = _speed_of(row)
        speeds[work_id] = speed
        for key in keys:
            bi_pools[key].append(float(row[6]))
            if speed is not None:
                speed_pools[key].append(speed)

    sorted_bi: dict[tuple[str, str], list[float]] = {k: sorted(v) for k, v in bi_pools.items()}
    sorted_speed: dict[tuple[str, str], list[float]] = {k: sorted(v) for k, v in speed_pools.items()}

    results: dict[str, dict[str, Any]] = {}
    updates: list[tuple[Any, ...]] = []
    computed_at = now
    version = thresholds.metric_version

    for row in rows:
        work_id, platform, track_id = str(row[0]), str(row[1]), row[2]
        if target_ids is not None and work_id not in target_ids:
            continue
        followers = row[3]
        engagement = float(row[6])
        key = _pool_key(platform, track_id)

        bi_pool = sorted_bi[key]
        if len(bi_pool) >= thresholds.min_pool_sample:
            bi = percentile_rank(engagement, bi_pool)
        else:
            bi = None
        is_viral = bool(bi is not None and bi >= thresholds.viral_threshold)
        low_fan = bool(
            followers is not None
            and int(followers) < thresholds.low_fan_followers
            and bi is not None
            and bi >= thresholds.low_fan_viral_threshold
        )

        speed = speeds.get(work_id)
        speed_pool = sorted_speed.get(key, [])
        if speed is not None and len(speed_pool) >= thresholds.min_pool_sample:
            rising = percentile_rank(speed, speed_pool)
        else:
            rising = None
        is_rising = bool(rising is not None and rising >= thresholds.rising_threshold)

        follower_floor = max(int(followers) if followers is not None else 0, thresholds.ir_follower_floor)
        ir = round(engagement / follower_floor, 4)

        result = {
            "work_id": work_id,
            "engagement": int(engagement),
            "interaction_rate": ir,
            "viral_index": bi,
            "is_viral": is_viral,
            "rising_score": rising,
            "is_rising": is_rising,
            "is_low_fan_viral": low_fan,
            "metric_version": version,
            "metrics_computed_at": computed_at,
            "pool_sample": len(bi_pool),
            "rising_pool_sample": len(speed_pool),
        }
        results[work_id] = result
        updates.append(
            (
                result["engagement"],
                ir,
                bi,
                is_viral,
                rising,
                is_rising,
                low_fan,
                version,
                computed_at,
                work_id,
            )
        )

    if updates:
        with conn.cursor() as cur:
            cur.executemany(_UPDATE_METRICS_SQL, updates)

    # 位于 90 天窗口之外（或 publish_time 为空）的目标作品：只更新 E/IR，保留历史 BI/rising 结果
    if target_ids is not None:
        pending = target_ids - set(results)
        if pending:
            basic_rows = conn.execute(
                f"""
                SELECT w.id::text, a.followers, {_ENGAGEMENT_SQL}
                FROM works w JOIN accounts a ON a.id = w.account_id
                WHERE w.id = ANY(%s::uuid[])
                """,
                (sorted(pending),),
            ).fetchall()
            basic_updates: list[tuple[Any, ...]] = []
            for work_id, followers, engagement in basic_rows:
                e = int(engagement or 0)
                follower_floor = max(int(followers) if followers is not None else 0, thresholds.ir_follower_floor)
                ir = round(e / follower_floor, 4)
                basic_updates.append((e, ir, version, computed_at, str(work_id)))
                results[str(work_id)] = {
                    "work_id": str(work_id),
                    "engagement": e,
                    "interaction_rate": ir,
                    "viral_index": None,
                    "is_viral": False,
                    "rising_score": None,
                    "is_rising": False,
                    "is_low_fan_viral": False,
                    "metric_version": version,
                    "metrics_computed_at": computed_at,
                    "pool_sample": 0,
                    "rising_pool_sample": 0,
                    "outside_pool_window": True,
                }
            if basic_updates:
                with conn.cursor() as cur:
                    cur.executemany(_UPDATE_BASIC_SQL, basic_updates)

    return results


def compute_work_metrics(
    conn: Any,
    work_id: str,
    *,
    now: datetime | None = None,
    thresholds: MetricThresholds | None = None,
) -> dict[str, Any] | None:
    """重算单个作品的指标（池统计仍覆盖全部窗口内作品）；作品不存在返回 None。"""
    try:
        normalized = str(uuid.UUID(str(work_id)))
    except (ValueError, TypeError, AttributeError):
        return None
    exists = conn.execute("SELECT 1 FROM works WHERE id = %s", (normalized,)).fetchone()
    if exists is None:
        return None
    current = ensure_utc(now)
    resolved = thresholds or MetricThresholds.from_settings()
    with conn.transaction():
        results = _compute_metrics(conn, now=current, thresholds=resolved, target_ids={normalized})
    return results.get(normalized)


def recompute_all_metrics(
    conn: Any,
    *,
    now: datetime | None = None,
    thresholds: MetricThresholds | None = None,
) -> dict[str, Any]:
    """全量重算近 90 天窗口内作品的指标；返回统计摘要。"""
    current = ensure_utc(now)
    resolved = thresholds or MetricThresholds.from_settings()
    with conn.transaction():
        results = _compute_metrics(conn, now=current, thresholds=resolved, target_ids=None)
    values = list(results.values())
    return {
        "total": len(values),
        "viral": sum(1 for item in values if item["is_viral"]),
        "rising": sum(1 for item in values if item["is_rising"]),
        "low_fan_viral": sum(1 for item in values if item["is_low_fan_viral"]),
        "rising_computed": sum(1 for item in values if item["rising_score"] is not None),
        "metric_version": resolved.metric_version,
        "computed_at": current,
        "items": values,
    }


def reset_stale_metrics(conn: Any, *, now: datetime | None = None, thresholds: MetricThresholds | None = None) -> int:
    """（可选维护）将仍带旧版 metric_version 的窗口内作品的 BI/rising 清空并重新计算由调用方负责。

    仅在口径升级时使用：先清空旧版本结果，避免新旧版本混在一个池中比较。返回清理行数。
    """
    current = ensure_utc(now)
    resolved = thresholds or MetricThresholds.from_settings()
    since = current - timedelta(days=resolved.pool_window_days)
    result = conn.execute(
        """
        UPDATE works SET viral_index = NULL, is_viral = false, rising_score = NULL,
                         is_rising = false, is_low_fan_viral = false
        WHERE publish_time IS NOT NULL AND publish_time >= %s AND publish_time <= %s
          AND metric_version <> %s
        """,
        (since, current, resolved.metric_version),
    )
    return int(result.rowcount or 0)


__all__ = [
    "percentile_rank",
    "compute_work_metrics",
    "recompute_all_metrics",
    "reset_stale_metrics",
]
