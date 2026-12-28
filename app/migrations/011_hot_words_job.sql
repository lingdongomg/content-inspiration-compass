-- 011_hot_words_job.sql
-- T4-F3 赛道热词周报：collection_jobs 允许新的任务类型 hot_words_compute
-- （target_type='all'，payload 指定 stat_week 周一日期与可选 track_id；每周一 01:30 为上一完整周入队）。
-- hot_words 表结构沿用 001 基线（唯一键 (track_id, word, stat_week) 与 idx_hot_words_track_week 已满足查询）。
ALTER TABLE collection_jobs DROP CONSTRAINT IF EXISTS collection_jobs_job_type_check;
ALTER TABLE collection_jobs
    ADD CONSTRAINT collection_jobs_job_type_check
    CHECK (job_type IN (
        'account_sync', 'work_discover', 'work_detail', 'work_snapshot',
        'comment_sync', 'hot_snapshot', 'my_account_sync', 'group_recompute',
        'account_snapshot', 'work_metrics', 'metrics_recompute', 'hot_backfill',
        'hot_words_compute'
    ));
