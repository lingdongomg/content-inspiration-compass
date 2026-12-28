-- 019_topic_scripts.sql
-- P1-F5 AI 脚本大纲：每个选题 1:1 保存结构化脚本草稿与 AI 原始输出
CREATE TABLE IF NOT EXISTS topic_scripts (
    topic_id        uuid PRIMARY KEY REFERENCES topics(id) ON DELETE CASCADE,
    status          text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'edited', 'final')),
    draft           jsonb NOT NULL DEFAULT '{}'::jsonb,
    ai_original     jsonb,
    requirements    text,
    duration_sec    integer,
    model           text,
    prompt_version  text,
    edited_by_user  boolean NOT NULL DEFAULT false,
    generated_at    timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
DROP TRIGGER IF EXISTS trg_topic_scripts_updated_at ON topic_scripts;
CREATE TRIGGER trg_topic_scripts_updated_at BEFORE UPDATE ON topic_scripts
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();