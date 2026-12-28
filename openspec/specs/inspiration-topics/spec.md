# inspiration-topics Specification

## Purpose

定义灵感与选题库：灵感卡承接来自作品、评论、热榜、热词与手工输入的洞察并支持状态与审计，选题卡由灵感卡合并而成并展示完整来源链，通过看板与受校验的状态迁移推进选题直至发布并关联自有作品，形成「情报 → 选题 → 复盘」的工作流主干。

## Requirements

### Requirement: 灵感卡与状态审计
系统 SHALL 提供灵感卡的创建、编辑、筛选与状态流转；卡片 MUST 包含来源（source_type/source_id/source_url/excerpt）、洞察类型（topic/hook/structure/golden_line/demand/counter_example/other）、我的判断、标签与状态（new/evaluated/adopted/dropped）；每次状态变更 MUST 写入 activity_logs 审计记录；用户 MUST 可按状态、洞察类型、标签、关联赛道筛选灵感卡并批量清理已放弃的卡片。

#### Scenario: 状态流转写入日志
- **WHEN** 用户将灵感卡 I 的状态由 new 改为 adopted
- **THEN** inspirations.status 变为 adopted，且 activity_logs 新增一条 entity_type=inspiration、action=status_changed、detail 包含 from=new、to=adopted 的记录

#### Scenario: 筛选未采纳并清理
- **WHEN** 用户筛选状态为 dropped 的灵感卡并执行批量删除
- **THEN** 这些卡片从灵感库移除，其来源作品/评论本身不受影响

### Requirement: 跨来源统一创建
所有来源（作品详情、拆解要点、评论、需求清单、热榜条目、热榜热词、手动新建）SHALL 通过统一接口创建灵感卡；创建 MUST 校验来源类型与来源标识有效（manual 除外），并保存原文字段 excerpt；手工创建的卡片 MUST 允许 free-form 摘录并可关联赛道与标签。

#### Scenario: 手动新建灵感卡
- **WHEN** 用户点击「新建灵感」并填写摘录、洞察类型与我的判断后保存
- **THEN** 创建 source_type=manual 的灵感卡，出现在灵感库列表且不显示来源跳转链接（标注为手动创建）

### Requirement: 选题卡合并与来源保留
用户 SHALL 可选择一张或多张灵感卡合并创建选题卡，选题卡 MUST 至少有 1 个标题候选，包含切入角度、目标人群、预期亮点与参考作品 ID 列表；合并后 MUST 保留全部灵感卡与选题卡的关联（topic_sources），且选题卡详情 MUST 展示每张灵感卡的来源并可逐级点回原作品/评论/榜单/热词。

#### Scenario: 多灵感卡合并
- **WHEN** 用户勾选 3 张灵感卡并点击「生成选题卡」
- **THEN** 创建 1 张选题卡，topic_sources 存在 3 条关联记录，选题卡详情展示 3 条来源链且均可跳转到对应原对象

#### Scenario: 缺少标题候选被拒绝
- **WHEN** 提交创建选题卡时未提供任何标题候选
- **THEN** 服务端返回校验失败并提示至少填写 1 个标题候选，不创建半成品记录

### Requirement: 选题看板与合法状态迁移
系统 SHALL 以看板按状态（待评估、已排期、脚本中、已发布、已复盘、已放弃）分列展示选题卡，并支持拖拽/操作按钮变更状态；状态迁移 MUST 按允许规则校验：待评估→已排期或已放弃；已排期→脚本中或已放弃；脚本中→已发布或已放弃；已发布→已复盘；已放弃为终态；非法迁移 MUST 被服务端拒绝并给出原因。

#### Scenario: 合法流转
- **WHEN** 用户将选题卡从「已排期」流转到「脚本中」
- **THEN** 迁移成功，topics.status 变为 scripting，activity_logs 新增一条记录

#### Scenario: 非法跳转被拒绝
- **WHEN** 用户尝试将选题卡从「待评估」直接改为「已发布」
- **THEN** 服务端拒绝该请求（HTTP 4xx）并返回允许的下一状态列表，数据不发生变化

### Requirement: 已发布关联自有作品
选题卡标记为「已发布」时系统 SHALL 允许关联一条或多条我的作品（my_works）并记录 published_at；未关联时 MUST 允许保存但提示「尚未关联我的作品，发布后将无法自动对比数据」；从选题卡 MUST 可跳转至对应我的作品的复盘视图。

#### Scenario: 发布时关联我的作品
- **WHEN** 用户将选题卡 T 流转为已发布并选择自己的作品 M 进行关联，随后打开选题卡详情
- **THEN** published_at 被记录，选题卡显示关联作品 M 的入口，点击进入该作品的对标对比与复盘视图
