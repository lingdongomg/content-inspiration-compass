-- 017_plugin_ingest.sql
-- P1-F2 浏览器插件一键入库：灵感卡保留页面上下文（page_type/title/author/stats/extension_version 等）
ALTER TABLE inspirations ADD COLUMN IF NOT EXISTS plugin_meta jsonb;
CREATE INDEX IF NOT EXISTS idx_inspirations_plugin_dedupe
    ON inspirations (source_url, (plugin_meta->>'page_type'))
    WHERE source_type = 'manual' AND source_url IS NOT NULL;