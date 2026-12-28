-- 018_weekly_reports.sql
-- P1-F4 周报：持久化周报 payload/summary/deliveries，并新增 weekly_report 任务类型
CREATE TABLE IF NOT EXISTS weekly_reports (
    id          bigserial PRIMARY KEY,
    week_start  date NOT NULL UNIQUE,
    week_end    date NOT NULL,
    status      text NOT NULL DEFAULT 'generated' CHECK (status IN ('generated', 'pushed')),
    payload     jsonb NOT NULL DEFAULT '{}'::jsonb,
    summary     text NOT NULL DEFAULT '',
    deliveries  jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_weekly_reports_week ON weekly_reports (week_start DESC);
DROP TRIGGER IF EXISTS trg_weekly_reports_updated_at ON weekly_reports;
CREATE TRIGGER trg_weekly_reports_updated_at BEFORE UPDATE ON weekly_reports
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

ALTER TABLE collection_jobs DROP CONSTRAINT IF EXISTS collection_jobs_job_type_check;
ALTER TABLE collection_jobs
    ADD CONSTRAINT collection_jobs_job_type_check
    CHECK (job_type IN (
        'account_sync', 'work_discover', 'work_detail', 'work_snapshot',
        'comment_sync', 'comment_cluster', 'hot_snapshot', 'my_account_sync', 'group_recompute',
        'account_snapshot', 'work_metrics', 'metrics_recompute', 'hot_backfill',
        'hot_words_compute', 'work_transcript', 'work_analysis', 'weekly_report'
    ));