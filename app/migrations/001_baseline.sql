-- 001_baseline.sql —— 由 w1/db/001_init.sql 迁移而来（T0-F2）
-- 差异：去掉外层 BEGIN/COMMIT（由 app/db.py runner 统一事务控制）；末尾追加 app_settings 初始配置（幂等）。
-- 约定：本文件一旦在环境上应用，不再修改；后续结构变更只新增 002_*.sql。

-- TrackLens / 灵感罗盘 · P0 初始数据模型
-- 目标库：PostgreSQL 16 + pgvector（镜像 pgvector/pgvector:pg16）
-- 幂等：可重复执行（IF NOT EXISTS / CREATE OR REPLACE）
-- 约定：
--   1) 所有时间戳为 timestamptz，写入用 UTC，展示按 Asia/Shanghai
--   2) 平台原始 ID（sec_uid / aweme_id / comment_id）存 text，不与内部 uuid 混用
--   3) 指标类字段带 metric_version，口径升级时不清洗历史结果
--   4) 只存公开数据；不存手机号、私信、登录凭据（凭据走 OS keyring / 环境变量）


CREATE EXTENSION IF NOT EXISTS vector;

-- ---------------------------------------------------------------------------
-- 通用：updated_at 触发器
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ---------------------------------------------------------------------------
-- 赛道（Track）：一个工作区可并行多个赛道
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tracks (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL UNIQUE,
    platform    text NOT NULL DEFAULT 'douyin',
    keywords    text[] NOT NULL DEFAULT '{}',   -- 赛道关键词（热词命中/热榜高亮用）
    description text,
    color       text,
    is_active   boolean NOT NULL DEFAULT true,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- 账号资产库
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS accounts (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    platform       text NOT NULL DEFAULT 'douyin',
    platform_uid   text NOT NULL,              -- 抖音：sec_uid
    track_id       uuid REFERENCES tracks(id) ON DELETE SET NULL,
    nickname       text NOT NULL,
    avatar_url     text,
    douyin_id      text,                       -- 抖音号（对外展示 ID）
    bio            text,
    verified       boolean NOT NULL DEFAULT false,
    followers      bigint,
    following_count bigint,
    total_likes    bigint,
    works_count    integer,
    role           text NOT NULL DEFAULT 'benchmark'
                   CHECK (role IN ('me', 'benchmark', 'cross', 'observe', 'dropped')),
    status         text NOT NULL DEFAULT 'active'
                   CHECK (status IN ('active', 'paused', 'login_required', 'error')),
    note           text,
    first_seen_at  timestamptz NOT NULL DEFAULT now(),
    last_synced_at timestamptz,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (platform, platform_uid)
);
CREATE INDEX IF NOT EXISTS idx_accounts_role_status ON accounts (role, status);
CREATE INDEX IF NOT EXISTS idx_accounts_track ON accounts (track_id);
DROP TRIGGER IF EXISTS trg_accounts_updated_at ON accounts;
CREATE TRIGGER trg_accounts_updated_at BEFORE UPDATE ON accounts
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE IF NOT EXISTS account_snapshots (
    account_id     uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    stat_date      date NOT NULL,              -- 业务日（Asia/Shanghai）
    followers      bigint,
    total_likes    bigint,
    works_count    integer,
    delta_followers bigint,                    -- 相对上一快照的净增（应用层计算）
    captured_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id, stat_date)
);

-- 标签：system=自动分层（量级/更新频率/爆款率/内容形式），custom=用户自定义
CREATE TABLE IF NOT EXISTS tags (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL UNIQUE,
    kind        text NOT NULL DEFAULT 'custom' CHECK (kind IN ('system', 'custom')),
    category    text,                          -- 如：量级 / 更新频率 / 爆款率 / 内容形式 / 赛道 / 自定义
    color       text,
    description text,
    sort        integer NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
DROP TRIGGER IF EXISTS trg_tags_updated_at ON tags;
CREATE TRIGGER trg_tags_updated_at BEFORE UPDATE ON tags
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE IF NOT EXISTS account_tags (
    account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    tag_id     uuid NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    source     text NOT NULL DEFAULT 'manual' CHECK (source IN ('auto', 'manual')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id, tag_id)
);
CREATE INDEX IF NOT EXISTS idx_account_tags_tag ON account_tags (tag_id);

-- 分组：static=手动入组；smart=按 rule_json 规则计算成员（本表存计算结果快照）
CREATE TABLE IF NOT EXISTS groups (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL UNIQUE,
    description text,
    kind        text NOT NULL DEFAULT 'static' CHECK (kind IN ('static', 'smart')),
    rule_json   jsonb,                         -- smart: {"all":[{"field":"followers","op":"lt","value":50000}, ...]}
    color       text,
    sort        integer NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
DROP TRIGGER IF EXISTS trg_groups_updated_at ON groups;
CREATE TRIGGER trg_groups_updated_at BEFORE UPDATE ON groups
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE IF NOT EXISTS group_members (
    group_id   uuid NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    added_by   text NOT NULL DEFAULT 'manual' CHECK (added_by IN ('manual', 'rule')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (group_id, account_id)
);
CREATE INDEX IF NOT EXISTS idx_group_members_account ON group_members (account_id);

-- ---------------------------------------------------------------------------
-- 作品与快照
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS works (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    platform         text NOT NULL DEFAULT 'douyin',
    platform_work_id text NOT NULL,            -- 抖音：aweme_id
    account_id       uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    work_type        text NOT NULL DEFAULT 'video' CHECK (work_type IN ('video', 'image', 'other')),
    title            text,                     -- 作品标题（若平台提供）
    description      text,                     -- 文案/描述（含话题原文）
    hashtags         text[] NOT NULL DEFAULT '{}',
    duration_sec     integer,
    publish_time     timestamptz,
    cover_url        text,
    share_url        text,
    media_url        text,                     -- 仅当用户显式开启媒体下载时写入
    music_title      text,
    digg             bigint NOT NULL DEFAULT 0,
    comment_count    integer NOT NULL DEFAULT 0,
    collect_count    bigint NOT NULL DEFAULT 0,
    share_count      bigint NOT NULL DEFAULT 0,
    play_count       bigint,                   -- 对标作品通常不可得，保持 NULL，不估算
    -- 派生指标（由指标任务写入；口径见 PRD §6）
    viral_index      numeric(5, 2),            -- 爆款指数 BI 0–100
    rising_score     numeric(5, 2),            -- 起飞指数 0–100
    is_viral         boolean NOT NULL DEFAULT false,
    is_rising        boolean NOT NULL DEFAULT false,
    metric_version   smallint NOT NULL DEFAULT 1,
    -- AI 处理状态
    analysis_status  text NOT NULL DEFAULT 'none'
                     CHECK (analysis_status IN ('pending', 'running', 'done', 'failed')),
    transcript_status text NOT NULL DEFAULT 'none'
                     CHECK (transcript_status IN ('none', 'pending', 'running', 'done', 'failed')),
    source           text NOT NULL DEFAULT 'collector'
                     CHECK (source IN ('collector', 'manual', 'plugin', 'import')),
    raw              jsonb NOT NULL DEFAULT '{}',   -- 原始响应节选（排障用，注意裁剪）
    first_seen_at    timestamptz NOT NULL DEFAULT now(),
    last_synced_at   timestamptz,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (platform, platform_work_id)
);
CREATE INDEX IF NOT EXISTS idx_works_account_publish ON works (account_id, publish_time DESC);
CREATE INDEX IF NOT EXISTS idx_works_publish ON works (publish_time DESC);
CREATE INDEX IF NOT EXISTS idx_works_viral ON works (viral_index DESC NULLS LAST);
CREATE INDEX IF NOT EXISTS idx_works_rising ON works (is_rising) WHERE is_rising;
CREATE INDEX IF NOT EXISTS idx_works_rising_score ON works (rising_score DESC NULLS LAST);
CREATE INDEX IF NOT EXISTS idx_works_analysis ON works (analysis_status) WHERE analysis_status <> 'none';
DROP TRIGGER IF EXISTS trg_works_updated_at ON works;
CREATE TRIGGER trg_works_updated_at BEFORE UPDATE ON works
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE IF NOT EXISTS work_snapshots (
    work_id       uuid NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    captured_at   timestamptz NOT NULL,
    digg          bigint,
    comment_count integer,
    collect_count bigint,
    share_count   bigint,
    play_count    bigint,
    delta_digg    bigint,                       -- 相对上一快照的点赞增量（应用层计算）
    PRIMARY KEY (work_id, captured_at)
);

-- 作品文案转写（W5 使用；本地 faster-whisper）
CREATE TABLE IF NOT EXISTS work_transcripts (
    work_id      uuid PRIMARY KEY REFERENCES works(id) ON DELETE CASCADE,
    transcript   text NOT NULL,
    language     text,
    model        text,                          -- 如 faster-whisper small
    duration_sec integer,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);
DROP TRIGGER IF EXISTS trg_work_transcripts_updated_at ON work_transcripts;
CREATE TRIGGER trg_work_transcripts_updated_at BEFORE UPDATE ON work_transcripts
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- 爆款拆解报告（W5 使用；LLM JSON Schema 输出）
CREATE TABLE IF NOT EXISTS work_analyses (
    work_id        uuid PRIMARY KEY REFERENCES works(id) ON DELETE CASCADE,
    status         text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'final')),
    report         jsonb NOT NULL,              -- {topic_type, audience, hook, structure[], emotion, golden_lines[], playbook[], risks[]}
    model          text,
    prompt_version text,
    edited_by_user boolean NOT NULL DEFAULT false,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now()
);
DROP TRIGGER IF EXISTS trg_work_analyses_updated_at ON work_analyses;
CREATE TRIGGER trg_work_analyses_updated_at BEFORE UPDATE ON work_analyses
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ---------------------------------------------------------------------------
-- 评论区
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS comment_clusters (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    work_id            uuid REFERENCES works(id) ON DELETE CASCADE,  -- NULL = 跨作品（赛道级聚合）
    label              text NOT NULL,           -- 聚类主题名（LLM 生成）
    summary            text,
    intent             text CHECK (intent IN ('demand', 'question', 'resonance', 'critique', 'meme', 'link_request', 'info', 'other')),
    comment_count      integer NOT NULL DEFAULT 0,
    ratio              numeric(5, 4),
    sample_comment_ids uuid[] NOT NULL DEFAULT '{}',
    model              text,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_comment_clusters_work ON comment_clusters (work_id);
DROP TRIGGER IF EXISTS trg_comment_clusters_updated_at ON comment_clusters;
CREATE TRIGGER trg_comment_clusters_updated_at BEFORE UPDATE ON comment_clusters
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE IF NOT EXISTS comments (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    platform           text NOT NULL DEFAULT 'douyin',
    platform_comment_id text NOT NULL,          -- 抖音：cid
    work_id            uuid NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    parent_id          text,                    -- 父评论的 platform_comment_id；主评论为 NULL
    author_name        text,                    -- 公开昵称（导出时可脱敏）
    author_platform_id text,                    -- 公开用户 ID（P2 评论者洞察才用，可空）
    content            text NOT NULL,
    digg_count         bigint NOT NULL DEFAULT 0,
    reply_count        integer NOT NULL DEFAULT 0,
    ip_location        text,                    -- 页面公开展示的 IP 属地，可空
    publish_time       timestamptz,
    is_author_reply    boolean NOT NULL DEFAULT false,
    -- AI 标注（由分析流水线写入；中低赞评论只走规则）
    sentiment          text CHECK (sentiment IN ('pos', 'neg', 'neutral', 'mixed')),
    intent_label       text CHECK (intent_label IN ('demand', 'question', 'resonance', 'critique', 'meme', 'link_request', 'info', 'other')),
    is_demand          boolean NOT NULL DEFAULT false,
    cluster_id         uuid REFERENCES comment_clusters(id) ON DELETE SET NULL,
    embedding          vector(1024),            -- 维度需与 embedding 模型一致（bge-small-zh 为 512，届时改列/迁移）
    embedded_at        timestamptz,
    fetched_at         timestamptz NOT NULL DEFAULT now(),
    created_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (work_id, platform_comment_id),
    CHECK (parent_id IS NULL OR parent_id <> platform_comment_id)
);
CREATE INDEX IF NOT EXISTS idx_comments_work_digg ON comments (work_id, digg_count DESC);
CREATE INDEX IF NOT EXISTS idx_comments_parent ON comments (work_id, parent_id);
CREATE INDEX IF NOT EXISTS idx_comments_root ON comments (work_id) WHERE parent_id IS NULL;
CREATE INDEX IF NOT EXISTS idx_comments_intent ON comments (work_id, intent_label) WHERE intent_label IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_comments_demand ON comments (work_id) WHERE is_demand;
CREATE INDEX IF NOT EXISTS idx_comments_cluster ON comments (cluster_id) WHERE cluster_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_comments_embedding ON comments USING hnsw (embedding vector_cosine_ops);

-- ---------------------------------------------------------------------------
-- 榜单流行
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hot_items (
    id             bigserial PRIMARY KEY,
    platform       text NOT NULL DEFAULT 'douyin',
    board_type     text NOT NULL,               -- 热榜 / 热搜 / 挑战 / 音乐（按采集端命名）
    snapshot_at    timestamptz NOT NULL,        -- 抓取批次的整点时间
    rank           integer NOT NULL,
    title          text NOT NULL,
    heat           bigint,
    category       text,
    item_url       text,
    matched_keyword text,                       -- 命中的赛道关键词（可为空）
    raw            jsonb NOT NULL DEFAULT '{}',
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (platform, board_type, snapshot_at, rank)
);
CREATE INDEX IF NOT EXISTS idx_hot_items_board_time ON hot_items (board_type, snapshot_at DESC);
CREATE INDEX IF NOT EXISTS idx_hot_items_matched ON hot_items (matched_keyword) WHERE matched_keyword IS NOT NULL;

-- 赛道热词（周粒度聚合，由已采作品文本计算）
CREATE TABLE IF NOT EXISTS hot_words (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    track_id       uuid NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
    platform       text NOT NULL DEFAULT 'douyin',
    word           text NOT NULL,
    stat_week      date NOT NULL,               -- 周一日期
    mentions       integer NOT NULL DEFAULT 0,
    prev_mentions  integer,
    growth         numeric(8, 4),               -- (本周-上周)/上周；新词为 NULL 且 is_new=true
    is_new         boolean NOT NULL DEFAULT false,
    source         text NOT NULL DEFAULT 'mixed' CHECK (source IN ('title', 'hashtag', 'desc', 'mixed')),
    sample_work_ids uuid[] NOT NULL DEFAULT '{}',
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (track_id, word, stat_week)
);
CREATE INDEX IF NOT EXISTS idx_hot_words_track_week ON hot_words (track_id, stat_week DESC, growth DESC NULLS LAST);

-- ---------------------------------------------------------------------------
-- 灵感与选题
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS inspirations (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_type  text NOT NULL CHECK (source_type IN ('work', 'comment', 'hot_item', 'hot_word', 'manual')),
    source_id    text,                          -- 对应实体的 uuid / bigint / word；manual 为 NULL
    source_url   text,                          -- 可点回原作品/榜单的链接
    excerpt      text,                          -- 原文摘录（评论原文/热榜标题/作品文案）
    insight_type text NOT NULL DEFAULT 'topic'
                 CHECK (insight_type IN ('topic', 'hook', 'structure', 'golden_line', 'demand', 'counter_example', 'other')),
    my_judgment  text,                          -- 我的判断/点评
    track_id     uuid REFERENCES tracks(id) ON DELETE SET NULL,
    tags         text[] NOT NULL DEFAULT '{}',
    status       text NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'evaluated', 'adopted', 'dropped')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_inspirations_status ON inspirations (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_inspirations_source ON inspirations (source_type, source_id);
DROP TRIGGER IF EXISTS trg_inspirations_updated_at ON inspirations;
CREATE TRIGGER trg_inspirations_updated_at BEFORE UPDATE ON inspirations
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- 自有账号作品（私域指标：播放、完播、涨粉等；与 works 分开，避免混用口径）
CREATE TABLE IF NOT EXISTS my_works (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    account_id       uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    work_id          uuid REFERENCES works(id) ON DELETE SET NULL,  -- 若同一作品也被公开采集到
    platform_work_id text,
    title            text,
    publish_time     timestamptz,
    duration_sec     integer,
    play_count       bigint,
    digg_count       bigint,
    comment_count    bigint,
    collect_count    bigint,
    share_count      bigint,
    follower_gain    integer,
    completion_rate  numeric(5, 4),             -- 完播率 0–1
    avg_watch_sec    numeric(8, 2),
    bounce_2s_rate   numeric(5, 4),             -- 2s 跳出率 0–1（导出有则填）
    source           text NOT NULL DEFAULT 'manual'
                     CHECK (source IN ('manual', 'import', 'official_cli', 'collector')),
    attribution_tags text[] NOT NULL DEFAULT '{}', -- 复盘归因标签：选题/标题/封面/前3秒/结构/时长/时段/音乐...
    baseline_state   text NOT NULL DEFAULT 'unknown'
                     CHECK (baseline_state IN ('above', 'on_track', 'below', 'unknown')),
    baseline_ratio   numeric(6, 3),             -- 24h 互动 ÷ 个人近 20 条中位数
    extra            jsonb NOT NULL DEFAULT '{}',
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_my_works_account_platform_work
    ON my_works (account_id, platform_work_id) WHERE platform_work_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_my_works_account_publish ON my_works (account_id, publish_time DESC);
DROP TRIGGER IF EXISTS trg_my_works_updated_at ON my_works;
CREATE TRIGGER trg_my_works_updated_at BEFORE UPDATE ON my_works
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE IF NOT EXISTS my_work_snapshots (
    id              bigserial PRIMARY KEY,
    my_work_id      uuid NOT NULL REFERENCES my_works(id) ON DELETE CASCADE,
    captured_at     timestamptz NOT NULL,
    stage           text NOT NULL DEFAULT 'manual' CHECK (stage IN ('2h', '24h', '72h', '7d', 'manual', 'import')),
    play_count      bigint,
    digg_count      bigint,
    comment_count   bigint,
    collect_count   bigint,
    share_count     bigint,
    follower_gain   integer,
    completion_rate numeric(5, 4),
    UNIQUE (my_work_id, captured_at, stage)
);

CREATE TABLE IF NOT EXISTS topics (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title_candidates   text[] NOT NULL DEFAULT '{}',   -- ≥1 个，应用层校验
    angle              text,
    audience           text,
    expected_highlight text,
    reference_work_ids uuid[] NOT NULL DEFAULT '{}',
    status             text NOT NULL DEFAULT 'backlog'
                       CHECK (status IN ('backlog', 'planned', 'scripting', 'published', 'reviewed', 'dropped')),
    planned_date       date,
    published_at       timestamptz,
    my_work_id         uuid REFERENCES my_works(id) ON DELETE SET NULL,
    track_id           uuid REFERENCES tracks(id) ON DELETE SET NULL,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_topics_status ON topics (status, planned_date NULLS LAST);
DROP TRIGGER IF EXISTS trg_topics_updated_at ON topics;
CREATE TRIGGER trg_topics_updated_at BEFORE UPDATE ON topics
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE IF NOT EXISTS topic_sources (
    topic_id       uuid NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    inspiration_id uuid NOT NULL REFERENCES inspirations(id) ON DELETE CASCADE,
    created_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (topic_id, inspiration_id)
);

-- 状态流转 / 操作日志（灵感卡、选题卡）
CREATE TABLE IF NOT EXISTS activity_logs (
    id          bigserial PRIMARY KEY,
    entity_type text NOT NULL,                  -- inspiration / topic / work / account ...
    entity_id   text NOT NULL,
    action      text NOT NULL,                  -- status_changed / tag_added / created ...
    detail      jsonb NOT NULL DEFAULT '{}',
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_activity_logs_entity ON activity_logs (entity_type, entity_id, created_at DESC);

-- ---------------------------------------------------------------------------
-- 采集任务与观测
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS collection_jobs (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    job_type      text NOT NULL
                  CHECK (job_type IN ('account_sync', 'work_discover', 'work_detail', 'work_snapshot',
                                      'comment_sync', 'hot_snapshot', 'my_account_sync')),
    target_type   text NOT NULL CHECK (target_type IN ('account', 'work', 'hot_board', 'all')),
    target_id     text NOT NULL,                -- 内部 uuid 或 board_type；all 用 '*'
    dedupe_key    text,                         -- 如 comment_sync:<work_id>；仅活跃任务唯一
    priority      smallint NOT NULL DEFAULT 5,  -- 越小越优先
    status        text NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'dead')),
    adapter       text,                         -- 实际执行的 Adapter 名
    attempts      integer NOT NULL DEFAULT 0,
    max_attempts  integer NOT NULL DEFAULT 3,
    scheduled_for timestamptz,
    started_at    timestamptz,
    finished_at   timestamptz,
    last_error    text,
    payload       jsonb NOT NULL DEFAULT '{}',
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_collection_jobs_active_dedupe
    ON collection_jobs (dedupe_key)
    WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS idx_collection_jobs_status ON collection_jobs (status, priority, scheduled_for);
DROP TRIGGER IF EXISTS trg_collection_jobs_updated_at ON collection_jobs;
CREATE TRIGGER trg_collection_jobs_updated_at BEFORE UPDATE ON collection_jobs
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE IF NOT EXISTS collection_attempts (
    id           bigserial PRIMARY KEY,
    job_id       uuid NOT NULL REFERENCES collection_jobs(id) ON DELETE CASCADE,
    attempt_no   integer NOT NULL,
    adapter      text,
    ok           boolean NOT NULL DEFAULT false,
    http_status  integer,
    error        text,
    duration_ms  integer,
    items_count  integer,                       -- 本次返回/入库条数
    request_info jsonb NOT NULL DEFAULT '{}',   -- 路径与方法（脱敏，不含 Cookie/token）
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_collection_attempts_job ON collection_attempts (job_id, created_at DESC);

-- LLM 用量与预算（日 token 上限熔断依据）
CREATE TABLE IF NOT EXISTS llm_usage (
    id                bigserial PRIMARY KEY,
    usage_date        date NOT NULL DEFAULT (now() AT TIME ZONE 'Asia/Shanghai')::date,
    provider          text NOT NULL,
    model             text NOT NULL,
    purpose           text NOT NULL,            -- comment_cluster / work_analysis / comment_qa ...
    prompt_tokens     integer NOT NULL DEFAULT 0,
    completion_tokens integer NOT NULL DEFAULT 0,
    cost_estimate     numeric(12, 4),
    created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_llm_usage_date ON llm_usage (usage_date);

CREATE TABLE IF NOT EXISTS app_settings (
    key        text PRIMARY KEY,
    value      jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);


-- 常用初始设置（按需手动执行）：
-- INSERT INTO app_settings(key, value) VALUES
--   ('llm.daily_token_limit', '1000000'::jsonb),
--   ('collector.min_interval_sec', '2'::jsonb),
--   ('collector.max_interval_sec', '8'::jsonb),
--   ('metrics.version', '1'::jsonb)
-- ON CONFLICT (key) DO NOTHING;

-- ---------------------------------------------------------------------------
-- 初始配置（幂等；后续可由 app_settings 编辑）
-- ---------------------------------------------------------------------------
INSERT INTO app_settings (key, value) VALUES
    ('llm.daily_token_limit', '1000000'::jsonb),
    ('collector.min_interval_sec', '2'::jsonb),
    ('collector.max_interval_sec', '8'::jsonb),
    ('metrics.version', '1'::jsonb)
ON CONFLICT (key) DO NOTHING;
