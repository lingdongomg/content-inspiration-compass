# 灵感罗盘 TrackLens · content-inspiration-compass

面向短视频创作者的 **同赛道内容创作情报工作台**：把「对标账号池 + 平台榜单 + 对标作品评论区」三条数据流，加工成可追溯的选题灵感与爆款拆解，并用数据复盘自己的账号。

- 本地优先：本机 Docker Compose 运行，数据落在本机 PostgreSQL，不依赖云托管
- 只做「情报 → 灵感 → 选题 → 复盘」，**不做自动发布、不做自动私信互动、不做账号群控**
- 仅采集抖音公开数据，遵循低频、自用、可降级原则

> 非抖音官方产品，与抖音无任何关联；使用前请阅读文档中的合规边界与免责说明。

## 当前状态

| 阶段 | 状态 |
|---|---|
| 需求与方案冻结（PRD v0.2） | ✅ 完成 |
| W1 采集源验证方案 + 本地数据栈 / 25 张表 / 探测脚本 | ✅ 完成（`w1/`） |
| SDD 规格与任务树（OpenSpec） | ✅ 已就绪（`openspec/`） |
| P0 产品开发（T0–T9） | 🚧 进行中，见任务清单 |

任务进度、勾选状态以 [`openspec/changes/tracklens-product/tasks.md`](openspec/changes/tracklens-product/tasks.md) 为准。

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
| [SDD 工作流说明](docs/SDD-工作流说明.md) | OpenSpec 驱动的分层开发规则与固定动作 |
| [Proposal](openspec/changes/tracklens-product/proposal.md) | 大任务的 Why / What / 9 个能力 / 范围外 |
| [Design](openspec/changes/tracklens-product/design.md) | 架构、目录、端口、迁移、Adapter、AI 流水线、测试策略 |
| [Tasks](openspec/changes/tracklens-product/tasks.md) | T0–T9 × 50 功能 × 250 子任务（调研/选项/分析/实现/验证） |
| [规格增量](openspec/changes/tracklens-product/specs/) | 9 个 capability 的行为契约（Requirement + Scenario） |
| [进度日志](docs/progress/) | 每日进展与证据 |

## 规格驱动开发（OpenSpec）

本项目使用 [OpenSpec](https://github.com/Fission-AI/OpenSpec)（`spec-driven` schema）管理需求与实现：整个 P0 是唯一大任务 `tracklens-product`，按模块 → 功能 → 子任务逐层推进，每个功能先完成 `[调研] [选项] [分析]` 再进入 `[实现]` 与 `[验证]`。

```bash
npm install -g @fission-ai/openspec@latest     # 安装 CLI
openspec list                                   # 查看进行中的 change
openspec status --change tracklens-product      # 查看产物与任务状态
openspec validate tracklens-product             # 校验规格与任务
```

## 快速开始

> 产品栈（T0）正在开发中，完整启动说明将随 T0 落地更新。当前仓库已包含 W1 的基础栈与数据模型：

```bash
# W1 基础栈：PostgreSQL 16 + pgvector、Redis
cd w1/compose && docker compose up -d
```

采集器与登录态、LLM 与 ASR 的配置说明见 W1 方案与后续的 `docs/runbook.md`。

## 目录结构

```
docs/         需求、方案、调研（docs/research）、进度日志（docs/progress）
openspec/     OpenSpec 规格源与进行中的 change（tracklens-product）
w1/           W1 已交付资产：DDL、基础栈 Compose、采集器探测脚本
app/          FastAPI 后端（T0 起逐步落地）
web/          Next.js 前端工作台（T0 起逐步落地）
```

## 许可与声明

- 代码以 [MIT License](LICENSE) 开源。
- 本项目与抖音及其关联公司无关，不提供任何官方数据接口；采集能力依赖使用者自行部署的第三方开源组件与本人登录态，仅用于公开信息的个人研究与创作辅助。
- 使用本项目采集或处理数据时，请自行遵守平台规则与当地法律法规；请勿用于批量骚扰、隐私采集、数据转售或其他不当用途。
