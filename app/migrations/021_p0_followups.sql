-- 021_p0_followups.sql
-- P0 遗留项：P0-4 账号链接异步解析请求表 + 1.1.6 二级回复补采状态；并登记 account_resolve / comment_replies_sync 任务类型
CREATE TABLE IF NOT EXISTS account_resolve_requests (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    input           text NOT NULL,
    input_hash      text NOT NULL,
    platform        text NOT NULL DEFAULT 'douyin',
    role            text NOT NULL DEFAULT 'benchmark',
    note            text,
    track_id        uuid REFERENCES tracks(id) ON DELETE SET NULL,
    status          text NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'resolving', 'succeeded', 'failed')),
    sec_uid         text,
    account_id      uuid REFERENCES accounts(id) ON DELETE SET NULL,
    account_created boolean NOT NULL DEFAULT false,
    result_job_id   uuid,
    error_code      text,
    error_message   text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_account_resolve_active
    ON account_resolve_requests (input_hash) WHERE status IN ('pending', 'resolving');
CREATE INDEX IF NOT EXISTS idx_account_resolve_status ON account_resolve_requests (status, created_at DESC);
DROP TRIGGER IF EXISTS trg_account_resolve_requests_updated_at ON account_resolve_requests;
CREATE TRIGGER trg_account_resolve_requests_updated_at BEFORE UPDATE ON account_resolve_requests
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

ALTER TABLE works ADD COLUMN IF NOT EXISTS comment_replies_sync_status text NOT NULL DEFAULT 'none';
ALTER TABLE works ADD COLUMN IF NOT EXISTS comment_replies_sync_error text;
ALTER TABLE works ADD COLUMN IF NOT EXISTS comment_replies_synced_at timestamptz;
ALTER TABLE works DROP CONSTRAINT IF EXISTS works_comment_replies_sync_status_check;
ALTER TABLE works ADD CONSTRAINT works_comment_replies_sync_status_check
    CHECK (comment_replies_sync_status IN ('none', 'pending', 'running', 'done', 'failed'));

ALTER TABLE collection_jobs DROP CONSTRAINT IF EXISTS collection_jobs_job_type_check;
ALTER TABLE collection_jobs
    ADD CONSTRAINT collection_jobs_job_type_check
    CHECK (job_type IN (
        'account_sync', 'account_resolve', 'work_discover', 'work_detail', 'work_snapshot',
        'comment_sync', 'comment_replies_sync', 'comment_cluster', 'hot_snapshot', 'my_account_sync',
        'group_recompute', 'account_snapshot', 'work_metrics', 'metrics_recompute', 'hot_backfill',
        'hot_words_compute', 'work_transcript', 'work_analysis', 'weekly_report', 'my_review_scan'
    ));