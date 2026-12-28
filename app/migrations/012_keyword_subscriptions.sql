-- 012_keyword_subscriptions.sql
-- T4-F4 关键词/订阅词命中高亮：
-- 1) 新增用户订阅词表 keyword_subscriptions（赛道关键词继续存 tracks.keywords）；
-- 2) normalized 列存归一化匹配形式（NFKC、小写、繁转简、去空白与 #），同形订阅词唯一，避免全半角/大小写重复订阅。
CREATE TABLE IF NOT EXISTS keyword_subscriptions (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    word       text NOT NULL,
    normalized text NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
DROP TRIGGER IF EXISTS trg_keyword_subscriptions_updated_at ON keyword_subscriptions;
CREATE TRIGGER trg_keyword_subscriptions_updated_at BEFORE UPDATE ON keyword_subscriptions
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
