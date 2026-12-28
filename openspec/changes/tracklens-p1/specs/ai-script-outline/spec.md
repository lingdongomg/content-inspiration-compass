# Spec Delta

## Purpose

定义选题卡 AI 脚本大纲能力：基于选题卡与其来源灵感/参考作品生成口播脚本草稿，受 LLM 预算守卫，支持人工编辑与确认覆盖。

## ADDED Requirements

### Requirement: 脚本大纲生成
系统 SHALL 提供 `POST /api/topics/{topic_id}/script/generate`，接收可选 `{requirements?, duration_sec?}`（requirements ≤2000 字，duration_sec 15–600），调用受 `llm_usage` 预算守卫的 LLM（purpose=`topic_script`，Prompt 版本 `topic_script_v1`），生成并持久化草稿：`hooks`（3–5 条）、`outline`（3–8 段，含 `part`/`content`）、`script`（完整口播稿）、`title_variants`（3–5 条）、`shooting_notes`（≤8 条）；输出结构不合法 MUST 返回 422 `LLM_INVALID_OUTPUT` 且不改动已有草稿。

#### Scenario: 成功生成草稿
- **WHEN** 对已有选题卡 T 调用生成且 LLM 返回合法 JSON
- **THEN** 返回 200，草稿持久化在 topic_scripts（status='draft'，edited_by_user=false），GET 详情可读取

#### Scenario: 预算超限
- **WHEN** 当日 llm_usage 已达 token 上限
- **THEN** 返回 429 `LLM_BUDGET_EXCEEDED`，不调用上游 LLM、不修改草稿

### Requirement: 草稿查询与人工编辑
系统 SHALL 提供 `GET /api/topics/{topic_id}/script`（无草稿返回 `{topic_id, status:'none', draft:null}`）与 `PUT /api/topics/{topic_id}/script`（手动保存编辑后的草稿，校验同生成输出结构，status='edited'、edited_by_user=true，保留 ai_original）；选题不存在 MUST 404。

#### Scenario: 手动编辑保存
- **WHEN** 用户修改 script 字段后调用 PUT
- **THEN** 返回 200，draft.script 为新内容、status='edited'、edited_by_user=true，ai_original 保持上次 AI 输出

#### Scenario: 无草稿查询
- **WHEN** 选题尚未生成脚本
- **THEN** GET 返回 200 且 status='none'、draft=null

### Requirement: 覆盖确认
当已有被人工编辑过的草稿时，重新生成 MUST 要求请求体 `confirm=true`，否则返回 409 `SCRIPT_OVERWRITE_CONFIRM`；确认后覆盖 draft 并保留 ai_original。

#### Scenario: 未确认覆盖已编辑草稿
- **WHEN** 草稿 status='edited' 且生成请求未传 confirm
- **THEN** 返回 409，原草稿保持不变

### Requirement: 脚本面板
前端选题卡详情 SHALL 展示「AI 脚本大纲」区块：可填写补充要求与目标时长后生成；展示钩子、分段大纲、口播稿、标题变体与拍摄提示；支持进入编辑、保存与重新生成（覆盖已编辑草稿前二次确认）；未配置 LLM / 预算超限 / 失败时给出明确提示。

#### Scenario: 未配置 LLM 提示
- **WHEN** 未配置 LLM_API_KEY 时点击生成
- **THEN** 页面提示未配置 LLM，不产生草稿