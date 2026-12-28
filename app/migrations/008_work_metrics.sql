-- 008_work_metrics.sql
-- T3-F2 指标计算引擎：
-- 1) works 增加物化指标字段：engagement（互动量 E）、interaction_rate（互动率 IR）、
--    is_low_fan_viral（低粉爆款标记）、metrics_computed_at（最近一次指标计算时间）；
--    viral_index / rising_score / is_viral / is_rising / metric_version 已在 001 基线中存在；
-- 2) collection_jobs 允许新的任务类型 work_metrics（单作品重算，target_type='work'）
--    与 metrics_recompute（全量重算，target_type='all'）。
ALTER TABLE works ADD COLUMN IF NOT EXISTS engagement bigint;
ALTER TABLE works ADD COLUMN IF NOT EXISTS interaction_rate numeric(12, 4);
ALTER TABLE works ADD COLUMN IF NOT EXISTS is_low_fan_viral boolean NOT NULL DEFAULT false;
ALTER TABLE works ADD COLUMN IF NOT EXISTS metrics_computed_at timestamptz;

CREATE INDEX IF NOT EXISTS idx_works_low_fan_viral ON works (publish_time DESC) WHERE is_low_fan_viral;
CREATE INDEX IF NOT EXISTS idx_works_engagement ON works (engagement DESC NULLS LAST);
CREATE INDEX IF NOT EXISTS idx_works_rising_publish ON works (rising_score DESC NULLS LAST) WHERE publish_time IS NOT NULL;

ALTER TABLE collection_jobs DROP CONSTRAINT IF EXISTS collection_jobs_job_type_check;
ALTER TABLE collection_jobs
    ADD CONSTRAINT collection_jobs_job_type_check
    CHECK (job_type IN (
        'account_sync', 'work_discover', 'work_detail', 'work_snapshot',
        'comment_sync', 'hot_snapshot', 'my_account_sync', 'group_recompute',
        'account_snapshot', 'work_metrics', 'metrics_recompute'
    ));
