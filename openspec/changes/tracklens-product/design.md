# Design — 灵感罗盘 TrackLens P0

## Context

- 需求与范围以 `docs/PRD-v0.2-灵感罗盘-同赛道创作情报工作台.md` 为准（已冻结：仅抖音、本机 Docker Compose、接受登录态采集、DeepSeek + 本地 embedding + 日 token 上限、先数据看板后 AI、本地 faster-whisper、对标 30–100 个）。
- 已有可执行资产：`w1/compose/docker-compose.yml`（PG16 + pgvector、Redis）、`w1/db/001_init.sql`（25 张表，已实测幂等）、`w1/scripts/probe_collector.py`、`w1/collector_endpoints.example.json`、`docs/W1-技术方案-采集源验证与数据模型.md`。
- 本 change（`tracklens-product`）是唯一的大任务；`tasks.md` 采用「大任务 → 模块任务组 → 功能 → 子任务」四级结构，每个功能固定五类子任务：调研 → 选项 → 分析 → 实现 → 验证。调研/选项/分析未勾选，不得开始实现（SDD gate）。

## Goals / Non-Goals

**Goals**

- 用可验证的规格与任务清单驱动 P0 交付：每个模块可独立验收，功能边界不漂移。
- 本地优先、单机可跑：一条 `docker compose up -d` 起产品栈，数据与凭据留在本机。
- 采集层对平台改版有韧性：Adapter 抽象 + 多后端 + 导入降级。
- 结论可追溯：任何灵感/拆解/问答都能回到原文。
- 数据看板先于 AI 结论：指标与原始数据先可信，再叠加 AI。

**Non-Goals（P0 不做）**

- 自动发布、自动私信/互动、群控、多账号矩阵运营。
- 快手、小红书、视频号、TikTok 等平台适配；浏览器插件；周报推送。
- 团队协作、权限、多租户、云托管。
- 跨作品需求聚合、AI 脚本扩写、日历视图、经验规则自动生成（P1）。
- 第三方商业数据源接入（TikHub / 蝉妈妈 / 新榜等）。

## Decisions

### D1 产品工程结构（单仓）

```
→ 根/
├─ docker-compose.yml        # P0 产品栈：postgres + redis + api + worker + web
├─ .env.example              # 端口、LLM Key、预算、采集器地址（不提交真实值）
├─ app/                      # FastAPI 后端（Python 3.12）
│  ├─ main.py                # 应用工厂、中间件装配、路由挂载
│  ├─ config.py              # pydantic-settings；运行期参数解析（env > app_settings > 默认）
│  ├─ db.py                  # 连接、事务、SQL 迁移 runner
│  ├─ migrate.py             # 迁移 CLI：python -m app.migrate [migrate|status]
│  ├─ logging.py             # JSON 日志、request_id 上下文、脱敏
│  ├─ errors.py              # AppError 与统一错误信封 / 异常处理器
│  ├─ middleware.py          # RequestContextMiddleware（X-Request-ID、访问日志、500 兜底）
│  ├─ health.py              # 依赖健康检查（PostgreSQL / Redis）
│  ├─ migrations/            # 001_baseline.sql（来自 w1/db/001_init.sql）、002_*.sql …
│  ├─ models/                # SQLAlchemy 模型（与迁移一致，仅映射）
│  ├─ api/                   # 路由层（health.py 已有；accounts/works/inspirations/topics/jobs/... 陆续加入）
│  ├─ services/              # 领域逻辑：建档、标签分组、指标计算、导入导出
│  ├─ collectors/            # CollectorAdapter 接口 + 各后端 + capability 路由 + mock
│  ├─ analysis/              # 转写、聚类、意图标注、拆解、问答、预算守卫
│  ├─ jobs/                  # 调度器与任务处理器（采集/快照/指标/分组重算/热词/聚类）
│  └─ prompts/               # 版本化提示词（文件名含版本，如 breakdown_v1.md）
├─ tests/                    # pytest 后端测试（T0-F3 起）
├─ web/                      # Next.js（App Router）+ TS + Tailwind + ECharts + TanStack Query
├─ w1/                       # W1 资产（已实测）；保留为验证记录
├─ docs/                     # PRD、W1 方案、research/ 调研与决策记录、decisions/ ADR
└─ openspec/                 # OpenSpec 规格源与 change
```

**端口约定**：web `3000`、api `8100`、postgres `5433`、redis `6380`（均绑定 127.0.0.1）；采集器默认 `8000`（独立容器/进程，由 `COLLECTOR_BASE_URL` 指向）。W1 的 `w1/compose` 作为开发期基础栈可继续单独使用；产品栈以根 `docker-compose.yml` 为准，二者不冲突（同端口不可同时起，需要时先停一侧）。

**备选与否决**：双仓（app/web 分仓）否决——单人/小团队维护成本高；切换 Vite+React 否决——Next.js 可同时承载后续文档/SSR 且生态完整。

### D2 数据与迁移：SQL-first

- 以 `w1/db/001_init.sql` 为基线复制为 `app/migrations/001_baseline.sql`（同一份 DDL，避免两处漂移）。
- 迁移由 `app/migrations/` 下按序 SQL 文件 + `schema_migrations(version, name, checksum, applied_at)` 表驱动（runner：`app/db.py`，CLI：`python -m app.migrate [migrate|status]`）；重复执行幂等，单文件事务包裹，失败整体回滚；已应用文件 checksum 变化会被拒绝；P0 不提供自动 downgrade（回滚用备份恢复或新增补偿迁移）。api 容器启动时先执行迁移再启动 uvicorn，worker 依赖 api healthy。
- 后续所有结构变更只允许新增 `002_*.sql`…，不修改已应用文件。
- 应用层用 SQLAlchemy 2.0 Core/ORM 映射表；复杂指标/榜单 SQL 直接参数化 SQL 文件（可读、可测试）。
- **备选**：Alembic 作为迁移框架——否决：模型自动生成迁移在 SQL-first 基线上引入双源；需要时可在 P1 引入且保留 SQL 迁移编号对齐。

### D3 采集层：按能力路由的 Adapter

```python
class CollectorAdapter(Protocol):
    name: str
    def fetch_profile(self, sec_uid: str) -> AccountProfile: ...
    def fetch_works(self, sec_uid: str, cursor: str | None) -> Page[WorkBrief]: ...
    def fetch_work(self, work_id: str) -> WorkDetail: ...
    def fetch_comments(self, work_id: str, cursor: str | None) -> Page[CommentItem]: ...
    def fetch_hot_boards(self) -> list[HotBoard]: ...
```

- `collectors/registry.py` 读取 `collector_endpoints.json`（由 `COLLECTOR_CONFIG_PATH` 指定）形成 `capability → adapter` 映射；某能力未配置时返回明确错误（采集任务失败原因可见）。
- 后端实现：`DouyinAPIBackend`（对应 Douyin_TikTok_Download_API）、`TikTokDownloaderBackend`（GPL-3.0，仅本地进程调用）、`MockBackend`（测试/演示）与手动/导入通道（不走队列）。
- 任务执行：`collection_jobs` 表 + worker 循环（APScheduler 负责定时入队；任务状态机 `queued → running → succeeded | failed → dead`）；入队用 `dedupe_key` 部分唯一索引防重；重试退避 `2^attempts * 10s`，达到 `max_attempts` 进入 `dead`。
- 频控：worker 内单账号串行锁 + 全局令牌桶 + 请求间隔随机 2–8s；收到登录失效/验证码/连续 403 时置账号 `login_required` 并暂停其排队任务。
- **选型落地**：主/备与是否按能力路由由 T1-F1 调研报告定稿；代码层不硬编码，只读配置。
- **降级**：任务中心展示失败与缺口；导入通道标记 `source=manual/import`，界面区分。

### D4 指标计算

- 指标为物化字段（`works.viral_index/rising_score/is_viral/is_rising/metric_version`）+ 服务层计算脚本；同赛道池 = 同平台、近 90 天、已采集作品（默认全赛道；若账号带赛道 `track_id` 则按赛道池，池样本 < 30 时不出百分位）。
- 计算时机：新作品详情入库后、每轮快照任务完成后、以及夜间全量重算任务；口径变更升 `metric_version` 并重算。
- 阈值集中在 `app/config.py`（BI≥90、低粉<5w 且 BI≥95、起飞指数≥95、超预期≥1.5、低于<0.7），测试用例覆盖边界值。
- 所有公式与状态边界必须与规格逐条对应（规格即测试用例来源）。

### D5 AI 分析流水线（成本与可追溯优先）

- **ASR**：本地 faster-whisper worker（默认 small，可在设置中切换 medium）；结果写 `work_transcripts` 并缓存；媒体文件落 `data/media/` 临时目录，转写后可清理；默认不上传云端。
- **评论聚类**：主评论先 embedding（本地 bge-small 级模型；若模型维度与 `comments.embedding` 列 1024 不一致，在迁移中改列维度），作品内 KMeans/HDBSCAN 自动选 K → 每簇取代表样本交 LLM 标注（8 类意图 + 簇名 + 是否需求）→ 回写 `comment_clusters` 与 `comments`；中低赞评论仅规则标注（疑问句/求/链接/@）。所有簇保存 `sample_comment_ids` 以便回查。
- **拆解**：文案（ASR 结果或 `desc`）+ 标题 + 互动数据 → 单次 LLM 调用（`prompts/breakdown_v1.md`，JSON Schema 约束）→ 校验失败重试 1 次 → 写 `work_analyses`（draft）；人工编辑保存（final、edited_by_user=true）。
- **评论问答**：上下文 = 作品文案 + 聚类摘要 + Top N 高赞评论（N=30 可配）；回答必须携带引用评论 ID 列表；无足够依据时返回固定拒答文案；引用 ID 回查评论表返回原文。
- **预算守卫**：所有 LLM 调用经 `analysis/budget.py`，调用前查 `llm_usage` 当日合计与 `settings.llm.daily_token_limit`；批处理任务在入队与执行前双重检查；调用后记账（fail 也记账）。
- **Prompt 版本化**：prompts 目录文件不可变式更新（v1、v2），结果表记录 `prompt_version`/`model`。

### D6 导入导出与分位对比

- 我的作品导入：模板列固定并在页面提供下载；pydantic 校验行级字段；全部合法才写库（或返回失败明细不落库），200 行目标 ≤5s（批量 executemany）。
- 分位对比：以我的作品 `E` 与 `IR` 在池中的百分位计算；页面提供口径浮层（公式、池定义、样本量、数据时间）。
- 导出：通用 CSV 写出器（UTF-8 BOM 兼容 Excel），脱敏开关集中处理（评论者昵称哈希、去掉平台用户 ID）。

### D7 前端信息架构

- 侧边导航：今日概览（占位到 P1 简报）、账号池、榜单、作品库、评论洞察、灵感选题、我的账号、采集任务、设置。
- 路由与 API 对齐：`/accounts`、`/trends`、`/works`、`/comments`、`/inspirations`、`/topics`、`/me`、`/jobs`、`/settings`。
- 状态：TanStack Query 管服务端数据；任务/采集进度用轮询（P1 再评估 SSE）；复杂图表 ECharts；看板拖拽用 `@dnd-kit`。
- 交互红线：所有空状态给下一步引导；所有 AI 结论展示「查看依据」；缺失数据显示「—」不显示 0。

### D8 测试与验证策略

- 后端：pytest（单元：指标边界、状态机、解析器、脱敏；集成：基于测试库的 API 与任务流程，使用 `MockBackend` 与本地 mock LLM）。
- 前端：构建 + 类型检查必过；关键路径（添加账号→作品→转灵感→选题→我的账号导入）以 Playwright 冒烟覆盖（T9）。
- 每个功能的 `验证` 子任务对应规格中的 Scenario 清单；未通过验证的功能不得勾选完成。
- SDD gate 由 `tasks.md` 复选框 + 评审执行；`openspec validate` 在每个模块完成后运行一次。

## Risks / Trade-offs

| 风险 | 影响 | 缓解 |
|---|---|---|
| 采集器接口/签名变更或账号风控 | 采集中断、数据缺口 | 多后端 Adapter + 探测脚本常规回归 + 导入降级 + 界面缺口标注 |
| 单 change 任务体量大（50 个功能） | 进度难追踪、易半途而废 | 任务按模块串行、每功能 5 子任务粒度 ≤ 半天；每日推进并在日志记录；先跑通纵向切片（T0→T1→T2）再扩展 |
| LLM 输出不稳定 | 拆解/聚类质量差 | JSON Schema + 重试 + 人工修订 + prompt 版本化 + 抽样评估写入验证子任务 |
| 本地 Whisper / embedding 占内存 | 本机卡顿 | 默认 small 模型，按需加载，单并发；模型选择在 T5-F1 调研实测后定 |
| 规格与实现漂移 | SDD 形同虚设 | 实现前必须勾调研/选项/分析；验证子任务逐条对照 Scenario；差异回写规格变更 |
| 指标口径误读 | 误导创作决策 | 样本不足不出分位；口径页展示；指标版本化 |
