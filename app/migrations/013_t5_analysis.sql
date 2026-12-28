-- 013_t5_analysis.sql
-- T5 文案提取与爆款拆解 + LLM 预算记账：
-- 1) works：转写/拆解失败原因（transcript_error / analysis_error）；
-- 2) work_transcripts：media_fingerprint（缓存键 = work_id + 媒体指纹，媒体地址变化时重转）；
-- 3) work_analyses：ai_report_original（保留 AI 原文，便于人工修订后对照）；
-- 4) llm_usage：status/error/duration_ms（失败调用同样记账，预算与排障可追溯）；
-- 5) collection_jobs：新增 work_transcript / work_analysis 任务类型。
ALTER TABLE works ADD COLUMN IF NOT EXISTS transcript_error text;
ALTER TABLE works ADD COLUMN IF NOT EXISTS analysis_error text;

ALTER TABLE work_transcripts ADD COLUMN IF NOT EXISTS media_fingerprint text;

ALTER TABLE work_analyses ADD COLUMN IF NOT EXISTS ai_report_original jsonb;

ALTER TABLE llm_usage ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'ok';
ALTER TABLE llm_usage ADD COLUMN IF NOT EXISTS error text;
ALTER TABLE llm_usage ADD COLUMN IF NOT EXISTS duration_ms integer;
ALTER TABLE llm_usage DROP CONSTRAINT IF EXISTS llm_usage_status_check;
ALTER TABLE llm_usage ADD CONSTRAINT llm_usage_status_check CHECK (status IN ('ok', 'error'));
CREATE INDEX IF NOT EXISTS idx_llm_usage_date_purpose ON llm_usage (usage_date, purpose);

ALTER TABLE collection_jobs DROP CONSTRAINT IF EXISTS collection_jobs_job_type_check;
ALTER TABLE collection_jobs
    ADD CONSTRAINT collection_jobs_job_type_check
    CHECK (job_type IN (
        'account_sync', 'work_discover', 'work_detail', 'work_snapshot',
        'comment_sync', 'hot_snapshot', 'my_account_sync', 'group_recompute',
        'account_snapshot', 'work_metrics', 'metrics_recompute', 'hot_backfill',
        'hot_words_compute', 'work_transcript', 'work_analysis'
    ));
