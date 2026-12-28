# Spec Delta

## Purpose

定义跨作品/赛道级评论需求聚合能力：把单作品 `comment_demands` 聚合为赛道需求榜与需求趋势。

## ADDED Requirements

### Requirement: 赛道需求聚合榜
系统 SHALL 提供 `GET /api/demands/aggregate`（参数 `track_id?`、`days?=30`（1–180）、`limit?=20`（1–100）），读取窗口内 `comment_demands`，按 `demand_type` 与文本相似度（字符二元组 Jaccard ≥0.45 或互为子串）簇化为需求条目；每条 MUST 包含：`label`（簇内提及数最高原句）、`demand_type`、`demand_type_label`、`mention_count`、`work_count`、`works`（Top 5 作品摘要）、`sample_comment_ids`（Top 5 样本评论）、`weekly_trend`（近 8 周提及数分桶）；结果按 `mention_count DESC, work_count DESC, label ASC` 排序；无数据时返回空 `clusters` 与 `totals=0`。

#### Scenario: 相似需求合并
- **WHEN** 作品 A 与作品 B 的评论需求分别为「求详细装修预算表」「求一份装修预算表」且同属 `resources`
- **THEN** 聚合结果合并为一条簇，mention_count=2、work_count=2，标签取提及数更高的原句

#### Scenario: 按赛道隔离
- **WHEN** 传入 `track_id=T1`
- **THEN** 仅聚合该赛道账号下作品的评论需求；其他赛道的需求不出现在结果中

### Requirement: 需求趋势
系统 SHALL 提供 `GET /api/demands/trend`（`track_id?`、`weeks?=8`（1–26）），返回按 ISO 周（Asia/Shanghai）分桶的需求总数与按 8 类意图计数，按周升序。

#### Scenario: 周趋势分桶
- **WHEN** 近 2 周分别有 2 条与 3 条需求
- **THEN** trend 返回两个周桶，计数分别为 2 与 3

### Requirement: 聚合需求转灵感卡
聚合结果中的簇 SHALL 可一键转为灵感卡（`POST /api/demands/clusters/to-inspiration`，body 含代表性 `comment_id` 或 `demand_text`），复用评论来源灵感创建链路，source_type='comment'，并在 excerpt 中记录需求原文。

#### Scenario: 需求榜转灵感
- **WHEN** 用户对需求簇点击「转灵感」
- **THEN** 返回新建/复用的灵感卡，source_type='comment'，excerpt 为需求原文