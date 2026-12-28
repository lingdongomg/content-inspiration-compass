"""指标口径与全量重算路由（T3-F2）。"""

from __future__ import annotations

from fastapi import APIRouter, Request

from app import db
from app.jobs import scheduler
from app.metrics.thresholds import MetricThresholds

router = APIRouter(prefix="/api/metrics", tags=["metrics"])

_DEFINITIONS = (
    {
        "key": "engagement",
        "name": "互动量 E",
        "formula": "点赞 + 评论 + 收藏 + 分享（缺失字段按 0 计）",
    },
    {
        "key": "interaction_rate",
        "name": "互动率 IR",
        "formula": "E ÷ max(粉丝数, 1000)",
    },
    {
        "key": "viral_index",
        "name": "爆款指数 BI",
        "formula": "100 × (池内 E 严格小于当前值的作品数 + 0.5 × 池内 E 等于当前值的作品数) ÷ 池样本数；"
                   "同平台、近 90 天已采作品池，账号带赛道时取同赛道池；样本不足不出值",
    },
    {
        "key": "rising_score",
        "name": "起飞指数",
        "formula": "近 24 小时点赞增量 ÷ 已发布小时数，取同池速度百分位（midrank × 100）；样本不足不出值",
    },
    {
        "key": "is_viral",
        "name": "爆款",
        "formula": "BI ≥ 90",
    },
    {
        "key": "is_low_fan_viral",
        "name": "低粉爆款",
        "formula": "作者粉丝数 < 5w 且 BI ≥ 95",
    },
    {
        "key": "is_rising",
        "name": "起飞中",
        "formula": "起飞指数 ≥ 95",
    },
)


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


@router.get("/definitions")
def metric_definitions(request: Request) -> dict:
    """指标口径说明（公式、阈值、版本）；前端口径说明浮层与 T8 复盘复用。"""
    thresholds = MetricThresholds.from_settings(request.app.state.settings)
    return {
        "metric_version": thresholds.metric_version,
        "thresholds": {
            "pool_window_days": thresholds.pool_window_days,
            "min_pool_sample": thresholds.min_pool_sample,
            "viral_threshold": thresholds.viral_threshold,
            "low_fan_viral_threshold": thresholds.low_fan_viral_threshold,
            "low_fan_followers": thresholds.low_fan_followers,
            "rising_threshold": thresholds.rising_threshold,
            "rising_window_hours": thresholds.rising_window_hours,
            "ir_follower_floor": thresholds.ir_follower_floor,
        },
        "definitions": list(_DEFINITIONS),
        "benchmark_pool": {
            "name": "我的作品对标分位（T8）",
            "pool": "同平台（抖音）、近 90 天已采作品，排除 role=me 与 dropped 账号；我的账号关联赛道时仅取同赛道账号作品，否则全平台池",
            "metrics": ["engagement", "interaction_rate"],
            "percentile": "midrank 百分位：100 × (池内严格小于当前值的作品数 + 0.5 × 池内等于当前值的作品数) ÷ 池样本量",
            "min_sample": thresholds.min_pool_sample,
            "window_days": thresholds.pool_window_days,
            "ir_follower_floor": thresholds.ir_follower_floor,
            "note": "样本不足 30 条时不给分位与中位数结论，并标注「样本不足」",
        },
        "my_work_review": {
            "baseline": "个人近 20 条其他作品互动量（E）中位数；当前作品取最新 24h 快照互动量（无 24h 快照回退当前互动量）÷ 中位数",
            "thresholds": {"above": "≥ 1.5", "below": "< 0.7", "on_track": "0.7 ≤ ratio < 1.5", "unknown": "历史作品不足 20 条或中位数为 0"},
            "stages": ["2h", "24h", "72h", "7d"],
        },
    }


@router.post("/recompute", status_code=202)
def recompute_metrics(request: Request) -> dict:
    """入队一条全量指标重算任务（活跃期间同 dedupe_key 不重复入队）。"""
    with _connect(request) as conn:
        job_id = scheduler.enqueue_metrics_recompute_tick(conn)
    return {"job_id": job_id, "created": job_id is not None}
