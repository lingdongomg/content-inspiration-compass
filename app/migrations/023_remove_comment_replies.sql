-- 023_remove_comment_replies.sql
-- 产品决定下线二级回复采集（仅保留主评论）：清理回复补采任务类型、作品回复同步状态列与回复端点熔断配置，并清理历史遗留回复数据。
DELETE FROM collection_jobs WHERE job_type = 'comment_replies_sync';

ALTER TABLE collection_jobs DROP CONSTRAINT IF EXISTS collection_jobs_job_type_check;
ALTER TABLE collection_jobs ADD CONSTRAINT collection_jobs_job_type_check CHECK (job_type = ANY (ARRAY[
    'account_sync'::text, 'account_resolve'::text, 'work_discover'::text, 'work_detail'::text,
    'work_snapshot'::text, 'comment_sync'::text, 'comment_cluster'::text, 'hot_snapshot'::text,
    'my_account_sync'::text, 'group_recompute'::text, 'account_snapshot'::text, 'work_metrics'::text,
    'metrics_recompute'::text, 'hot_backfill'::text, 'hot_words_compute'::text, 'work_transcript'::text,
    'work_analysis'::text, 'weekly_report'::text, 'my_review_scan'::text
]));

ALTER TABLE works
    DROP COLUMN IF EXISTS comment_replies_gap,
    DROP COLUMN IF EXISTS comment_replies_sync_status,
    DROP COLUMN IF EXISTS comment_replies_sync_error,
    DROP COLUMN IF EXISTS comment_replies_synced_at;

DELETE FROM comments WHERE parent_id IS NOT NULL;
DELETE FROM app_settings WHERE key = 'comment.replies_backoff_until';
