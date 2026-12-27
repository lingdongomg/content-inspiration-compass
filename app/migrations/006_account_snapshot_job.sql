-- 006_account_snapshot_job.sql
-- T2-F5 粉丝快照：collection_jobs 允许新的任务类型 account_snapshot（每日快照任务，target_type='account'）。
-- account_snapshots 表在 001_baseline.sql 已存在（PK (account_id, stat_date)，天然支持每日一行幂等 upsert）。
ALTER TABLE collection_jobs DROP CONSTRAINT IF EXISTS collection_jobs_job_type_check;
ALTER TABLE collection_jobs
    ADD CONSTRAINT collection_jobs_job_type_check
    CHECK (job_type IN (
        'account_sync', 'work_discover', 'work_detail', 'work_snapshot',
        'comment_sync', 'hot_snapshot', 'my_account_sync', 'group_recompute',
        'account_snapshot'
    ));
