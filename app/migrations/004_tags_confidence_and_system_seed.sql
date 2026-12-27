-- 004_tags_confidence_and_system_seed.sql
-- T2-F3 标签体系：
-- 1) account_tags 增加 confirmed（AI 初判待确认=false；人工/确定性标签=true）与 confidence（AI 置信度 0..1）；
-- 2) 种入系统标签：量级 / 更新频率 / 爆款率 / 内容形式（8 种）。
ALTER TABLE account_tags
    ADD COLUMN IF NOT EXISTS confirmed boolean NOT NULL DEFAULT true;

ALTER TABLE account_tags
    ADD COLUMN IF NOT EXISTS confidence numeric(4, 3)
    CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1));

INSERT INTO tags (name, kind, category, color, description, sort) VALUES
    ('量级·头部', 'system', '量级', '#2f5bea', '粉丝数 ≥ 100 万', 10),
    ('量级·腰部', 'system', '量级', '#2f5bea', '粉丝数 10 万 – 100 万', 20),
    ('量级·成长', 'system', '量级', '#2f5bea', '粉丝数 1 万 – 10 万', 30),
    ('量级·新锐', 'system', '量级', '#2f5bea', '粉丝数 < 1 万', 40),
    ('更新频率·日更', 'system', '更新频率', '#0e9384', '近 30 天周均发布 ≥ 6 条', 50),
    ('更新频率·周更3+', 'system', '更新频率', '#0e9384', '近 30 天周均发布 3 – 6 条（不含 6）', 60),
    ('更新频率·周更1-2', 'system', '更新频率', '#0e9384', '近 30 天周均发布 1 – 3 条（不含 3）', 70),
    ('更新频率·断更', 'system', '更新频率', '#0e9384', '近 30 天周均发布 < 1 条', 80),
    ('爆款率·高', 'system', '爆款率', '#d97706', '近 30 天有效作品 ≥ 5 条且爆款率 ≥ 30%', 90),
    ('爆款率·中', 'system', '爆款率', '#d97706', '近 30 天有效作品 ≥ 5 条且爆款率 10% – 30%', 100),
    ('爆款率·低', 'system', '爆款率', '#d97706', '近 30 天有效作品 ≥ 5 条且爆款率 < 10%', 110),
    ('内容形式·口播', 'system', '内容形式', '#7c3aed', '真人出镜讲解/口播为主', 120),
    ('内容形式·剧情', 'system', '内容形式', '#7c3aed', '情景剧/剧情演绎', 130),
    ('内容形式·图文', 'system', '内容形式', '#7c3aed', '图文/图集为主', 140),
    ('内容形式·测评', 'system', '内容形式', '#7c3aed', '产品/物品对比测评', 150),
    ('内容形式·教程', 'system', '内容形式', '#7c3aed', '步骤教学/干货教程', 160),
    ('内容形式·vlog', 'system', '内容形式', '#7c3aed', '日常记录/vlog', 170),
    ('内容形式·切片', 'system', '内容形式', '#7c3aed', '直播/长视频切片', 180),
    ('内容形式·混剪', 'system', '内容形式', '#7c3aed', '素材混剪/卡点混剪', 190)
ON CONFLICT (name) DO NOTHING;
