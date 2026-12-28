# Spec Delta

## Purpose

定义 T+3/T+7 自动复盘回写：按我的作品发布时间自动创建复盘占位，定时扫描到期/错过，数据导入或快照录入后回填并给出相对个人基线的对比判定。

## ADDED Requirements

### Requirement: 复盘占位自动创建
系统 SHALL 在我的作品具有发布时间时，自动创建 T+3（publish_time+72h）与 T+7（publish_time+168h）两个复盘占位（`my_work_review_slots`，状态 pending）；新建、导入、编辑我的作品以及手动扫描 MUST 幂等补齐缺失占位；无发布时间不创建占位。

#### Scenario: 导入带发布时间的作品
- **WHEN** 导入一条 publish_time=2026-12-20 19:30 的我的作品
- **THEN** 自动生成 due_at=2026-12-23 19:30（stage=3d）与 due_at=2026-12-27 19:30（stage=7d）两个占位

### Requirement: 到期扫描
系统 SHALL 提供 `POST /api/me/reviews/scan`（及定时任务 `my_review_scan`）：将 `due_at <= now` 的 pending 占位标记为 due；将到期超过 7 天仍未回填的 due 占位标记为 missed；占位状态转换 MUST 幂等。

#### Scenario: 到期与错过
- **WHEN** now 已超过 T+3 的 due_at 且未回填
- **THEN** 状态变为 due；若超过 due_at 7 天仍未回填则变为 missed

### Requirement: 数据回填与对比判定
当录入阶段为 72h / 7d 的快照，或导入/更新我的作品时存在已到期未回填占位，系统 MUST 回填对应占位：记录 engagement（互动量=赞+评+藏+转）、相对个人基线（同账号近 20 条其他作品互动量中位数）的 ratio 与 verdict（≥1.5 above、<0.7 below、其余 on_track、样本不足 unknown）、snapshot_id（如有）与 filled_source；已回填占位 MUST NOT 被后续导入静默覆盖（除非手动重新录入对应阶段快照）。

#### Scenario: 72h 快照回填 T+3
- **WHEN** 为作品录入 stage=72h 快照（互动量 1200），个人基线中位数 1000 且样本 ≥20
- **THEN** T+3 占位变为 filled，ratio=1.2，verdict=on_track

#### Scenario: 导入数据回填到期占位
- **WHEN** 导入数据更新了已过 T+3 due_at 的作品当前互动量
- **THEN** T+3 占位被回填（filled_source='current'），T+7 仍保持 pending

### Requirement: 复盘计划查询
系统 SHALL 提供 `GET /api/me/reviews`（按激活账号，支持 status/stage 过滤）返回占位列表（含作品标题、due_at、status、engagement、ratio、verdict、filled_at）与汇总计数 `{pending, due, filled, missed}`；`GET /api/me/overview` 同时返回复盘汇总；前端「我的账号」展示复盘计划与状态徽标。

#### Scenario: 汇总计数
- **WHEN** 激活账号有 1 个 pending、1 个 filled
- **THEN** GET /api/me/reviews 的 summary 为 pending=1、filled=1、due=0、missed=0