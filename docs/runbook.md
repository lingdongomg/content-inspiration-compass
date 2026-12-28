# TrackLens 运行手册（Runbook）

> 面向：本机使用者（自用运营）与维护者（二次开发/排查）。配合根 [README](../README.md)、[采集器部署说明](collector-setup.md)、[W1 技术方案](W1-技术方案-采集源验证与数据模型.md) 阅读。

## 1. 快速启动 / 停止 / 状态

```bash
# 启动（首次会构建 api/worker/web 镜像；postgres 自动初始化并应用 app/migrations；无 Redis 服务）
docker compose up -d --build

# 冒烟确认：4 个容器（postgres/api/web healthy + worker running）+ API 健康检查
docker compose ps
curl http://127.0.0.1:8100/api/health     # {"status":"ok",...}

# 停止 / 重启（保留数据卷 pgdata）
docker compose stop
docker compose restart api worker web

# 查看日志
docker logs -f tracklens-api
docker logs -f tracklens-worker
```

- 端口约定（全部只绑定 `127.0.0.1`）：Web `3000`、API `8100`、PostgreSQL `5433`；采集器（外部）`host.docker.internal:8000`。P1-9 已从产品栈彻底摘除 Redis（任务队列/调度/LLM 预算/向量均在 PostgreSQL 内，`/api/health` 只检查数据库）。
- **端口冲突**：W1 验证栈（`w1/compose`）与产品栈端口相同，**不要同时启动**；先 `cd w1/compose && docker compose down` 再启动产品栈。修改 `.env` 中 `POSTGRES_PORT / API_PORT / WEB_PORT` 可改端口（注意同步 `NEXT_PUBLIC_API_BASE_URL` 与 CORS）。
- 数据库迁移：api 容器启动时自动执行 `python -m app.migrate`；手动查看状态 `docker exec tracklens-api python -m app.migrate status`；新增迁移文件放 `app/migrations/NNN_name.sql`，切勿修改已应用文件。

## 2. 配置项（`.env`）

| 配置 | 默认 | 说明 |
|---|---|---|
| `COLLECTOR_BASE_URL` / `COLLECTOR_API_KEY` | `http://host.docker.internal:8000` / 空 | 采集器地址与 API Key（只在 `.env`，不入库）；未配置时账号建档/采集会失败，其余模块可用 |
| `COLLECTOR_MIN_INTERVAL_SEC` / `MAX` / `BURST_CAPACITY` / `REFILL_PER_SEC` | 2 / 8 / 3 / 0.25 | 频控（真实登录态建议 6–10s 间隔） |
| `LLM_API_BASE` / `LLM_API_KEY` / `LLM_MODEL` | `https://api.deepseek.com` / 空 / `deepseek-chat` | OpenAI 兼容接口；留空则 AI 功能（拆解/簇标注/问答）返回 `LLM_NOT_CONFIGURED`，其余可用 |
| `LLM_DAILY_TOKEN_LIMIT` | 空（回落 `app_settings`，种子 1,000,000） | 每日 token 预算；env > `app_settings.llm.daily_token_limit` > 默认；用尽返回 429 `LLM_BUDGET_EXCEEDED` |
| `LLM_TIMEOUT_SEC` | 60 | 单次 LLM 调用超时 |
| `REPORT_FEISHU_WEBHOOK` / `REPORT_WECOM_WEBHOOK` | 空 | 周报推送的飞书 / 企业微信群机器人 Webhook；留空时对应渠道 `skipped`，不影响周报生成与查看 |
| `INSTALL_ANALYSIS` | 0 | 设为 `1` 重建 api/worker 镜像安装 faster-whisper（约 120MB 依赖）；见 §7 |
| `TRANSCRIPT_MODEL` / `DEVICE` / `COMPUTE_TYPE` / `MAX_MEDIA_MB` | small / cpu / int8 / 200 | 本地 Whisper 转写；`HF_ENDPOINT` 可设 `https://hf-mirror.com` |
| `COMMENT_MAIN_LIMIT` / `REPLY_LIMIT` / `REPLIES_ENABLED` | 100 / 20 / true | 评论采集上限；回复端点不可用时自动降级并标注缺口 |
| `COMMENT_HIGH_LIKE_THRESHOLD` / `DAILY_QUOTA` / `CLUSTER_MAX_K` | 50 / 30 / 6 | 高赞阈值（语义簇标注）/自动入队日配额/聚类最大簇数 |
| `COMMENT_TOP_RATIO` / `COMMENT_QA_TOP_N` / `COMMENT_QA_SIMILAR_N` | 0.05 / 30 / 8 | 神评比例阈值（评论赞 ≥ 作品赞×5%）/问答上下文高赞条数/相似召回条数 |
| `METRICS_*` | 见 `.env.example` | 指标池窗口/最小样本/爆款/起飞阈值；改口径请同时提升 `METRICS_VERSION` 并在作品/指标页重算 |
| `LOG_LEVEL` / `CORS_ORIGINS` | INFO / `http://127.0.0.1:3000,http://localhost:3000` | 日志级别与跨域来源 |

> `DATABASE_URL` 由 `docker-compose.yml` 依据 `POSTGRES_*` 拼装注入容器，一般无需手改；运行时不再需要 `REDIS_URL`（P1-9）。密钥只写在本机 `.env`（已 `.gitignore`），不要提交、不要粘贴到群聊或工单。

## 3. 升级与重建

```bash
git pull                                   # 或本地修改代码
docker compose build api worker web        # 依赖变更（requirements*.txt / package*.json）时重新构建
docker compose up -d api worker web        # 启动时自动执行新增迁移
curl http://127.0.0.1:8100/api/health
```

- 仅改后端 Python：`docker compose up -d --build api worker`（约 20–60 秒，pip 层缓存命中则更快）。
- 仅改前端：`docker compose up -d --build web`（web 构建执行 `npm ci` + `next build`，含 TypeScript 检查）。
- 开启本地 Whisper：`.env` 设 `INSTALL_ANALYSIS=1` → `docker compose build api worker && docker compose up -d api worker`；首次转写会从 Hugging Face 下载 `small` 模型（约 460MB；国内可设 `HF_ENDPOINT=https://hf-mirror.com`）。
- 升级后如指标口径变化：到 `/works` 或任务中心手动触发「全量指标重算」（`POST /api/metrics/recompute` 或任务中心触发 `metrics_recompute`）。

## 4. 日常运维（任务、配额、数据）

- **任务中心 `/jobs`**：状态汇总（排队中/运行中/已成功/失败/已耗尽）、按类型/目标筛选、3 秒轮询（可关）、展开「尝试记录」看每次 HTTP/耗时/错误；支持对 failed/dead **重试**（新建尝试任务，原任务保留）与对 queued **取消**；顶部可手动触发 13 类能力（账号同步/作品发现/详情/快照/指标/热转写/拆解/热榜/补采/热词/重算）。
- **数据导入 `/jobs?tab=import`**：账号 / 作品 / 评论 CSV/XLSX 模板下载与上传（整批校验，任一行错误整批拒绝并列出行号）；我的作品导入在 `/me` 顶部（14 列模板）。
- **定时任务（worker 内 APScheduler，Asia/Shanghai）**：热榜每 30 分钟；补采每小时第 5 分；账号同步 02:05/14:05；账号快照 03:10；作品发现 00:15/06:15/12:15/18:15；作品快照每 15 分钟（近 7 天到期作品）；分组重算 00:25/06:25/12:25/18:25；全量指标重算 03:40；热词每周一 01:30。
- **每日 LLM 预算**：当前用量可从 `llm_usage` 查询（`/api/health` 不含）；超限时拆解/簇标注降级规则、问答返回 429。调整：改 `.env` `LLM_DAILY_TOKEN_LIMIT` 后重启 api/worker，或更新 `app_settings` 表 `llm.daily_token_limit`。
- **评论聚类/需求**：在作品详情或 `/comments` 手动触发「聚类与标注」（`comment_cluster` 任务）；未配置 LLM 时自动规则标注（界面标「规则标注」）；改高赞阈值/簇上限后重跑即可。
- **我的账号复盘**：`/me` 设为我的账号（role=me 单选）→ 导入/手动维护我的作品 → 对标分位与口径说明 → 录入 2h/24h/72h/7d 快照查看超预期判定 → 归因标签 → 内嵌评论回流（复用评论洞察组件，手动触发采集不受 BI 条件限制）。

## 5. 备份与恢复

```bash
# 全量备份（默认输出 backups/tracklens-YYYYMMDD-HHMMSS/；短暂暂停 api/worker 保证一致，结束自动恢复）
bash scripts/backup.sh
# 恢复到演练库（空库/覆盖重建均由 --force 控制；目标库已存在且有表时必须显式 --force）
bash scripts/restore.sh backups/tracklens-YYYYMMDD-HHMMSS --db tracklens_restore_test --force
# 仅校验（不恢复）：核对 sha256、逐表行数、抽样数据
bash scripts/restore.sh backups/tracklens-YYYYMMDD-HHMMSS --db tracklens_restore_test --verify-only
# 演练库确认无误后清理
docker exec tracklens-postgres psql -U tracklens -d postgres -c 'DROP DATABASE tracklens_restore_test WITH (FORCE)'
```

- 备份产物：`db.dump`（pg_dump custom 格式）、`metadata.json`（时间、迁移版本、表数、总行数、dump sha256、排除项）、`table_counts.txt`、`samples.txt`。
- 范围：仅 PostgreSQL 业务表与配置；**不包含** `.env`、API Key、Cookie、采集器登录态、本地媒体缓存。`backups/` 已在 `.gitignore`，请自行妥善保管备份目录（内含全量业务数据，勿上传公共仓库）。
- 恢复到主库：`bash scripts/restore.sh <备份目录> --force`（会 DROP 并重建 `tracklens`，操作前请确认已停写或已有最新备份）。
- 备份内 **不重建** 采集器 Cookie/LLM Key：换机恢复后需重新在 `.env` 填写并部署采集器。

## 6. 导出（所有列表支持导出）

| 列表 | 接口 | 格式 |
|---|---|---|
| 账号池 | `GET /api/accounts/export`（沿用 role/status/size/tags/groups/q/sort） | CSV / XLSX |
| 作品库 | `GET /api/works/export`（沿用全部列表筛选与排序） | CSV / XLSX |
| 评论 | `GET /api/works/{id}/comments/export`（沿用筛选；`mask=true` 脱敏） | CSV / XLSX |
| 灵感库 | `GET /api/inspirations/export` | CSV / XLSX |
| 选题卡 | `GET /api/topics/export` | CSV / XLSX |
| 我的作品 | `GET /api/me/works/export` | CSV / XLSX |
| 平台热榜 | `GET /api/hot-boards/export` | CSV / XLSX |
| 赛道热词 | `GET /api/hot-words/export` | CSV / XLSX |
| 自建榜 | `GET /api/trend-boards/{board_type}/export` | CSV / XLSX |

响应头带 `X-Export-Rows`；页面上的「导出 CSV / 导出 Excel / 脱敏 CSV」按钮自动沿用当前筛选。导出上限 5000 行。

## 7. 故障排查（4 类高频问题）

| 现象 | 可能原因 | 排查 | 处理 |
|---|---|---|---|
| **1. 采集失败 / 账号变 `login_required` / 返回验证码或 `UPSTREAM_RISK_CONTROL`** | 采集器 Cookie 失效、UA 与登录身份不一致、请求过密触发风控（常见 403/502 或验证码页） | `docker logs tracklens-worker` 看错误码；`/accounts` 账号状态 chip；`/jobs` 最近错误与 attempts；采集器控制台日志 | 在采集器控制台（默认 `http://127.0.0.1:8000`）重新导入登录态 Cookie；到账号池点「已重新登录，恢复采集」（`POST /api/accounts/{id}/resume`）；调大 `COLLECTOR_MIN/MAX_INTERVAL_SEC`（建议 6–10s）并降低并发；等待冷却后重试；评论二级回复端点已知 502 时会自动降级为主评论+缺口标注，属预期行为 |
| **2. AI 功能报 `LLM_NOT_CONFIGURED` / 429 `LLM_BUDGET_EXCEEDED` / 502 `LLM_CALL_FAILED`** | 未配置 `LLM_API_KEY`；当日 token 预算用尽；Key 余额不足/模型名错误/网络超时 | 页面错误信封含 code；检查 `.env` 的 `LLM_API_KEY/LLM_API_BASE/LLM_MODEL`；查询 `SELECT sum(prompt_tokens+completion_tokens) FROM llm_usage WHERE usage_date=(now() AT TIME ZONE 'Asia/Shanghai')::date;`；查看 `llm_usage status='error'` 的 error 列 | 在 `.env` 填/更换 Key 后 `docker compose up -d --force-recreate api worker`；提高 `LLM_DAILY_TOKEN_LIMIT` 或次日重试；拆分/缩短作品文案或调大 `LLM_TIMEOUT_SEC`；未配置 Key 时拆解/簇标注自动降级规则、评论聚类与需求清单仍可用（问答需 LLM） |
| **3. 转写失败 / worker 卡慢 / 内存不足（Whisper）** | 镜像未安装 faster-whisper（`INSTALL_ANALYSIS=0`，错误信息会提示）；首次模型下载慢或失败；`medium` 模型内存占用高；视频过大或图文无视频流 | 作品详情转写状态与 `works.transcript_error`；`docker logs tracklens-worker`；`docker stats tracklens-worker`；确认 `TRANSCRIPT_MODEL` | 设 `INSTALL_ANALYSIS=1` 重建 api/worker；国内设 `HF_ENDPOINT=https://hf-mirror.com`；默认用 `small + cpu + int8`（内存紧张勿用 `medium`），必要时换 `base`；图文/无 `media_url` 无法转写属预期失败，可忽略；监控 `TRANSCRIPT_MAX_MEDIA_MB` |
| **4. 端口占用 / 容器起不来 / 页面连不上 API** | W1 栈或本机其它服务占用 3000/8100/5433；Docker 未启动；迁移失败；web 构建期 `NEXT_PUBLIC_API_BASE_URL` 配置错误 | `docker compose ps` 是否 healthy；`docker logs tracklens-api` 看迁移报错；`netstat -ano \| findstr :3000`；浏览器控制台请求地址 | 先停 W1 栈（`cd w1/compose && docker compose down`）或修改 `.env` 端口并同步 `NEXT_PUBLIC_API_BASE_URL`/`CORS_ORIGINS`，再 `docker compose up -d --build web`；迁移失败时修复 SQL 后重跑 `docker exec tracklens-api python -m app.migrate`（已应用文件不可改）；清空损坏数据卷需谨慎（`docker compose down -v` 会删除全部本地数据，先备份） |

**其它排障入口**：`GET /api/health`（仅数据库状态与延迟；Redis 已摘除）；`/jobs` 任务中心（失败原因、尝试记录、重试/取消）；`/me` 我的作品判定 `hint`（历史样本不足等）；`logs` 中 `request_id` 可与页面错误提示中的 `request_id` 对齐（日志已脱敏 Cookie/Authorization/Key）。

## 8. 验收与自用

```bash
# T9-F1 端到端冒烟（Playwright-core 驱动本机 Edge；默认连 127.0.0.1:3000/8100）
cd e2e && npm install && node smoke.mjs
# 可选环境变量：APP_URL / API_URL / EDGE_PATH / SMOKE_WORK_ID / SMOKE_MY_WORK_ID
```

- 产物：`docs/research/assets/T9-smoke/01…13-*.png` 与 `report.json`（每步结果/耗时/页面错误）；失败时自动截屏 `FAILED-n.png`。
- 7 天自用记录：`docs/progress/self-use-log.md`（逐日旅程与 PRD §11 周度指标口径）；指标可用 `.venv/Scripts/python scripts/self_use_metrics.py` 只读复算（默认连 `127.0.0.1:5433/tracklens`，可用 `DATABASE_URL` 覆盖）；完成后勾选 `9.1.5`。
- 账号链接解析：主页链接/ID 同步建档；短链或分享口令返回 `202 {"status":"resolving","resolve_id","job_id"}` 由 worker 异步解析，轮询 `GET /api/accounts/resolves/{resolve_id}`。
- 二级回复补采：`POST /api/works/{work_id}/comments/replies/sync`（仅补采回复，不重拉主评论）；端点仍不可用时保持 `replies_gap=true` 并记录 `replies_sync_error`。
- 后端测试：`.venv/Scripts/python -m pytest -q`（需本机 PostgreSQL 测试库 `tracklens_test`，默认 `127.0.0.1:5433`，由 conftest 自动重建并迁移）。

## 9. 扩展指引（维护者）

- **采集器能力**：`app/collectors/`（`endpoints.json` 配置能力路由；`DouyinAPIBackend` / `TikTokDownloaderBackend` / `MockBackend`）；新增能力先加 `CAP_*` 常量与 DTO，再在业务层引用。
- **本地 embedding 替换**：`app/comments/embeddings.py::Embedder` 协议，默认 `HashingEmbedder`（1024 维 char n-gram 哈希，零依赖）；替换为 bge 等模型时需保证输出维度 1024 或同步迁移 `comments.embedding vector(1024)` 列与重建嵌入缓存（清空 `comments.embedding/embedded_at` 后重跑聚类）。
- **默认降级行为**：无 LLM Key → 拆解任务 failed（原因 `llm_not_configured`）、簇标注降级规则、问答 503；无 faster-whisper → 转写 failed 并记录安装提示；评论二级回复不可用 → 主评论 + `replies_gap=true` 标注。
- **数据模型**：`app/migrations/001…016`（25 基线表 + 关键词订阅、T5 分析列、T6 评论洞察、T5/T7/T8 扩展列）；新增迁移只追加不改旧文件。
