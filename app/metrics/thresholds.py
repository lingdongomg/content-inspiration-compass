"""指标与账号分层阈值唯一来源（PRD §6 / design.md D4 / T2-F3 / T3-F2）。

所有与指标口径相关的阈值、窗口与「作品是否已有指标」的 SQL 判据都集中在这里：
- `app/works/metrics.py`：E / IR / BI / 起飞指数 / 爆款与低粉爆款判定；
- `app/accounts/pool.py`、`app/tags/service.py`、`app/groups/service.py`、`app/accounts/profile_card.py`：
  近 30 天爆款率、量级、更新频率等账号级派生指标。

统一约定（T3-F2 起）：
- `works.viral_index IS NOT NULL` 表示该作品已完成指标计算（样本不足时也为空 → 视为「未计算」而非「0 分」）；
- `works.is_viral` 是「爆款」的唯一判据（由指标引擎按 `viral_index >= viral_threshold` 写入）；
- 账号近 30 天爆款率 = 爆款数 / 已计算指标的作品数，样本 < 5 时不出值。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from app.config import Settings

# --------------------------------------------------------------------------- 互动与爆款指数（T3-F2）
IR_FOLLOWER_FLOOR = 1000            # IR 分母下限：max(粉丝数, 1000)
POOL_WINDOW_DAYS = 90               # 同赛道池时间窗：近 90 天
MIN_POOL_SAMPLE = 30                # 百分位最小样本数（池内作品数）
VIRAL_THRESHOLD = 90.0              # BI ≥ 90 → is_viral
LOW_FAN_VIRAL_THRESHOLD = 95.0      # 低粉爆款：粉丝 < 5w 且 BI ≥ 95
LOW_FAN_FOLLOWERS = 50_000
RISING_THRESHOLD = 95.0             # 起飞指数 ≥ 95 → is_rising
RISING_WINDOW_HOURS = 24            # 近 24 小时点赞增量
METRIC_VERSION = 1                  # 口径版本；公式变更时升版本并全量重算

# --------------------------------------------------------------------------- 自建榜（T4-F2）
RISING_BOARD_WINDOW_HOURS = 48        # 起飞榜：近 48 小时内（按 publish_time）
HIGH_INTERACTION_MIN_FOLLOWERS = 1000 # 高互动榜：过滤 0–1k 极小账号噪声（IR 分母下限 1000 会放大其排名）
HIGH_INTERACTION_MIN_ENGAGEMENT = 1000  # 高互动榜：最小互动量 E
HIGH_INTERACTION_MIN_DIGG = 100       # 高互动榜：最小点赞数
TOP_COMMENT_MIN_DIGG = 50             # 神评榜：评论最低点赞数
TOP_COMMENT_WORK_DIGG_RATIO = 0.05    # 神评榜：评论点赞 ≥ 作品点赞 × 5%（与 PRD 神评率口径一致）

# --------------------------------------------------------------------------- 账号近 30 天爆款率（T2-F3/F4/F5/F6）
BURST_WINDOW_DAYS = 30
BURST_MIN_SAMPLE = 5
BURST_HIGH_RATE = 0.30
BURST_MID_RATE = 0.10

# --------------------------------------------------------------------------- 量级与更新频率（T2-F3）
SIZE_DAILY_FOLLOWERS = 1_000_000
SIZE_MID_FOLLOWERS = 100_000
SIZE_GROWTH_FOLLOWERS = 10_000
FREQ_DAILY_MIN = 6.0
FREQ_THREE_MIN = 3.0
FREQ_ONE_MIN = 1.0
WEEKLY_FACTOR = 7.0 / 30.0

# --------------------------------------------------------------------------- SQL 判据（仅用于拼接静态常量，不接受外部输入）
WORK_METRICS_COMPUTED_SQL = "viral_index IS NOT NULL"
WORK_VIRAL_SQL = "is_viral"


@dataclass(frozen=True)
class MetricThresholds:
    """一次指标计算使用的阈值快照（默认取自环境配置，可显式覆盖用于测试）。"""

    metric_version: int = METRIC_VERSION
    pool_window_days: int = POOL_WINDOW_DAYS
    min_pool_sample: int = MIN_POOL_SAMPLE
    viral_threshold: float = VIRAL_THRESHOLD
    low_fan_viral_threshold: float = LOW_FAN_VIRAL_THRESHOLD
    low_fan_followers: int = LOW_FAN_FOLLOWERS
    rising_threshold: float = RISING_THRESHOLD
    rising_window_hours: int = RISING_WINDOW_HOURS
    ir_follower_floor: int = IR_FOLLOWER_FLOOR

    @classmethod
    def from_settings(cls, settings: "Settings | None" = None) -> "MetricThresholds":
        if settings is None:
            from app.config import get_settings

            settings = get_settings()
        return cls(
            metric_version=settings.metrics_version,
            pool_window_days=settings.metrics_pool_window_days,
            min_pool_sample=settings.metrics_min_pool_sample,
            viral_threshold=settings.metrics_viral_threshold,
            low_fan_viral_threshold=settings.metrics_low_fan_viral_threshold,
            low_fan_followers=settings.metrics_low_fan_followers,
            rising_threshold=settings.metrics_rising_threshold,
        )
