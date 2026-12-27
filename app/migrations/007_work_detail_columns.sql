-- 007_work_detail_columns.sql
-- T3-F1 作品发现与详情补全：
-- 1) detail_synced_at：work_detail 任务成功补全作品详情的时间（NULL 表示尚未补全，用于发现任务幂等入队）；
-- 2) music_author：作品详情中的音乐作者（works 原表仅有 music_title）。
ALTER TABLE works ADD COLUMN IF NOT EXISTS detail_synced_at timestamptz;
ALTER TABLE works ADD COLUMN IF NOT EXISTS music_author text;
