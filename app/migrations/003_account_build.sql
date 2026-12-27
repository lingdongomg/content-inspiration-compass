-- 003_account_build.sql
-- T2-F1 账号添加与自动建档：
-- 1) 待建档账号只有 sec_uid，nickname 允许为空；
-- 2) 新增独立的建档状态 build_status（pending/ready/failed）与 build_error；
--    status 列继续仅表达采集状态（T1-F4）。
ALTER TABLE accounts ALTER COLUMN nickname DROP NOT NULL;

ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS build_status text NOT NULL DEFAULT 'ready'
    CHECK (build_status IN ('pending', 'ready', 'failed'));

ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS build_error text;
