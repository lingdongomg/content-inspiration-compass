-- 005_groups_recompute_job.sql
-- T2-F4 分组：
-- 1) groups 增加最近一次智能重算时间（用于展示刷新节拍与“结果是否最新”）；
-- 2) collection_jobs 允许新的任务类型 group_recompute（全局入队，target_type='all'）。
ALTER TABLE groups ADD COLUMN IF NOT EXISTS last_recomputed_at timestamptz;

ALTER TABLE collection_jobs DROP CONSTRAINT IF EXISTS collection_jobs_job_type_check;
ALTER TABLE collection_jobs
    ADD CONSTRAINT collection_jobs_job_type_check
    CHECK (job_type IN (
        'account_sync', 'work_discover', 'work_detail', 'work_snapshot',
        'comment_sync', 'hot_snapshot', 'my_account_sync', 'group_recompute'
    ));
