-- 020_review_slots.sql
-- P1-F7 T+3/T+7 自动复盘占位与回写，并新增 my_review_scan 任务类型
CREATE TABLE IF NOT EXISTS my_work_review_slots (
    id                    bigserial PRIMARY KEY,
    my_work_id            uuid NOT NULL REFERENCES my_works(id) ON DELETE CASCADE,
    stage                 text NOT NULL CHECK (stage IN ('3d', '7d')),
    due_at                timestamptz NOT NULL,
    status                text NOT NULL DEFAULT 'pending'
                          CHECK (status IN ('pending', 'due', 'filled', 'missed')),
    snapshot_id           bigint REFERENCES my_work_snapshots(id) ON DELETE SET NULL,
    engagement            bigint,
    baseline_median       numeric(14, 2),
    baseline_sample_size  integer,
    ratio                 numeric(8, 3),
    verdict               text CHECK (verdict IS NULL OR verdict IN ('above', 'on_track', 'below', 'unknown')),
    filled_at             timestamptz,
    filled_source         text,
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    UNIQUE (my_work_id, stage)
);
CREATE INDEX IF NOT EXISTS idx_review_slots_work ON my_work_review_slots (my_work_id);
CREATE INDEX IF NOT EXISTS idx_review_slots_status_due ON my_work_review_slots (status, due_at);
DROP TRIGGER IF EXISTS trg_review_slots_updated_at ON my_work_review_slots;
CREATE TRIGGER trg_review_slots_updated_at BEFORE UPDATE ON my_work_review_slots
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

ALTER TABLE collection_jobs DROP CONSTRAINT IF EXISTS collection_jobs_job_type_check;
ALTER TABLE collection_jobs
    ADD CONSTRAINT collection_jobs_job_type_check
    CHECK (job_type IN (
        'account_sync', 'work_discover', 'work_detail', 'work_snapshot',
        'comment_sync', 'comment_cluster', 'hot_snapshot', 'my_account_sync', 'group_recompute',
        'account_snapshot', 'work_metrics', 'metrics_recompute', 'hot_backfill',
        'hot_words_compute', 'work_transcript', 'work_analysis', 'weekly_report', 'my_review_scan'
    ));