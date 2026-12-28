# 灵感罗盘 TrackLens · content-inspiration-compass

面向短视频创作者的 **同赛道内容创作情报工作台**：把「对标账号池 + 平台榜单 + 对标作品评论区」三条数据流，加工成可追溯的选题灵感与爆款拆解，并用数据复盘自己的账号。

- 本地优先：本机 Docker Compose 运行，数据落在本机 PostgreSQL，不依赖云托管
- 只做「情报 → 灵感 → 选题 → 复盘」，**不做自动发布、不做自动私信互动、不做账号群控**
- 采集侧支持抖音为主，并兼容快手 / 小红书的账号解析与通用采集网关（P1-F1），遵循低频、自用、可降级原则

> 非抖音官方产品，与抖音无任何关联；使用前请阅读文档中的合规边界与免责说明。

## 当前状态

| 阶段 | 状态 |
|---|---|
| 需求与方案冻结（PRD v0.2） | ✅ 完成 |
| W1 采集源验证方案 + 本地数据栈 / 25 张表 / 探测脚本 | ✅ 完成（`w1/`） |
| SDD 规格与任务树（OpenSpec） | ✅ 已就绪（`openspec/`） |
| P0 产品开发（T0–T9） | ✅ P0 功能与验收完成并归档（OpenSpec 9 capability / 49 Requirements）：T0 工程底座、T1 采集底座、T2 账号资产库、T3 作品库与指标、T4 榜单、T5 文案转写与爆款拆解、T6 评论区挖掘、T7 灵感与选题、T8 自有账号复盘、T9 集成验收（冒烟 13/13、9 类列表导出、备份/恢复校验、runbook、OpenSpec 归档）全部完成；仅 `9.1.5` 7 天真实自用观察期（至 2027-01-03）进行中（`docs/progress/self-use-log.md`），遗留项见 `docs/P1-下一迭代提案.md` |
| P1 迭代（`tracklens-p1`） | ✅ 8 项功能全部完成：F1 多平台适配（快手/小红书网关）、F2 浏览器插件一键入库（`extension/` MV3）、F3 跨作品/赛道需求聚合（`/demands`）、F4 周报与飞书/企微推送（`/reports`）、F5 AI 脚本大纲（选题脚本面板）、F6 内容日历（`/calendar`）、F7 T+3/T+7 自动复盘回写（`/me` 复盘占位面板 + `my_review_scan` 定时任务）、F8 多账号矩阵（多 `me` 账号与切换）；调研见 `docs/research/P1-F1.md` … `P1-F8.md`；全量 pytest 452 passed、前端构建与真实栈冒烟通过 |

任务进度、勾选状态以 [`openspec/changes/tracklens-product/tasks.md`](openspec/changes/tracklens-product/tasks.md) 与 [`openspec/changes/tracklens-p1/tasks.md`](openspec/changes/tracklens-p1/tasks.md) 为准。

## 产品主闭环

```
建立号池 → 打标签/分组 → 采集（作品 / 快照 / 评论 / 热榜）→ 指标与榜单
   → 评论区挖掘（聚类 / 需求 / 神评 / 带引用问答）→ 灵感卡 → 选题卡
   → 站外自行发布 → 我的账号数据回流与对标复盘
```

## 文档地图

| 文档 | 内容 |
|---|---|
| [PRD v0.2](docs/PRD-v0.2-灵感罗盘-同赛道创作情报工作台.md) | 范围冻结版：定位、P0 模块、指标口径、采集方案、待办 |
| [W1 技术方案](docs/W1-技术方案-采集源验证与数据模型.md) | 采集器部署与探测、25 表数据模型、验收阈值 |
| [采集器部署与登录态](docs/collector-setup.md) | 自托管采集器 v5：部署、管理员/API Key、Cookie 导入、UA 漂移与限流注意 |
| [运行手册 Runbook](docs/runbook.md) | 启停/升级/配置/备份恢复/导出/故障排查（验证码风控、LLM 余额与预算、Whisper 内存与依赖、端口冲突、部署更新）/冒烟与自用验收 |
| [SDD 工作流说明](docs/SDD-工作流说明.md) | OpenSpec 驱动的分层开发规则与固定动作 |
| [Proposal](openspec/changes/tracklens-product/proposal.md) | 大任务的 Why / What / 9 个能力 / 范围外 |
| [Design](openspec/changes/tracklens-product/design.md) | 架构、目录、端口、迁移、Adapter、AI 流水线、测试策略 |
| [Tasks](openspec/changes/tracklens-product/tasks.md) | T0–T9 × 50 功能 × 250 子任务（调研/选项/分析/实现/验证） |
| [规格增量](openspec/changes/tracklens-product/specs/) | 9 个 capability 的行为契约（Requirement + Scenario） |
| [进度日志](docs/progress/) | 每日进展与证据（含 [7 天自用记录](docs/progress/self-use-log.md)） |
| [P1 Proposal](openspec/changes/tracklens-p1/proposal.md) | P1 迭代（8 项功能：多平台适配 / 浏览器插件 / 需求聚合 / 周报推送 / AI 脚本 / 内容日历 / 复盘回写 / 多账号矩阵） |
| [P1 Tasks](openspec/changes/tracklens-p1/tasks.md) | P1-F1…F8 × 5 子任务 + 收尾（全部完成；调研见 `docs/research/P1-F1.md` … `P1-F8.md`） |
| [P1 下一迭代提案](docs/P1-下一迭代提案.md) | 归档遗留项（7 天自用观察期、二级回复专项、真实 LLM/Whisper 评估）、P1 状态更新与后续候选 |

## 规格驱动开发（OpenSpec）

本项目使用 [OpenSpec](https://github.com/Fission-AI/OpenSpec)（`spec-driven` schema）管理需求与实现：整个 P0 是唯一大任务 `tracklens-product`，按模块 → 功能 → 子任务逐层推进，每个功能先完成 `[调研] [选项] [分析]` 再进入 `[实现]` 与 `[验证]`。

```bash
npm install -g @fission-ai/openspec@latest     # 安装 CLI
openspec list                                   # 查看进行中的 change
openspec status --change tracklens-product      # 查看产物与任务状态
openspec validate tracklens-product             # 校验规格与任务
```

## 快速开始（当前为 T0 工程骨架）

需要 Docker（Compose v2）。一条命令起 4 个服务（web + api + worker + postgres；任务队列/调度/预算/向量均存 PostgreSQL，无 Redis 依赖），全部只绑定 `127.0.0.1`：

```bash
cp .env.example .env            # 可选：不复制也能用本地默认值启动
docker compose up -d --build    # 首次构建 api 与 web 镜像
curl http://127.0.0.1:8100/api/health   # {"status":"ok","service":"api","version":"0.1.0"}
```

| 服务 | 地址 | 说明 |
|---|---|---|
| Web 工作台 | http://127.0.0.1:3000 | 前端基座 + `/accounts` 账号池列表/筛选/批量操作/CSV 导出、添加与自动建档、角色/状态/备注、标签与内容形式确认、静态/智能分组、`/accounts/[id]` 画像卡（T2-F1…F6）；`/works` 作品库列表（卡片/表格、多维筛选、排序、分页）与 `/works/[id]` 作品详情（指标、快照曲线、收藏/拆解标记、一键转灵感、文案转写与缓存、爆款拆解报告/人工修订/AI 重新生成确认/要点存为灵感）（T3-F1…F5、T5-F1…F4）；`/trends` 榜单页（自建榜：起飞榜 / 低粉爆款榜 / 高互动榜 / 神评榜，支持赛道与分组筛选；赛道热词周报：Top 热词、环比、新词、示例作品与一键转灵感；关键词与订阅词：热榜/热词命中高亮、订阅词 CRUD、赛道关键词编辑与近 24h 命中提示；平台热榜：48 个半小时槽位、缺采标注、批次条目、补采入口；榜单与热词均可一键转灵感并回溯来源）（T4-F1…F5）；`/jobs` 采集任务中心（状态汇总、筛选、3s 轮询、尝试记录、手动触发能力、重试/取消）与「数据导入」Tab（账号/作品/评论 CSV/XLSX 模板下载、整批校验、行级错误表）；`/inspirations` 灵感与选题（灵感库：新建/筛选/编辑/状态切换/批量清理/`?highlight=` 定位；选题看板：6 列拖拽与按钮迁移、来源链三级跳转、发布关联我的作品）；`/comments` 评论洞察（作品评论采集/补采与状态、评论树与筛选/展开回复、CSV/Excel/脱敏导出、聚类与 8 类意图分布、需求清单与一键转灵感/选题、高赞神评标记金句/钩子、带引用评论问答）；`/me` 我的账号复盘（绑定/解绑我的账号与概览、我的作品 CSV/XLSX 导入与新建/编辑/删除、对标分位对比与口径说明、T+1/3/7 快照时间线与超预期判定、归因标签筛选、复盘详情内嵌评论回流）；P1 新增：`/demands` 赛道需求聚合榜与趋势、`/reports` 周报与飞书/企微推送、`/calendar` 内容日历（月/周切换、改期、跳转选题）、`/inspirations` 选题 AI 脚本大纲面板、`/me` 复盘占位（T+3/T+7）面板与「我的账号矩阵」多账号切换；浏览器插件 `extension/`（Chrome MV3）支持网页作品/评论/热榜条目一键入库；填写 `COLLECTOR_API_KEY` 后粘贴抖音主页链接即可建档并查看最近作品与画像卡 |
| API | http://127.0.0.1:8100 | 健康检查 `/api/health`（FastAPI 文档 `/docs`） |
| PostgreSQL 16 + pgvector | 127.0.0.1:5433 | 用户/库 `tracklens`，本地默认密码见 `.env.example`；任务队列、评论聚类向量等均落此库（P1-9 已摘除 Redis） |
| 采集器（外部） | `host.docker.internal:8000` | 不在本 compose 内；按 [采集器部署说明](docs/collector-setup.md) 部署并导入登录态，产品侧在 `.env` 填 `COLLECTOR_API_KEY` |

> 注意：W1 基础栈（`w1/compose`）与产品栈端口相同，不要同时启动；使用产品栈前先停 W1 栈（`cd w1/compose && docker compose down`）。账号资产库、作品库、榜单、T5 文案转写/爆款拆解、`/jobs` 任务中心与数据导入、T6 评论洞察、T7 灵感与选题、T8 我的账号复盘已可用（本地 Whisper 转写需按 `.env.example` 设置 `INSTALL_ANALYSIS=1` 重建 api/worker 镜像安装 faster-whisper，首次转写会下载模型；T6 二级回复端点若不可用会自动降级为主评论 + 缺口标注）；设置页仍为简化占位，进度以任务清单为准。
>
> api 容器启动时会自动执行数据库迁移（`app/migrations/`，SQL-first，记录在 `schema_migrations`）；也可手动执行 `docker exec tracklens-api python -m app.migrate status` 查看迁移状态。
>
> 运维速查：`bash scripts/backup.sh` 全量备份（pg_dump + metadata.json + 行数/抽样，自动短暂暂停 api/worker 保证一致）；`bash scripts/restore.sh <备份目录> --db <目标库> --force` 恢复并自动校验行数与抽样；`cd e2e && npm install && node smoke.mjs` 运行端到端冒烟（13 步）。所有列表（账号池/作品库/评论/灵感卡/选题卡/我的作品/平台热榜/赛道热词/自建榜）均支持 CSV/XLSX 导出，详见 [运行手册](docs/runbook.md)。

W1 基础栈（采集器验证期使用）：

```bash
cd w1/compose && docker compose up -d
```

## 目录结构

```
docs/         需求、方案、调研（docs/research）、运行手册 runbook.md、进度日志（docs/progress）
openspec/     OpenSpec 主规格（specs/ 9 个 capability）与归档 change（changes/archive/2026-12-28-tracklens-product）
scripts/      备份/恢复脚本（backup.sh / restore.sh）
e2e/          T9-F1 端到端冒烟脚本（smoke.mjs，Playwright-core 驱动本机 Edge）
backups/      本地备份产物（已 .gitignore，不入库）
w1/           W1 已交付资产：DDL、基础栈 Compose、采集器探测脚本
app/          FastAPI 后端（T0 起逐步落地）
web/          Next.js 前端工作台（T0 起逐步落地）
```

## 许可与声明

- 代码以 [MIT License](LICENSE) 开源。
- 本项目与抖音及其关联公司无关，不提供任何官方数据接口；采集能力依赖使用者自行部署的第三方开源组件与本人登录态，仅用于公开信息的个人研究与创作辅助。
- 使用本项目采集或处理数据时，请自行遵守平台规则与当地法律法规；请勿用于批量骚扰、隐私采集、数据转售或其他不当用途。
