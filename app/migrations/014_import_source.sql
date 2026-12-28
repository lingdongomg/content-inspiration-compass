-- 014_import_source.sql
-- T1-F5 手动与 CSV/Excel 导入通道：accounts / comments 增加 source 标记（collector | manual | import）
-- works 已有 source 列（001_baseline：collector / manual / plugin / import）。
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'collector'
    CHECK (source IN ('collector', 'manual', 'import'));
ALTER TABLE comments ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'collector'
    CHECK (source IN ('collector', 'manual', 'import'));
