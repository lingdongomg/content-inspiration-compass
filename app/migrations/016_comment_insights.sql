-- 016_comment_insights.sql
-- T6 评论区挖掘：采集/聚类状态、标注方式、神评标记、金句标记、需求清单表、comment_cluster 任务类型
ALTER TABLE works ADD COLUMN IF NOT EXISTS comment_sync_status text NOT NULL DEFAULT 'none'
    CHECK (comment_sync_status IN ('none', 'pending', 'running', 'done', 'failed'));
ALTER TABLE works ADD COLUMN IF NOT EXISTS comment_sync_error text;
ALTER TABLE works ADD COLUMN IF NOT EXISTS comments_collected_at timestamptz;
ALTER TABLE works ADD COLUMN IF NOT EXISTS comment_replies_gap boolean NOT NULL DEFAULT false;

ALTER TABLE works ADD COLUMN IF NOT EXISTS comment_cluster_status text NOT NULL DEFAULT 'none'
    CHECK (comment_cluster_status IN ('none', 'pending', 'running', 'done', 'failed'));
ALTER TABLE works ADD COLUMN IF NOT EXISTS comment_cluster_error text;
ALTER TABLE works ADD COLUMN IF NOT EXISTS comment_cluster_at timestamptz;

ALTER TABLE comments ADD COLUMN IF NOT EXISTS intent_label_method text NOT NULL DEFAULT 'rule'
    CHECK (intent_label_method IN ('rule', 'llm', 'manual'));
ALTER TABLE comments ADD COLUMN IF NOT EXISTS is_top_comment boolean NOT NULL DEFAULT false;
ALTER TABLE comments ADD COLUMN IF NOT EXISTS quote_mark text
    CHECK (quote_mark IS NULL OR quote_mark IN ('golden_line', 'hook'));

ALTER TABLE comment_clusters ADD COLUMN IF NOT EXISTS label_source text NOT NULL DEFAULT 'rule'
    CHECK (label_source IN ('rule', 'llm'));

CREATE TABLE IF NOT EXISTS comment_demands (
    id                         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    work_id                    uuid NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    demand_text                text NOT NULL,
    demand_type                text NOT NULL DEFAULT 'other'
                               CHECK (demand_type IN ('tutorial', 'link', 'review', 'same_style', 'reason', 'other')),
    mention_count              integer NOT NULL DEFAULT 1,
    representative_comment_id  uuid REFERENCES comments(id) ON DELETE SET NULL,
    comment_ids                uuid[] NOT NULL DEFAULT '{}',
    generation_method          text NOT NULL DEFAULT 'rule' CHECK (generation_method IN ('rule', 'llm')),
    created_at                 timestamptz NOT NULL DEFAULT now(),
    updated_at                 timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_comment_demands_work ON comment_demands (work_id, mention_count DESC, created_at ASC);
DROP TRIGGER IF EXISTS trg_comment_demands_updated_at ON comment_demands;
CREATE TRIGGER trg_comment_demands_updated_at BEFORE UPDATE ON comment_demands
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

ALTER TABLE collection_jobs DROP CONSTRAINT IF EXISTS collection_jobs_job_type_check;
ALTER TABLE collection_jobs
    ADD CONSTRAINT collection_jobs_job_type_check
    CHECK (job_type IN (
        'account_sync', 'work_discover', 'work_detail', 'work_snapshot',
        'comment_sync', 'comment_cluster', 'hot_snapshot', 'my_account_sync', 'group_recompute',
        'account_snapshot', 'work_metrics', 'metrics_recompute', 'hot_backfill',
        'hot_words_compute', 'work_transcript', 'work_analysis'
    ));
