-- 015_topic_my_works.sql
-- T7-F5 已发布关联自有作品：选题卡可关联一条或多条 my_works（topics.my_work_id 保留为主关联）
CREATE TABLE IF NOT EXISTS topic_my_works (
    topic_id   uuid NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    my_work_id uuid NOT NULL REFERENCES my_works(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (topic_id, my_work_id)
);
CREATE INDEX IF NOT EXISTS idx_topic_my_works_my_work ON topic_my_works (my_work_id);
