# 采集器部署与登录态配置（候选 A：Douyin_TikTok_Download_API v5）

> 对应任务：T1-F1（部署与能力实测）、T1-F4（频控与身份）。  
> 本文只描述「自托管采集器」这一外部组件的部署与配置；采集器**不是**本仓库的一部分，凭据与 Cookie 只留本机，不入库。

## 1. 它是什么

- 项目：`Evil0ctal/Douyin_TikTok_Download_API`（v5.2.1，Apache-2.0），提供自托管 REST API（OpenAPI）、MCP 与控制台，内置抖音/TikTok 的 TLS 指纹模拟与签名（a_bogus / X-Bogus 等）。
- 本产品只使用其抖音公开数据接口：账号资料、主页作品、作品详情、评论（主评论）、热榜；二级回复端点目前有平台风控问题（见 §6）。
- 产品侧通过 `COLLECTOR_BASE_URL` 与 `COLLECTOR_API_KEY` 访问它；采集器默认只监听 `http://127.0.0.1:8000`。

## 2. 部署（Docker Compose）

```bash
git clone https://github.com/Evil0ctal/Douyin_TikTok_Download_API.git dtk
cd dtk

# 生成随机密钥（第三方采集器自身需要的 Postgres/Redis 密码与主密钥）
POSTGRES_PASSWORD=$(openssl rand -hex 24)
REDIS_PASSWORD=$(openssl rand -hex 24)
cat > .env <<EOF
DTK_SECRET_KEY=$(openssl rand -base64 48)
POSTGRES_PASSWORD=${POSTGRES_PASSWORD}
REDIS_PASSWORD=${REDIS_PASSWORD}
DTK_DATABASE_URL=postgresql+asyncpg://dtk:${POSTGRES_PASSWORD}@postgres:5432/dtk
DTK_REDIS_URL=redis://:${REDIS_PASSWORD}@redis:6379/0
EOF

docker compose -p dtk -f docker/compose.yml up -d
docker compose -p dtk -f docker/compose.yml logs api   # 打印首次初始化（setup）令牌
```

- 说明：compose 会启动 PostgreSQL（TimescaleDB，PG17）、Redis 8、一次性 migrate、api（8000）、worker。数据卷由采集器自身管理，不暴露额外宿主端口（8000 仅绑定 `127.0.0.1`）。
- 本机网络提示（2026-12 实测，仅作排障参考）：
  - Docker Hub 直连不可达时，可走国内镜像源拉取 `evil0ctal/douyin_tiktok_download_api:latest` 与 `timescale/timescaledb-ha:pg17` 后重新 `docker tag` 为上游 compose 使用的名字；`redis:8-alpine` 一般可直拉。
  - 如需构建可选 `browser` profile（访客身份自动铸造），`Dockerfile.browser` 会安装 CloakBrowser 并下载 Chromium；国内网络可能被拒（`cloakbrowser.dev` / GitHub Releases），此时使用「手动导入 Cookie」模式即可（默认不需要 browser profile）。

## 3. 初始化管理员与 API Key

1. 打开 `http://127.0.0.1:8000`，使用 api 日志打印的 setup 令牌创建第一个管理员（或 `POST /api/v1/setup/init`，body：`{token, username, password}`）。
2. 登录控制台（`POST /api/v1/auth/login`，body：`{username, password}`）。
3. 创建 API Key：控制台设置页或 `POST /api/v1/admin/api-keys`，body：`{"name": "tracklens", "scopes": ["douyin:read"]}`；Key 只显示一次。
4. 将以下两项填入产品仓库的 `.env`（不入库）：

```dotenv
COLLECTOR_BASE_URL=http://host.docker.internal:8000
COLLECTOR_API_KEY=dtk_xxxxxxxxxxxxxxxx
```

> 管理员口令与 API Key 属于凭据，建议按密码管理器/本机加密文件保存，不要贴到聊天或提交到仓库。

## 4. 登录态（身份池）配置

采集器所有抖音请求都需要「身份」（guest 或登录态）。无 `browser-rpc` 时身份只能手动导入：

1. 在已登录 `www.douyin.com` 的浏览器里打开开发者工具 → Network → 任一 `www.douyin.com` 请求 → 复制请求头 `Cookie:` 的整段值，以及同一次会话的 `User-Agent`。
2. 打开采集器控制台 `http://127.0.0.1:8000/identities` → 导入 Cookie：粘贴 Cookie 值、填同会话 `User-Agent`（语言/时区可选），确认登录态风险提示后保存（对应 API：`POST /api/v1/admin/identities/import`，body：`{platform:"douyin", cookies:"<整段 Cookie>", user_agent:"<同会话 UA>", language:"zh-CN", timezone:"Asia/Shanghai"}`）。
3. 导入成功后：
   - 控制台/导入接口默认可能把身份设为「仅点名使用」（`rotation_endpoints = []`）。当没有其他身份可用时，需要把它放回轮换：`POST /api/v1/admin/identities/{id}/rotation`，body `{"endpoints": null}`（或控制台身份抽屉 → 轮换 → 所有接口）。
   - **UA 主版本必须与采集器支持的 TLS 指纹档位接近**（当前 wreq 档位最高 Chrome 154；漂移 >4 个版本会被拒绝 `INVALID_PARAM {drift, profile, browser_major}`）。若你的浏览器版本较新（如 Chrome 159），导入时请把 `User-Agent` 中的主版本号改为采集器最高支持的版本（如 `Chrome/154.0.0.0`）再导入，并退休旧的失败身份（`DELETE /api/v1/admin/identities/{id}`）。
4. 安全与频率：
   - 登录态 Cookie 等同账号密码，优先使用**专用账号**；本机导入、本机使用，不转售不共享。
   - 请求间隔建议 ≥6 秒（实测快速连发会触发身份冷却）；遇到 `502 UPSTREAM_RISK_CONTROL` 时读取 `retry_after`（通常 60s）并暂停该身份，冷却结束前不要重试。
   - Cookie 过期前需重新导入；`sid_guard` 中包含过期时间，导入接口会返回 `expires_at`。

## 5. 验证部署是否可用

```bash
export COLLECTOR_API_KEY=$(cat /path/to/collector_api_key.txt)

# 热榜（同步等待最多 30 秒；不带 wait 会返回 202 + task_id）
curl -s -H "Authorization: Bearer $COLLECTOR_API_KEY" \
  "http://127.0.0.1:8000/api/v1/douyin/trending?wait=30" | head -c 300

# 能力探测脚本（3 个账号，6–10s 节流）
cd w1/scripts
COLLECTOR_BASE_URL=http://127.0.0.1:8000 python probe_collector.py \
  --config endpoints.json --accounts "sec_uid_1,sec_uid_2,sec_uid_3" \
  --sleep-min 6 --sleep-max 10 --out w1_probe_report.json
```

- 能力映射以 `app/collectors/endpoints.json` 为准（由 T1-F1 实测定稿）。
- 响应信封：`{success, data, error, meta}`；列表在 `data.items`；`wait` 最大值 30；同步超时返回 202 + `data.task_id`，结果查 `GET /api/v1/tasks/{task_id}`。

## 6. 已知限制（2026-12-27 T1-F1 实测）

- `GET /api/v1/douyin/video/comments/replies`（二级回复）：两次不同账号/作品均返回 `502 UPSTREAM_RISK_CONTROL`（`classification_rule: body.empty`）并冷却身份 60s；当前**不可用**（不代表主评论不可用，主评论 48–49 条/作品可采）。后续任务 `1.1.6` 将验证替代方案；在此之前产品不得声称已采集二级回复。
- 访客身份自动铸造依赖 `browser-rpc` 容器（CloakBrowser 需访问外网下载 Chromium），国内网络可能不可用；手动导入 Cookie 是默认可行路径。
- 无登录态身份时，任何请求都会先 202 再以 `IDENTITY_POOL_EXHAUSTED` 失败；先确认 `GET /api/v1/admin/identities/pool` 的 `usable > 0`。
