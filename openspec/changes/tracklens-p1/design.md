# Design — 灵感罗盘 TrackLens · P1 迭代

## 1. 总览

P1 沿用 P0 的分层：`api`（FastAPI 路由 + Pydantic 模型）→ 领域服务（纯函数 + 连接级事务）→ `migrations/*.sql`。新增功能尽量复用既有表与组件（inspirations / topics / keywords / comment_demands / my_works / my_work_snapshots / app_settings / jobs）。

## 2. 数据模型（迁移 017_p1_iteration.sql）

- `topic_scripts`：`topic_id uuid PRIMARY KEY REFERENCES topics(id) ON DELETE CASCADE`，`status text CHECK ('draft','edited','final')`，`draft jsonb NOT NULL`（hooks/outline/script/title_variants/shooting_notes），`ai_original jsonb`（首次/最近 AI 原始输出，便于对比），`requirements text`，`duration_sec int`，`model text`，`prompt_version text`，`edited_by_user boolean`，`generated_at timestamptz`，`updated_at timestamptz`。
- `weekly_reports`：`id bigserial`，`week_start date UNIQUE NOT NULL`（周一，Asia/Shanghai），`week_end date NOT NULL`，`status text CHECK ('generated')`，`payload jsonb NOT NULL`，`summary text NOT NULL`，`deliveries jsonb DEFAULT '[]'`，`created_at`，`updated_at`。
- `my_work_review_slots`：`id bigserial`，`my_work_id uuid REFERENCES my_works(id) ON DELETE CASCADE`，`stage text CHECK ('3d','7d')`，`due_at timestamptz NOT NULL`，`status text CHECK ('pending','due','filled','missed') DEFAULT 'pending'`，`snapshot_id bigint REFERENCES my_work_snapshots(id) ON DELETE SET NULL`，`engagement bigint`，`baseline_median numeric`，`baseline_sample_size int`，`ratio numeric(8,3)`，`verdict text CHECK ('above','on_track','below','unknown')`，`filled_at timestamptz`，`filled_source text`，`created_at`，`updated_at`，`UNIQUE(my_work_id, stage)`。
- `inspirations`：新增列 `plugin_meta jsonb`（插件页面上下文：page_type/url/title/author/stats），`source_url` 复用；不改 source_type 约束（插件统一 `source_type='manual'`，tag 含「插件采集」）。
- `jobs.job_type` CHECK 扩展：`weekly_report`、`my_review_scan`（`comment_sync_patrol` 若实现则一并加入）。

## 3. 关键设计决策

| 能力 | 决策 |
|---|---|
| F1 多平台 | 路由键支持 `平台:能力`（如 `kuaishou:profile`），无匹配回退默认 `能力`（兼容抖音全部既有配置与测试）；`collection_gateway` 适配器走可配置 REST 网关（默认按 `/api/v1/{platform}/...` 归一化），返回统一 DTO；`parse_account_input` 返回 `platform` + `platform_uid`（快手 `3x...` / 小红书 24 位 hex user id），无法本地解析的短链走 `resolve_url` 并由适配器 `resolve_account_identity` 解析；`accounts.platform` 记录真实平台。 |
| F2 插件入库 | `POST /api/plugin/ingest`：校验 URL 仅 http/https、长度≤2048；按 `source_url`（规范化后）+ `plugin_meta.page_type` 查重，命中返回已有灵感卡 `created=false`；否则调用 `create_inspiration(source_type='manual', source_url=url, excerpt=..., tags=['插件采集', ...])` 并写入 `plugin_meta`；CORS `allow_origin_regex` 允许 `chrome-extension://` / `moz-extension://`。 |
| F3 需求聚合 | 读 `comment_demands` JOIN `comments` JOIN `works` JOIN `accounts`（可选 `track_id` 过滤），按 `demand_type` 分组后用字符二元组 Jaccard ≥0.45（或子串包含）簇化，簇内取提及数最高的原文为 label；`work_count` 去重 works；`weekly_trend` 按评论 `publish_time` 所在 ISO 周分桶（近 8 周）；支持 `days` 窗口；结果稳定排序（mention_count desc, work_count desc, label asc）；可转灵感卡（取簇内最高赞评论，source_type='comment'）。 |
| F4 周报 | 周报周口径为 Asia/Shanghai 周一 00:00 至下周一 00:00；汇总五段：`hot_words`（本周 stat_week 热词 Top 10 + 新词）、`rising_works`（trend 起飞榜 Top 10）、`demands`（复用 F3 聚合 Top 10）、`topics`（本周新增/已发布/当前状态分布/关联已发布作品）、`keyword_hits`（本周 keyword_hits 按关键词计数 Top 10）；`summary` 为纯文本摘要（供 Webhook）；推送：飞书 `{"msg_type":"text","content":{"text":...}}`、企微 `{"msgtype":"markdown","markdown":{"content":...}}`，Webhook 从环境变量 `REPORT_FEISHU_WEBHOOK` / `REPORT_WECOM_WEBHOOK` 读取；未配置返回 `skipped`；推送结果合并写入 `deliveries`。定时任务 `weekly_report` 每周一 08:30（Asia/Shanghai）生成上周周报并在配置了 Webhook 时自动推送（幂等：同周已存在则刷新 payload 不重复建行，已推送则不重复推送除非手动 force）。 |
| F5 脚本大纲 | Prompt `topic_script_v1.md`，输入：选题标题候选/角度/受众/亮点/备注 + 来源灵感摘录 + 关联参考作品标题/拆解钩子；输出 JSON（hooks 3-5、outline 3-8、script、title_variants 3-5、shooting_notes）；`guarded_chat_completion(purpose='topic_script')`，超预算 429、未配置 503、调用失败 502、JSON/结构校验失败 422；已有草稿被用户编辑过且未传 `confirm=true` → 409 `SCRIPT_OVERWRITE_CONFIRM`；`PUT` 手动保存（status=edited，edited_by_user=true）。 |
| F6 日历 | `GET /api/topics/calendar?start=&end=`（含端点，区间 ≤ 62 天，缺省=当前自然月 Asia/Shanghai）；返回 `days: [{date, scheduled:[topic...], published:[topic...]}]` 仅含有内容的日期或补齐区间全部日期（补齐更利于前端日历）；`POST /api/topics/{id}/schedule` 或复用现有 PATCH `planned_date` 改期。前端月/周切换、上/下/今天、改期（日期输入）、状态徽标、点击跳转灵感选题。 |
| F7 复盘回写 | `publish_time` 存在时创建 `3d`（+72h）与 `7d`（+168h）slot；`scan_review_slots(conn, now)`：`pending → due`（due_at ≤ now）、`due → missed`（due_at + 7d < now 且未回填）；`backfill_review_slot(conn, slot, engagement, source, snapshot_id)` 以最近 20 条其他作品互动量中位数（复用基线口径）算 `ratio` 并判定 above/on_track/below/unknown；触发回填：`add_snapshot` stage=72h→3d、7d→7d（亦接受 manual/import 且 captured_at 已过 due 时回填最近应填 slot）；`import_my_works` / `create_my_work` / `update_my_work` / `delete_my_work` 后调用 `sync_work_review_slots`（按当前发布时间的互动量在 due 已到且未回填时回填当前值，source='current'；无 publish_time 不创建）；API：`GET /api/me/reviews`（激活账号全部 slot + 汇总）、`POST /api/me/reviews/scan`（手动扫描）。 |
| F8 多账号 | 取消 `role='me'` 单选：`bind_me_account` 将目标账号置为 `role='me'` 并写入 `app_settings['me.active_account_id']`（保留其他 me 账号）；`_get_me_account(conn, account_id=None)` 优先显式 account_id（须为 me，否则 404/400），否则读 active 指针，指针失效则回退最早创建的 me；所有 `/api/me/*` 端点接受可选 `account_id` query/body（默认激活账号）；`POST /api/me/switch {account_id}`；`GET /api/me/accounts`；`POST /api/me/unbind` 支持 `account_id`，缺省解绑当前激活账号，解绑后 active 回退到其余最早 me 或清空；`get_overview` 增加 `accounts` 列表与 `active_account_id`。 |

## 4. 兼容性

- 采集路由缺省回落旧 `capability -> backend` 键，原有 `endpoints.json` 与 `test_collectors*` 无需修改。
- `/api/me/overview` 等响应保持原字段，仅追加 `accounts`/`active_account_id`/`review_slots`（可选）。
- 既有 `test_me_integration.py` 中「绑定 B 后 A 降级为 benchmark」的单选断言更新为多账号语义（A、B 均为 me，激活 B）。