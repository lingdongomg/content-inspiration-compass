# Spec Delta

## Purpose

定义周报与推送能力：每周汇总热词、起飞榜、评论需求、选题进展与关键词命中，并支持飞书/企业微信 Webhook 推送。

## ADDED Requirements

### Requirement: 周报生成与持久化
系统 SHALL 提供 `POST /api/reports/weekly/generate`（body `week_start?` 为任意日期，自动归一化到所在周周一；缺省为上周），生成并 upsert 该周周报；`GET /api/reports/weekly` 列出周报（按周倒序），`GET /api/reports/weekly/{week_start}` 获取详情（不存在 404）。周报 payload MUST 包含五段：`hot_words`（本周热词 Top 10，含新词标记）、`rising_works`（起飞榜 Top 10）、`demands`（需求聚合 Top 10）、`topics`（本周新增/已发布数量、状态分布、本周发布关联作品）、`keyword_hits`（本周关键词命中计数 Top 10）；`summary` 为可直接推送的纯文本摘要。

#### Scenario: 生成指定周周报
- **WHEN** 指定 week_start=2026-12-21（周一）
- **THEN** 生成 week_start=2026-12-21、week_end=2026-12-27 的周报并持久化；重复生成幂等更新同一行

#### Scenario: 缺省生成上周
- **WHEN** 不传 week_start 且当前为 2026-12-28 周一
- **THEN** 生成 2026-12-21 至 2026-12-27 的周报

### Requirement: 飞书与企业微信推送
系统 SHALL 提供 `POST /api/reports/weekly/{week_start}/push`（body `channels?: ["feishu","wecom"]`，缺省两者），从环境变量 `REPORT_FEISHU_WEBHOOK` / `REPORT_WECOM_WEBHOOK` 读取 Webhook 地址并发送；飞书使用 text 消息体、企业微信使用 markdown 消息体；未配置 Webhook 的渠道返回 `skipped`、成功返回 `sent`、HTTP/网络失败返回 `failed`（含脱敏原因）且不影响其他渠道；每次推送结果合并写入 `deliveries`。

#### Scenario: 仅配置飞书
- **WHEN** 仅设置 REPORT_FEISHU_WEBHOOK 且调用推送
- **THEN** 返回 feishu=sent、wecom=skipped，不因未配置渠道报错

#### Scenario: Webhook 返回错误
- **WHEN** 飞书 Webhook 返回 HTTP 500
- **THEN** 该渠道返回 failed 并记录原因，接口整体仍返回 200 与各渠道结果

### Requirement: 周报定时生成与推送
任务队列 SHALL 支持 `weekly_report` 任务类型，调度器每周一 08:30（Asia/Shanghai）入队生成上周周报，并在配置了 Webhook 时自动推送；重复入队 MUST 幂等（按周去重）。

#### Scenario: 周一自动生成
- **WHEN** 调度器 tick 时间到达周一 08:30
- **THEN** 入队一条 `weekly_report` 任务（去重键含周起始日），执行后生成周报并按配置推送