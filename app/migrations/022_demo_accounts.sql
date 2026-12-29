-- 022_demo_accounts.sql
-- 演示/合成账号标记：`t8_*` 演示账号（t8_peer_demo / t8_me_demo）不对应真实平台账号，
-- 其名下的「对标爆款作品 / 我的作品」也没有真实平台对象。定时采集调度（账号同步 / 作品发现 / 作品快照）
-- 需要跳过这类账号，避免假作品持续以 INVALID_PARAM 失败、污染采集队列失败计数与任务成功率指标。
-- 说明：仅影响定时调度范围；演示账号仍保留在账号池 / 复盘 / 对标池中可读可用。
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS is_demo boolean NOT NULL DEFAULT false;

UPDATE accounts
SET is_demo = true
WHERE platform_uid LIKE 't8\_%';
