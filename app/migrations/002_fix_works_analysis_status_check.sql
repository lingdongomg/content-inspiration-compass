-- 002_fix_works_analysis_status_check.sql
-- 修复 001_baseline 中 works.analysis_status 的 CHECK 约束遗漏默认值 'none' 的问题
-- （默认值为 'none'，但约束只允许 pending/running/done/failed，导致不显式指定该列时插入失败）。
-- 由 T1-F3 集成测试（插入 works）发现；约定：已应用的 001 不修改，以 002 追加修正。

ALTER TABLE works DROP CONSTRAINT IF EXISTS works_analysis_status_check;

ALTER TABLE works
    ADD CONSTRAINT works_analysis_status_check
    CHECK (analysis_status IN ('none', 'pending', 'running', 'done', 'failed'));
