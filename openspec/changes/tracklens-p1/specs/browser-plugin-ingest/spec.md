# Spec Delta

## Purpose

定义浏览器插件一键入库能力：用户在任意网页（抖音/快手/小红书作品、评论、热榜条目）通过浏览器扩展把页面上下文一键转为灵感卡。

## ADDED Requirements

### Requirement: 页面上下文入库接口
系统 SHALL 提供 `POST /api/plugin/ingest`，接收 `{page_type, url, title, excerpt, insight_type?, author?, stats?, tags?}`，创建灵感卡（source_type='manual'、source_url=url、excerpt、tags 含「插件采集」及页面类型标签）并在 `plugin_meta` 中保留页面上下文；返回 `{inspiration, created, duplicate_of}`；同一规范化 URL + page_type 重复提交 MUST 幂等返回已有灵感卡（created=false）。

#### Scenario: 首次采集作品页
- **WHEN** 插件提交 `page_type='work'`、有效 url、标题与摘要
- **THEN** 返回 201、created=true，inspirations 新增一条 source_url 为该 url 且 tags 含「插件采集」的记录

#### Scenario: 重复采集去重
- **WHEN** 相同 url 与 page_type 再次提交
- **THEN** 返回 200、created=false，不新增记录

### Requirement: 入库校验
接口 MUST 校验 url 仅允许 http/https 且长度不超过 2048，excerpt 与 title 长度上限 2000，page_type 仅允许 `work|comment|hot_item|hot_word|profile|other`，校验失败 MUST 返回 422。

#### Scenario: 非法 URL
- **WHEN** 提交 `url='javascript:alert(1)'`
- **THEN** 返回 422，不创建记录

### Requirement: 扩展来源跨域访问
API 的 CORS 配置 SHALL 允许 `chrome-extension://` 与 `moz-extension://` 来源调用 `/api/plugin/*`，且不放开凭据。

#### Scenario: 扩展预检请求
- **WHEN** 浏览器携带 `Origin: chrome-extension://abcdef` 发起预检
- **THEN** 响应包含 `Access-Control-Allow-Origin: chrome-extension://abcdef`

### Requirement: Chrome MV3 扩展清单
仓库 SHALL 交付 `extension/` 目录下的 Chrome Manifest V3 扩展：manifest.json、弹窗（popup.html/popup.js/popup.css）、service worker（background.js）与内容提取脚本（content.js），可配置 API 地址（默认 `http://127.0.0.1:8100`），在抖音/快手/小红书页面一键读取标题、摘要、作者、互动数据并提交入库。

#### Scenario: 扩展文件完整
- **WHEN** 检查 extension 目录
- **THEN** manifest.json 为合法 JSON、manifest_version=3，且引用的脚本与页面文件均存在