-- 010_hot_backfill_job.sql
-- T4-F1 热榜快照与补采：
-- 1) collection_jobs 允许新的任务类型 hot_backfill（target_type='all'，按槽位清单为缺失批次入队 hot_snapshot 任务）；
-- 2) hot_items 已有 UNIQUE (platform, board_type, snapshot_at, rank) 与 (board_type, snapshot_at DESC) 索引，
--    同一槽位重跑采用「事务内先删后插」，天然幂等且不残留过期名次。
ALTER TABLE collection_jobs DROP CONSTRAINT IF EXISTS collection_jobs_job_type_check;
ALTER TABLE collection_jobs
    ADD CONSTRAINT collection_jobs_job_type_check
    CHECK (job_type IN (
        'account_sync', 'work_discover', 'work_detail', 'work_snapshot',
        'comment_sync', 'hot_snapshot', 'my_account_sync', 'group_recompute',
        'account_snapshot', 'work_metrics', 'metrics_recompute', 'hot_backfill'
    ));
