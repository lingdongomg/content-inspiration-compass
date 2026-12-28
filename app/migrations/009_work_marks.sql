-- 009_work_marks.sql
-- T3-F5 收藏、拆解标记与 T3-F3 列表排序索引：
-- 1) works.is_favorited：作品收藏标记（用户手动）；
-- 2) works.analysis_mark：拆解状态（none=未标记 / pending=待拆解 / done=已拆解 / referenced=已参考）；
-- 3) 为万级作品列表的常用排序补充索引。
ALTER TABLE works ADD COLUMN IF NOT EXISTS is_favorited boolean NOT NULL DEFAULT false;
ALTER TABLE works ADD COLUMN IF NOT EXISTS analysis_mark text NOT NULL DEFAULT 'none';

ALTER TABLE works DROP CONSTRAINT IF EXISTS works_analysis_mark_check;
ALTER TABLE works
    ADD CONSTRAINT works_analysis_mark_check
    CHECK (analysis_mark IN ('none', 'pending', 'done', 'referenced'));

CREATE INDEX IF NOT EXISTS idx_works_favorited ON works (id) WHERE is_favorited;
CREATE INDEX IF NOT EXISTS idx_works_digg ON works (digg DESC);
CREATE INDEX IF NOT EXISTS idx_works_first_seen ON works (first_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_works_publish_viral ON works (publish_time DESC, viral_index DESC NULLS LAST);
