# Tasks — 灵感罗盘 TrackLens · P1 迭代

> 结构：大任务（本 change）→ 功能（`## P1-F#`）→ 子任务（`[调研] [选项] [分析] [实现] [验证]`）。
> 规则：每功能前三个子任务（调研/选项/分析）全部勾选后才开始「实现」；调研结论写入 `docs/research/P1-F#.md`；验证逐条对照 `specs/<capability>/spec.md` 的 Scenario。

---

## P1-F1 多平台适配（platform-adapters）

- [x] P1-F1.1 [调研] 现有注册表按能力单键路由、账号输入仅识别抖音的局限与快手/小红书 URL 形态
- [x] P1-F1.2 [选项] 路由扩展方式：A 平台专有 capability 名 vs B `平台:能力` 精细路由 + 默认回退；适配器：A 每平台独立类 vs B 通用 `collection_gateway`
- [x] P1-F1.3 [分析] 写 `docs/research/P1-F1.md`：路由键规则、网关端点与响应归一化约定、账号解析规则
- [x] P1-F1.4 [实现] registry `backend_for(capability, platform)` + `collection_gateway` 适配器 + `parse_account_input` 多平台 + 账号建档/同步按平台路由 + endpoints.json
- [x] P1-F1.5 [验证] 单测与集成测试覆盖路由回退、快手/小红书解析、网关归一化、错误路径

## P1-F2 浏览器插件一键入库（browser-plugin-ingest）

- [x] P1-F2.1 [调研] 浏览器扩展 MV3 结构、页面信息提取来源、灵感卡创建链路与 CORS 现状
- [x] P1-F2.2 [选项] 入库通道：A 新增 `/api/plugin/ingest` 封装去重 vs B 直接调用 `/api/inspirations`；扩展形态：A Chrome MV3 独立目录 vs B 通用用户脚本
- [x] P1-F2.3 [分析] 写 `docs/research/P1-F2.md`：入库 schema、去重键、CORS 策略、扩展权限最小化
- [x] P1-F2.4 [实现] `app/api/plugin.py` + `app/inspirations/plugin.py` + CORS 扩展来源 + `extension/` MV3 插件（popup/background/content）
- [x] P1-F2.5 [验证] 集成测试：首次入库 201、重复 200 去重、非法 URL 422、CORS 预检；扩展 manifest 与文件完整性校验

## P1-F3 跨作品/赛道级需求聚合（demand-aggregation）

- [x] P1-F3.1 [调研] `comment_demands` 表结构、意图标签口径、作品→账号→赛道关联路径、既有关键词/灵感创建链路
- [x] P1-F3.2 [选项] 簇化算法：A 字符二元组 Jaccard 阈值 vs B 向量聚类；聚合：A 实时计算 vs B 物化表
- [x] P1-F3.3 [分析] 写 `docs/research/P1-F3.md`：簇化阈值、排序、趋势分桶、转灵感参数
- [x] P1-F3.4 [实现] `app/demands/aggregation.py` + `app/api/demands.py` + 路由注册 + 前端需求榜页与导航
- [x] P1-F3.5 [验证] 集成测试：相似合并、赛道过滤、趋势分桶、空数据、转灵感；前端构建通过

## P1-F4 周报与推送（weekly-report）

- [x] P1-F4.1 [调研] 热词/起飞榜/需求/选题/关键词命中数据源与表结构、调度器与任务队列约定
- [x] P1-F4.2 [选项] 周报存储：A 新表 weekly_reports 快照 vs B 实时聚合；推送：A Webhook 直推 vs B 仅站内
- [x] P1-F4.3 [分析] 写 `docs/research/P1-F4.md`：周口径、payload 结构、摘要文案、Webhook 请求体、失败隔离
- [x] P1-F4.4 [实现] 迁移 017 + `app/reports/*` + API + 任务与调度 + 前端 `/reports` 页 + 导航
- [x] P1-F4.5 [验证] 集成测试：生成/幂等/缺省周、推送各渠道状态、任务注册与调度 tick、定时自动推送；前端构建通过

## P1-F5 AI 脚本大纲（ai-script-outline）

- [x] P1-F5.1 [调研] LLM 预算守卫调用方式、Prompt 与 JSON 输出校验范式、选题卡字段与来源结构
- [x] P1-F5.2 [选项] 生成方式：A 同步请求 vs B 任务队列；存储：A topic_scripts 独立表 vs B topics JSON 列
- [x] P1-F5.3 [分析] 写 `docs/research/P1-F5.md`：Prompt 输入输出契约、错误码、覆盖确认规则、编辑保存语义
- [x] P1-F5.4 [实现] 迁移 + `app/topics/script.py` + prompts + API + 前端选题详情脚本面板
- [x] P1-F5.5 [验证] 测试：成功/预算超限/未配置/非法输出/409 覆盖确认/PUT 编辑/无草稿 GET；前端构建通过

## P1-F6 内容日历视图（content-calendar）

- [x] P1-F6.1 [调研] topics 表 planned_date/published_at/status 字段、现有更新接口与前端选题页组件
- [x] P1-F6.2 [选项] 日历查询：A 后端聚合区间 vs B 前端拉全量筛选；页面：A 新 `/calendar` 路由 vs B 选题页内标签
- [x] P1-F6.3 [分析] 写 `docs/research/P1-F6.md`：区间校验、时区、返回结构、交互与改期方式
- [x] P1-F6.4 [实现] `GET /api/topics/calendar` + 前端 `/calendar` 页（月/周切换、改期、跳转）+ 导航
- [x] P1-F6.5 [验证] 集成测试：默认月、区间超限 400、scheduled/published 分桶、改期后移动；前端构建通过

## P1-F7 T+3/T+7 自动复盘回写（review-writeback）

- [x] P1-F7.1 [调研] my_works 写入/导入/快照路径、基线判定口径、任务队列与调度扩展点
- [x] P1-F7.2 [选项] 占位存储：A 独立 slots 表 vs B 复用 snapshots 空行；回填触发：A 仅显式快照 vs B 快照+导入+扫描
- [x] P1-F7.3 [分析] 写 `docs/research/P1-F7.md`：slot 状态机、回填优先级与幂等、对比判定复用、API 结构
- [x] P1-F7.4 [实现] 迁移 + `app/me/reviews.py` + 挂接 create/update/import/delete/snapshot + 任务 `my_review_scan` 与调度 + API + 前端展示
- [x] P1-F7.5 [验证] 集成测试：占位创建、扫描到期/错过、72h/7d 快照回填、导入回填、不覆盖已回填、汇总与过滤；前端构建通过

## P1-F8 多账号矩阵（multi-account-matrix）

- [x] P1-F8.1 [调研] `/api/me/*` 全量端点与 `_get_me_account` 等单账号假设、bind/unbind 语义、既有测试断言
- [x] P1-F8.2 [选项] 激活账号存储：A app_settings 指针 vs B accounts 列；接口作用域：A 全部端点统一解析 vs B 仅概览
- [x] P1-F8.3 [分析] 写 `docs/research/P1-F8.md`：激活指针与回退规则、可选 account_id 参数、bind 语义变化与测试更新
- [x] P1-F8.4 [实现] `app/me/service.py` 多账号改造 + API + 前端切换器 + 更新既有测试
- [x] P1-F8.5 [验证] 测试：绑定两个 me、切换隔离、显式 account_id、解绑回退、非 me 拒绝；前端构建通过

## 收尾

- [x] 全量 `pytest -q` 通过；`docker compose up -d --build` 重建；迁移在真实栈应用；API/页面冒烟
- [x] 更新 `docs/progress/2026-12-28.md`、勾选本 tasks.md 全部条目、更新 README 与 P1 提案状态、Git 提交