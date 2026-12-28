# Proposal — 灵感罗盘 TrackLens · P1 迭代（剩余工作任务）

## Why

P0 大任务（`tracklens-product`）已归档，但 `docs/P1-下一迭代提案.md` §2 列出的 8 项 P1 范围候选尚未开发：多平台适配、浏览器插件一键入库、周报与推送、跨作品需求聚合、AI 脚本大纲、内容日历视图、T+3/T+7 自动复盘回写、多账号矩阵。这些能力把「仅抖音、单账号、单作品视角」的 P0 工作台，补全为可持续自用的一体化创作情报闭环。

## What Changes

- **P1-F1 多平台适配**：采集注册表支持 `capability` 默认路由 + `平台:能力` 精细路由；新增 `collection_gateway` 适配器（可配置的第三方采集网关）支持 `kuaishou` / `xiaohongshu` 的 profile/works/work_detail/comments/hot_board；账号输入解析支持快手/小红书主页链接与口令；账号建档按解析出的平台路由。
- **P1-F2 浏览器插件一键入库**：新增 `POST /api/plugin/ingest`（页面上下文 → 灵感卡，按 URL 幂等去重）、CORS 允许扩展来源；交付 `extension/` Chrome MV3 插件（抖音/快手/小红书页面采集 + 弹窗提交）。
- **P1-F3 跨作品/赛道级需求聚合**：把 `comment_demands` 按相似度聚合为赛道需求榜（提及数、作品数、样本评论、周趋势），提供 `/api/demands/aggregate`、`/api/demands/trend` 与前端「需求榜」页，可一键转灵感卡。
- **P1-F4 周报与推送**：按 ISO 周生成/持久化周报（热词、起飞榜、需求榜、选题进展、关键词命中），支持飞书/企业微信 Webhook 推送与定时任务，前端 `/reports` 页。
- **P1-F5 AI 脚本大纲**：选题卡生成口播脚本草稿（钩子/分段大纲/口播稿/标题变体/拍摄提示），经 `llm_usage` 预算守卫；草稿可编辑、可确认覆盖；前端选题详情内展示与编辑。
- **P1-F6 内容日历视图**：`GET /api/topics/calendar` 按周/月返回排期选题与已发布选题；前端 `/calendar` 月/周日历，支持改期与状态查看。
- **P1-F7 T+3/T+7 自动复盘回写**：按发布时间创建 T+3/T+7 复盘占位（`my_work_review_slots`），定时扫描标记到期/错过，快照/导入/编辑后回填并给出相对个人基线的对比判定；提供复盘计划 API 与前端展示。
- **P1-F8 多账号矩阵**：允许同一用户绑定多个 `me` 账号并通过 `app_settings` 记录当前激活账号；`/api/me` 全部接口按激活账号作用域隔离；提供列表/切换接口与前端切换器；解绑当前账号后自动回退到其他 me 账号。

## Capabilities

### New Capabilities

- `platform-adapters`: 多平台采集路由与快手/小红书适配、账号链接解析。
- `browser-plugin-ingest`: 浏览器插件页面上下文一键入库与扩展清单。
- `demand-aggregation`: 跨作品/赛道级评论需求聚合榜与趋势。
- `weekly-report`: 周报生成、持久化、Webhook 推送与定时调度。
- `ai-script-outline`: 选题卡 AI 口播脚本大纲（预算守卫、可编辑草稿）。
- `content-calendar`: 选题排期与发布的内容日历视图。
- `review-writeback`: T+3/T+7 复盘占位、到期扫描、回填与对比。
- `multi-account-matrix`: 多 `me` 账号绑定、切换与作用域隔离。

### Modified Capabilities

- `own-account-review`：我的账号绑定由单选改为可多选 + 激活切换；新增 T+3/T+7 自动复盘回写（详见 `review-writeback` 与 `multi-account-matrix` 规格增量）。
- `inspiration-topics`：选题卡新增 AI 脚本草稿与日历区间查询（详见 `ai-script-outline`、`content-calendar`）。

## Impact

- **迁移**：新增 `app/migrations/017_p1_iteration.sql`（`topic_scripts`、`weekly_reports`、`my_work_review_slots`、`inspirations.plugin_source` 等）。
- **后端**：`app/collectors/*`、`app/accounts/parsing.py`、`app/api/plugin.py`、`app/demands/*`、`app/reports/*`、`app/topics/*`、`app/me/*`、`app/jobs/*`、`app/main.py`。
- **前端**：`web/app/calendar`、`web/app/reports`、`web/app/demands`（或在导航内新增）、`web/components/*`、`web/lib/api.ts`、`web/lib/navigation.ts`。
- **扩展**：`extension/`（manifest.json / popup / background / content）。
- **测试**：`tests/test_p1_*.py` 覆盖 8 个能力；既有 T8 绑定单选断言随规格更新为多账号语义。