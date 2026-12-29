# 灵感罗盘 TrackLens · content-inspiration-compass

面向短视频创作者的 **本地优先内容创作情报工作台**：把「对标账号池 + 平台榜单 + 对标作品评论区」三条数据流，加工成可追溯的灵感、选题与爆款拆解，并用同一套数据指标体系复盘自己的账号。

- **本地优先**：本机 Docker Compose 一键运行，业务数据全部落在本机 PostgreSQL，不依赖云托管；所有端口仅绑定 `127.0.0.1`
- **完整创作闭环**：账号资产 → 作品/榜单 → 评论需求 → 灵感 → 选题 → 内容日历 → 自有账号复盘 → 周报
- **只做情报与创作辅助**：不做自动发布、不做自动私信互动、不做账号群控
- **可选外部能力**：采集依赖自托管采集器；LLM 与本地 Whisper 按需启用，不配置也可使用核心看板、导入导出与规则分析
- **多平台**：以抖音为主，同时支持快手 / 小红书的账号解析与通用采集网关，以及 Chrome MV3 浏览器插件一键入库

> 非抖音官方产品，与抖音无任何关联；使用前请阅读 [许可与声明](#许可与声明) 及文档中的合规边界。

![今日概览](docs/assets/readme/overview.jpg)

> 本文截图来自本地真实采集的科技/AI 数据（15 个真实账号、159 条作品、1,709 条已采评论）；`我的账号` 页为未绑定自有账号时的绑定/导入引导空态。首次启动是空库，采集或导入数据后即可看到真实内容。

## 目录

- [项目简介](#项目简介)
- [当前状态](#当前状态)
- [功能与界面预览](#功能与界面预览)
- [页面地图](#页面地图)
- [快速开始](#快速开始)
- [配置说明](#配置说明)
- [首次使用流程](#首次使用流程)
- [浏览器插件](#浏览器插件)
- [常用运维](#常用运维)
- [开发与测试](#开发与测试)
- [文档地图](#文档地图)
- [目录结构](#目录结构)
- [许可与声明](#许可与声明)

## 项目简介

短视频创作最难的不是「没东西写」，而是不知道同赛道正在发生什么、评论区真正在问什么、自己的作品和标杆差在哪里。灵感罗盘把这些动作收进同一个本地工作台：

```text
建立账号池 → 打标签 / 分组 → 采集账号、作品、快照、评论与榜单
   → 作品库 / 指标与榜单 → 评论区聚类与需求挖掘
   → 灵感卡 → 选题卡 → AI 脚本大纲（可选）→ 内容日历排期
   → 站外自行发布 → 我的账号数据回流 → 对标分位 / T+3 / T+7 复盘 → 周报
```

项目适合：

- 需要持续跟踪同赛道对标账号与爆款内容的个人创作者 / 小团队
- 想在自己的电脑上沉淀账号、作品、评论与选题数据，不希望绑定云服务的人
- 需要从评论区需求反推选题、并跟踪自有账号发布后表现的内容运营者

## 当前状态

**P0 与 P1 的功能开发均已收尾**，当前可用的产品模块包括：

| 范围 | 状态 | 说明 |
|---|---|---|
| P0 工程底座与采集（T0–T1） | ✅ 完成 | Docker Compose 本地栈、PostgreSQL 迁移、任务队列 / 调度 / 频控、自托管采集器网关、多平台适配 |
| P0 内容资产与洞察（T2–T7） | ✅ 完成 | 账号池、标签 / 分组、画像卡、作品库、指标引擎、榜单 / 热词、文案转写与爆款拆解、评论洞察、灵感与选题看板 |
| P0 复盘与验收（T8–T9） | ✅ 完成 | 我的账号复盘、对标分位、T+1/3/7 快照、CSV/XLSX 导出、端到端冒烟、备份 / 恢复脚本 |
| P1 迭代（`tracklens-p1` F1–F8） | ✅ 完成 | 多平台采集网关、浏览器插件、需求榜、周报与推送、AI 脚本大纲、内容日历、T+3/T+7 自动复盘回写、多账号矩阵 |
| 7 天真实自用观察期（`9.1.5`） | 🟡 进行中 | 至 2027-01-03，记录见 [`docs/progress/self-use-log.md`](docs/progress/self-use-log.md) |
| 可选外部能力评估 | 🟡 按需 | 真实 LLM Key 下的脚本 / 拆解质量、Whisper 转写、二级回复端点复测均已有降级或注入式测试覆盖 |

**质量基线（最近一次记录）**：后端 `pytest` 全量 **468 passed**；前端 `npm run build` 通过；真实 Docker 栈 4 服务健康（postgres / api / web / worker）；端到端冒烟脚本 13 步通过。

**已知降级与边界**：

- 未配置采集器时，真实采集不可用，但导入导出、看板、复盘等功能仍可使用
- 未配置 `LLM_API_KEY` 时，AI 拆解 / 账号「内容形式」分类 / 脚本大纲 / 评论问答返回明确的 `LLM_NOT_CONFIGURED`，评论聚类自动降级为规则标注（规则簇标签与需求词集均为轻量启发式，语义质量有限）
- 未设置 `INSTALL_ANALYSIS=1` 时，本地 Whisper 转写不可用，其余功能不受影响
- 评论二级回复端点受上游风控影响时，自动降级为主评论采集并明确标注「二级回复缺口」，不伪造回复数据

详细遗留项与后续候选见 [`docs/P1-下一迭代提案.md`](docs/P1-下一迭代提案.md)。

## 功能与界面预览

### 1. 今日概览与账号资产

今日概览把账号池、作品库、近 7 天评论需求、选题推进、采集队列与周报状态汇总到一屏，并提供「添加账号 / 新建灵感 / 刷新概览」等快捷入口。

![今日概览](docs/assets/readme/overview.jpg)

账号池支持：

- 粘贴抖音主页链接、分享口令或 `sec_uid` 添加账号，短链 / 口令后台异步解析并自动建档
- 账号列表按角色、采集状态、量级、标签、分组筛选，支持批量打标签、入组、暂停 / 恢复采集与 CSV 导出
- 标签库：系统自动标签（量级 / 更新频率 / 爆款率 / 内容形式）+ 自定义标签增删改合并
- 静态分组与规则智能分组；账号画像卡展示粉丝、作品、内容形式与发布时段等
- 账号登录态异常提醒与「已重新登录，恢复采集」入口

![账号池](docs/assets/readme/accounts.jpg)

### 2. 榜单与作品库

榜单页包含三类视图：

- **自建榜**：起飞榜 / 低粉爆款榜 / 高互动榜 / 神评榜，支持按赛道、分组筛选，实时计算
- **平台热榜**：每 30 分钟一个快照批次，展示 48 个槽位、缺采标注与补采入口，条目可一键转灵感
- **赛道热词**：周度热词 Top、环比与新词、订阅词每日命中高亮

![榜单 · 平台热榜](docs/assets/readme/trends.jpg)

作品库支持卡片 / 表格两种视图、多维筛选与排序；作品详情聚合派生指标（爆款指数 BI、起飞指数、互动量 / 互动率）、快照曲线、收藏 / 拆解标记、文案转写与爆款拆解报告（可选 LLM / Whisper），并支持一键转灵感。

![作品库](docs/assets/readme/works.jpg)

![作品详情](docs/assets/readme/work-detail.jpg)

### 3. 评论洞察与需求榜

评论洞察支持「全部作品」与「指定作品」两种视图：

- **全部作品视图（默认）**：跨作品扁平列表一次查看 / 筛选 / 导出所有已采评论（含所属作品与作者），并展示覆盖作品数与 8 类意图分布；不需要先选择作品
- **指定作品视图**：在作品下拉中可切换单条作品（或通过 `/comments?work=<id>` 深链），使用评论树、聚类标注、需求清单、神评与带引用问答
- 自动采集：后台每 6 小时按「爆款指数 → 互动量 → 发布时间」挑选尚未采评论的高价值作品入队（受 `COMMENT_DAILY_QUOTA` 日配额约束），列表页也可一键触发「自动采集高价值作品评论」；二级回复端点风控时自动熔断 6 小时并跳过探测，保持「主评论 + 缺口标注」降级
- 采集主评论与二级回复（端点不可用时降级并标注缺口），支持评论树、意图筛选、关键词检索与导出
- 聚类与 8 类意图分布（需求 / 追问 / 共鸣 / 质疑 / 玩梗 / 求链接 / 补充信息 / 其他），未配置 LLM 时规则标注
- 显式需求清单、高赞神评（可标记金句 / 钩子）与带原文引用的评论问答
- 评论导出支持 CSV / Excel / 脱敏 CSV

![评论洞察](docs/assets/readme/comments.jpg)

**需求榜**（`/demands`）把跨作品评论区的相似需求簇化，按时间窗口与赛道聚合，展示提及次数、涉及作品、近 8 周趋势，并支持一键转灵感卡或选题。

### 4. 灵感选题、AI 脚本与内容日历

- 灵感库接收来自作品、拆解、评论、热榜、热词、插件与手动输入的灵感卡，支持筛选、编辑、状态切换与批量清理
- 勾选灵感卡合并生成选题卡；选题看板按「待评估 → 已排期 → 脚本中 → 已发布 → 已复盘」流转，保留三级来源链
- 选题卡内置 AI 脚本大纲面板（需配置 LLM Key），支持编辑、保存与按草稿生成
- 已发布选题可关联「我的作品」，进入后续复盘

![灵感选题 · 看板](docs/assets/readme/inspirations.jpg)

内容日历（`/calendar`）提供月 / 周视图，展示选题排期与已发布内容，点击即可改期或跳回选题继续编辑。

![内容日历](docs/assets/readme/calendar.jpg)

### 5. 周报与我的账号复盘

周报（`/reports`）汇总每周热词、起飞榜、评论需求、选题进展与关键词命中，支持复制摘要与飞书 / 企业微信 Webhook 推送；每周一 08:30 自动生成上一自然周周报。

![周报](docs/assets/readme/reports.jpg)

我的账号（`/me`）用于自有账号复盘：

- 绑定 / 切换「我的账号」矩阵（多账号支持），导入或手动维护我的作品
- 与同赛道对标池对比分位，展示爆款率、互动率与超预期判定
- T+3 / T+7 自动复盘计划与回写；支持 2h / 24h / 72h / 7d 快照、归因标签筛选
- 详情内嵌评论回流，复用评论洞察能力

![我的账号复盘](docs/assets/readme/me.jpg)

### 6. 采集任务、数据导入与系统状态

采集任务中心（`/jobs`）展示任务队列状态汇总、失败尝试记录、重试 / 取消与手动触发；「数据导入」Tab 提供账号 / 作品 / 评论的 CSV / XLSX 模板下载与整批校验导入（任一行错误整批拒绝并列出问题行）。

![采集任务 · 数据导入](docs/assets/readme/jobs-import.jpg)

设置页（`/settings`）展示 API 与数据库健康状态、版本与访问地址、常用维护入口和本地配置说明，可一键重新检查。

![设置 · 系统状态](docs/assets/readme/settings.jpg)

## 页面地图

| 页面 | 路径 | 主要用途 |
|---|---|---|
| 今日概览 | `/` | 账号 / 作品 / 需求 / 选题 / 任务 / 周报汇总与快捷入口 |
| 账号池 | `/accounts` | 账号添加与建档、筛选批量操作、标签库、分组、最近添加卡片 |
| 账号画像卡 | `/accounts/[id]` | 单账号资料、粉丝与作品动态、内容形式、发布时段与热词 |
| 榜单 | `/trends` | 自建榜、平台热榜、赛道热词与关键词订阅 |
| 作品库 | `/works` | 作品检索、筛选、收藏 / 拆解标记、一键转灵感与导出 |
| 作品详情 | `/works/[id]` | 指标、快照曲线、转写与爆款拆解、评论采集入口 |
| 评论洞察 | `/comments` | 评论采集 / 聚类 / 意图分布 / 需求 / 神评 / 带引用问答 |
| 需求榜 | `/demands` | 跨作品评论需求聚合、周趋势与转灵感 |
| 灵感选题 | `/inspirations` | 灵感库、选题看板、AI 脚本大纲 |
| 内容日历 | `/calendar` | 月 / 周排期视图、改期、跳转选题 |
| 周报 | `/reports` | 周报生成、查看、复制摘要与飞书 / 企微推送 |
| 我的账号 | `/me` | 我的账号矩阵、作品导入、对标分位、T+3/T+7 复盘 |
| 采集任务 | `/jobs` | 任务队列、尝试记录、重试 / 取消、手动触发与数据导入 |
| 设置 | `/settings` | API / 数据库健康状态、运行信息与常用维护入口 |

## 快速开始

### 环境要求

- Docker Desktop（Windows / macOS）或 Docker Engine + Compose v2（Linux）
- 建议可用内存 ≥ 4 GB、磁盘 ≥ 5 GB（如需本地 Whisper，模型与依赖会额外占用空间）
- 本机端口 `3000`（Web）、`8100`（API）、`5433`（PostgreSQL）未被占用
- 浏览器建议使用 Chrome / Edge

### 一键启动

```bash
git clone https://github.com/lingdongomg/content-inspiration-compass.git
cd content-inspiration-compass
cp .env.example .env          # Windows PowerShell 可用：Copy-Item .env.example .env
docker compose up -d --build
```

首次启动会构建 `api` / `worker` / `web` 镜像并初始化 PostgreSQL；`api` 启动时自动执行数据库迁移（`app/migrations/`）。

验证服务：

```bash
docker compose ps                      # 4 个容器：postgres / api / web 为 healthy，worker 运行中
curl http://127.0.0.1:8100/api/health  # {"status":"ok","service":"api","version":"0.1.0",...}
```

> Windows PowerShell 中如 `curl` 被别名覆盖，可使用 `Invoke-RestMethod http://127.0.0.1:8100/api/health` 或 `curl.exe`。

打开浏览器访问 **http://127.0.0.1:3000** 即可进入工作台。

### 服务与端口

| 服务 | 地址 | 说明 |
|---|---|---|
| Web 工作台 | http://127.0.0.1:3000 | Next.js 前端页面，所有端口仅绑定本机 `127.0.0.1` |
| API | http://127.0.0.1:8100 | FastAPI 后端；交互式接口文档：http://127.0.0.1:8100/docs |
| PostgreSQL 16 + pgvector | 127.0.0.1:5433 | 默认用户 / 库 `tracklens`，默认密码见 `.env.example`；任务队列 / 调度 / LLM 预算 / 向量都在此库，无 Redis |
| 外部采集器（可选） | `host.docker.internal:8000` | 不在本 Compose 内；真实采集需自行部署并配置登录态，见 [采集器部署说明](docs/collector-setup.md) |

**首次启动是空库**：没有任何账号 / 作品 / 评论数据。你可以先通过 [数据导入](docs/runbook.md) 导入 CSV / Excel 体验完整界面，或按下方说明接入采集器进行真实采集。

停止与清理：

```bash
docker compose stop          # 停止但保留数据
docker compose down          # 删除容器，保留 pgdata 数据卷
docker compose logs -f api worker web   # 查看日志
docker compose down -v       # ⚠️ 删除数据卷，会清空全部本地数据，请先备份
```

> 若之前运行过仓库里的 W1 验证栈（`w1/compose`），请先执行 `cd w1/compose && docker compose down`，避免与产品栈争用 3000 / 8100 / 5433 端口。

### 可选依赖 1：接入真实采集器

项目不内置爬虫；真实采集依赖自托管的开源采集器 [Douyin_TikTok_Download_API v5](https://github.com/Evil0ctal/Douyin_TikTok_Download_API)。完整步骤（部署、管理员 / API Key、导入登录态 Cookie、UA 与限流注意）见 [采集器部署与登录态配置](docs/collector-setup.md)。

简要流程：

1. 按文档在宿主机启动采集器（默认 `http://127.0.0.1:8000`），创建 `douyin:read` API Key，并导入可用的登录态 Cookie
2. 修改本仓库 `.env`：

```dotenv
COLLECTOR_BASE_URL=http://host.docker.internal:8000
COLLECTOR_API_KEY=dtk_xxxxxxxxxxxxxxxx
# 使用真实登录态时建议放慢频率，例如：
COLLECTOR_MIN_INTERVAL_SEC=6
COLLECTOR_MAX_INTERVAL_SEC=10
```

3. 重启应用容器读取配置：

```bash
docker compose up -d --force-recreate api worker
```

采集器未配置或登录态失效时，`/accounts` 与 `/jobs` 会给出明确错误 / `login_required` 提示，不会影响其它已导入数据的功能。

### 可选依赖 2：LLM（AI 拆解、脚本大纲、语义标注、评论问答）

任意 OpenAI 兼容接口均可（默认 DeepSeek）。在 `.env` 中填写：

```dotenv
LLM_API_BASE=https://api.deepseek.com
LLM_API_KEY=sk-xxxxxxxx
LLM_MODEL=deepseek-chat
LLM_DAILY_TOKEN_LIMIT=      # 留空读取 app_settings 默认 1,000,000
```

保存后执行 `docker compose up -d --force-recreate api worker`。未配置 Key 时：

- 作品库、榜单、评论采集、规则聚类、需求清单、灵感选题、内容日历等功能均可正常使用；账号画像卡的「内容形式」分类与自定义标签语义归类暂为空（依赖 LLM）
- 爆款拆解、AI 脚本、语义簇标注、内容形式分类、评论问答会明确提示未配置或降级为规则标注，不会静默伪造结果

### 可选依赖 3：本地 Whisper 转写

视频文案转写在 worker 本地运行，媒体不上传云端。默认镜像不安装 `faster-whisper`，需要时在 `.env` 设置：

```dotenv
INSTALL_ANALYSIS=1
TRANSCRIPT_MODEL=small          # tiny / base / small / medium
HF_ENDPOINT=https://hf-mirror.com   # 国内网络可选
```

然后重建并启动：

```bash
docker compose build api worker
docker compose up -d api worker
```

首次转写会自动下载模型（`small` 约 460 MB）。未开启时转写会返回明确的安装提示，不影响其它功能。

### 可选依赖 4：周报推送（飞书 / 企业微信）

在 `.env` 中配置群机器人 Webhook：

```dotenv
REPORT_FEISHU_WEBHOOK=https://open.feishu.cn/open-apis/bot/v2/hook/...
REPORT_WECOM_WEBHOOK=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...
```

执行 `docker compose up -d --force-recreate api worker` 生效。留空时周报仍可生成和查看，对应推送渠道返回 `skipped`。

## 配置说明

完整配置项与默认值见 [`.env.example`](.env.example) 与 [运行手册](docs/runbook.md)。最常用的几组：

| 配置 | 默认 | 说明 |
|---|---|---|
| `WEB_PORT` / `API_PORT` / `POSTGRES_PORT` | `3000` / `8100` / `5433` | 宿主机端口（仅绑定 `127.0.0.1`）；改端口后同步修改 `NEXT_PUBLIC_API_BASE_URL` 与 `CORS_ORIGINS` 并重建 web |
| `NEXT_PUBLIC_API_BASE_URL` | `http://127.0.0.1:8100` | 浏览器访问 API 的地址（web 镜像构建期写入） |
| `COLLECTOR_BASE_URL` / `COLLECTOR_API_KEY` | `http://host.docker.internal:8000` / 空 | 自托管采集器地址与 Key（真实采集必需） |
| `COLLECTOR_MIN_INTERVAL_SEC` / `MAX` | `2` / `8` | 采集请求随机间隔（秒）；真实登录态建议 `6`–`10` |
| `LLM_API_KEY` / `LLM_MODEL` / `LLM_API_BASE` | 空 / `deepseek-chat` / DeepSeek | OpenAI 兼容 LLM 配置（AI 功能可选） |
| `LLM_DAILY_TOKEN_LIMIT` | 空（种子 1,000,000） | 每日 token 上限，优先级：环境变量 > `app_settings` > 代码默认 |
| `INSTALL_ANALYSIS` | `0` | 设为 `1` 后重建 api / worker 镜像安装 `faster-whisper` |
| `REPORT_FEISHU_WEBHOOK` / `REPORT_WECOM_WEBHOOK` | 空 | 周报推送 Webhook（可选） |
| `METRICS_*` | 见 `.env.example` | 指标窗口 / 最小样本 / 爆款与起飞阈值；修改口径后请同步提升 `METRICS_VERSION` 并重算 |

> 所有密钥只写在本机 `.env`（已加入 `.gitignore`），不要提交到仓库或贴到聊天中。

## 首次使用流程

推荐按下面的顺序体验完整闭环：

1. **准备数据（任选其一）**
   - 真实采集：配置采集器后，在 `/accounts` 粘贴抖音主页链接 / 分享口令 / `sec_uid`，系统异步解析并自动建档、采集最近作品
   - 批量导入：进入 `/jobs` →「数据导入」，下载账号 / 作品 / 评论 CSV 或 XLSX 模板并上传
   - 我的作品：进入 `/me` 下载模板并导入，或手动新建
2. **整理账号资产**：在 `/accounts` 设置角色（我的账号 / 对标 / 跨界参考 / 观察 / 已弃用）、维护标签与分组，点击账号进入画像卡查看粉丝走势与内容形式
3. **发现值得研究的作品**：查看 `/trends` 的平台热榜、自建榜与赛道热词；或到 `/works` 按账号、标签、爆款指数、起飞中筛选，打开作品详情查看指标、快照曲线，按需触发文案转写 / 爆款拆解 / 收藏 / 转灵感
4. **挖掘评论区需求**：在作品详情或 `/comments` 选择作品 →「采集评论」→「聚类与标注」；查看意图分布、需求清单、高赞神评，或基于原文引用提问；在 `/demands` 查看跨作品聚合的评论需求榜
5. **沉淀灵感与选题**：在 `/inspirations` 新建或从各页面转入灵感卡 → 勾选灵感卡转选题 → 在选题看板中流转状态（待评估 → 已排期 → 脚本中 → 已发布 → 已复盘）；配置 LLM 后可在选题卡内生成 AI 脚本大纲
6. **排期与发布回流**：在 `/calendar` 查看月 / 周排期并改期；站外发布后，在选题卡选择关联的「我的作品」并标记已发布
7. **自有账号复盘**：在 `/me` 绑定当前「我的账号」，查看对标分位、T+3/T+7 复盘计划与超预期判定；发布后可按 2h / 24h / 72h / 7d 补充快照
8. **周报与复盘沉淀**：在 `/reports` 生成 / 查看周报，配置 Webhook 后推送到飞书 / 企业微信；在 `/jobs` 与 `/settings` 查看采集任务与系统健康状态

### 新机器从零部署后的检查清单

- [ ] `docker compose ps` 中 postgres / api / web 为 `healthy`，worker 为 `running`
- [ ] 浏览器打开 `http://127.0.0.1:3000`，侧栏「今日概览」可加载，右上角显示「API 正常」
- [ ] 打开 `/settings`，API 与数据库均显示正常
- [ ] 需要真实采集时：`/accounts` 添加测试账号，`/jobs` 能看到同步任务成功完成
- [ ] 需要 AI 时：`.env` 填写 `LLM_API_KEY` 并重启 api / worker，作品详情或评论问答不再提示未配置

## 浏览器插件

`extension/` 是一个 Chrome MV3 扩展，用于把抖音 / 快手 / 小红书网页上的作品或评论一键收进灵感库（只做本地灵感采集，不做自动发布或互动）。

安装与使用：

1. 打开 Chrome / Edge 扩展管理页（`chrome://extensions` 或 `edge://extensions`），开启「开发者模式」
2. 点击「加载已解压的扩展程序」，选择本仓库的 `extension/` 目录
3. 打开支持的平台作品页 / 评论区页面，点击扩展图标；确认或修改标题、摘要、类型与标签后提交
4. 数据默认提交到 `http://127.0.0.1:8100/api/plugin/ingest`（可在插件弹窗修改 API 地址）；同一页面重复提交会自动去重，已入库灵感可在 `/inspirations` 查看

## 常用运维

### 数据库与迁移

```bash
# 查看已应用迁移
docker exec tracklens-api python -m app.migrate status
```

数据库迁移由 `api` 容器启动时自动执行；新增迁移文件放在 `app/migrations/NNN_name.sql`，已应用文件不要修改。

### 备份与恢复

```bash
# 全量备份（输出到 backups/tracklens-YYYYMMDD-HHMMSS/，短暂暂停 api/worker 保证一致性）
bash scripts/backup.sh

# 恢复到演练库并校验
bash scripts/restore.sh backups/tracklens-YYYYMMDD-HHMMSS --db tracklens_restore_test --force

# 仅校验备份（不恢复）
bash scripts/restore.sh backups/tracklens-YYYYMMDD-HHMMSS --verify-only
```

备份只包含 PostgreSQL 业务表与配置，**不包含** `.env`、采集器 Cookie / API Key、LLM Key 与本地模型缓存；换机后需重新配置这些环境变量并部署采集器。详细说明见 [运行手册](docs/runbook.md)。

### 常见问题

| 现象 | 可能原因 | 处理 |
|---|---|---|
| 首次打开所有页面都是空态 | 新库还没有数据 | 通过 `/jobs?tab=import` 导入 CSV/XLSX，或配置采集器添加账号 |
| 添加账号 / 采集任务失败，账号显示 `login_required` | 未配置采集器、Cookie 失效或上游风控 | 检查 `.env` 的 `COLLECTOR_*`、采集器控制台登录态；恢复后在账号池点击「已重新登录，恢复采集」；调大采集间隔 |
| AI 功能提示 `LLM_NOT_CONFIGURED` / 问答失败 | 未配置 `LLM_API_KEY` | 在 `.env` 填写 Key 和模型后 `docker compose up -d --force-recreate api worker` |
| 转写失败并提示安装依赖 | 未开启 `INSTALL_ANALYSIS` | 设置 `INSTALL_ANALYSIS=1` 后重建 api / worker；国内网络可设置 `HF_ENDPOINT=https://hf-mirror.com` |
| 评论显示「二级回复缺口」 | 上游二级回复端点风控降级 | 预期降级行为，主评论已正常采集；端点恢复后可点击「补采二级回复」 |
| 页面右上角「API 不可用」/ 容器起不来 | 端口冲突、Docker 未启动或迁移失败 | 确认已停止 W1 验证栈；`docker compose ps` 与 `docker logs tracklens-api` 排查；详见 [运行手册 §7](docs/runbook.md) |

## 开发与测试

### 本地开发

- 前端：`web/`（Next.js 15 + React 19 + TypeScript + Tailwind CSS）

```bash
cd web
npm ci
npm run dev            # 本地开发（默认 3000，需 API 在 8100）
npm run build          # 生产构建 + 类型检查
```

- 后端：`app/`（FastAPI + PostgreSQL + pgvector），依赖见 `app/requirements.txt`

```bash
# 推荐在仓库根目录使用虚拟环境；pytest 需要本机 PostgreSQL 测试库 tracklens_test（默认 127.0.0.1:5433）
.venv\Scripts\python.exe -m pytest -q        # Windows
# 或
python -m pytest -q                          # macOS / Linux
```

- 端到端冒烟：`e2e/smoke.mjs`（`playwright-core` 驱动本机 Edge，覆盖核心旅程）

```bash
cd e2e
npm install
node smoke.mjs
# 可选环境变量：APP_URL / API_URL / EDGE_PATH / SMOKE_WORK_ID / SMOKE_MY_WORK_ID
```

### 规格驱动开发（OpenSpec）

项目使用 [OpenSpec](https://github.com/Fission-AI/OpenSpec)（`spec-driven` schema）管理需求、规格与任务；P0 与 P1 的 change 均已归档 / 完成：

```bash
npm install -g @fission-ai/openspec@latest
openspec list
openspec show product-foundations --json
```

- P0 归档：`openspec/changes/archive/2026-12-28-tracklens-product/`，9 个 capability 规格位于 `openspec/specs/`
- P1 迭代：`openspec/changes/tracklens-p1/`（F1–F8 全部完成）
- 开发流程与约定见 [SDD 工作流说明](docs/SDD-工作流说明.md)

## 文档地图

| 文档 | 内容 |
|---|---|
| [PRD v0.2](docs/PRD-v0.2-灵感罗盘-同赛道创作情报工作台.md) | 范围冻结版：定位、P0 模块、指标口径、采集方案 |
| [W1 技术方案](docs/W1-技术方案-采集源验证与数据模型.md) | 采集器验证、数据模型与验收阈值 |
| [采集器部署与登录态](docs/collector-setup.md) | 自托管采集器部署、API Key、Cookie 导入、UA 漂移与限流注意 |
| [运行手册 Runbook](docs/runbook.md) | 启停 / 升级 / 配置 / 备份恢复 / 导出 / 故障排查 / 验收 |
| [P0 Proposal](openspec/changes/archive/2026-12-28-tracklens-product/proposal.md) | P0 范围、9 个能力与边界 |
| [P0 Design](openspec/changes/archive/2026-12-28-tracklens-product/design.md) | 架构、目录、端口、迁移、Adapter、AI 流水线与测试策略 |
| [P0 Tasks](openspec/changes/archive/2026-12-28-tracklens-product/tasks.md) | T0–T9 任务与验收记录 |
| [P0 规格](openspec/specs/) | 9 个 capability 的行为契约（Requirement + Scenario） |
| [P1 Proposal](openspec/changes/tracklens-p1/proposal.md) | P1 迭代 8 项功能范围与设计 |
| [P1 Tasks](openspec/changes/tracklens-p1/tasks.md) | P1-F1…F8 任务与验证记录 |
| [P1 下一迭代提案](docs/P1-下一迭代提案.md) | 遗留项（7 天自用观察期、二级回复复测、真实 LLM / Whisper 评估）与后续候选 |
| [7 天自用记录](docs/progress/self-use-log.md) | 真实自用节奏下的每日记录与周度指标 |
| [进度日志](docs/progress/) | 2026-12-27 / 2026-12-28 开发与验收记录 |
| [SDD 工作流说明](docs/SDD-工作流说明.md) | OpenSpec 驱动的分层开发规则 |

## 目录结构

```text
app/          FastAPI 后端（账号、作品、评论、需求、周报、指标、任务调度、迁移等）
web/          Next.js 前端工作台（今日概览、账号池、榜单、作品库、评论洞察、需求榜、灵感选题、日历、周报、我的账号、采集任务、设置）
extension/    Chrome MV3 浏览器插件（抖音 / 快手 / 小红书一键入库灵感）
e2e/          端到端冒烟脚本（Playwright-core 驱动本机 Edge）
scripts/      备份 / 恢复脚本与自用指标只读复算脚本
docs/         需求、方案、运行手册、调研与进度记录；页面截图位于 docs/assets/readme/
openspec/     OpenSpec 规格（specs/）与归档 / 迭代 change
w1/           W1 采集器验证期资产（DDL、验证 Compose、探测脚本）
backups/      本地备份产物（已 .gitignore，不入库）
```

## 许可与声明

- 代码以 [MIT License](LICENSE) 开源。
- 本项目与抖音及其关联公司无关，不提供任何官方数据接口；采集能力依赖使用者自行部署的第三方开源组件与本人登录态，仅用于公开信息的个人研究与创作辅助。
- 使用本项目采集或处理数据时，请自行遵守平台规则与当地法律法规；请勿用于批量骚扰、隐私采集、数据转售或其他不当用途。
- 本项目不做自动发布、自动私信互动或账号群控；所有对外发布与账号操作由使用者在平台官方渠道自行完成。