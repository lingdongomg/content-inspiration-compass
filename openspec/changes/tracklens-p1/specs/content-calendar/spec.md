# Spec Delta

## Purpose

定义内容日历视图：按周/月展示选题的排期与发布情况，联动「已排期 / 脚本中 / 已发布」状态。

## ADDED Requirements

### Requirement: 日历区间查询
系统 SHALL 提供 `GET /api/topics/calendar?start=YYYY-MM-DD&end=YYYY-MM-DD`，返回区间内每一天（含端点，最多 62 天）的 `scheduled`（planned_date 落在当天的选题）与 `published`（published_at 日期落在当天的选题）；缺少 start/end 时默认当前自然月（Asia/Shanghai）；区间非法或超过 62 天 MUST 返回 400；响应含 `range`、`days`、`totals`（按状态计数）。

#### Scenario: 月历查询
- **WHEN** 查询 2026-12-01 至 2026-12-31
- **THEN** 返回 31 天数组；planned_date=2026-12-20 的已排期选题出现在 12-20 的 scheduled 中

#### Scenario: 已发布联动
- **WHEN** 选题状态为 published 且 published_at 为 2026-12-22
- **THEN** 该选题出现在 12-22 的 published 中，并带出关联的我的作品摘要（如有）

#### Scenario: 区间超限
- **WHEN** start 与 end 相隔 90 天
- **THEN** 返回 400 参数校验错误

### Requirement: 日历改期
用户 SHALL 可在日历中修改选题的 planned_date（复用选题更新接口），改期后日历查询 MUST 立即反映到新的日期。

#### Scenario: 拖拽/改期
- **WHEN** 把选题 T 的 planned_date 从 2026-12-20 改为 2026-12-23
- **THEN** 12-20 的 scheduled 不再包含 T，12-23 的 scheduled 包含 T

### Requirement: 日历页面
前端 SHALL 提供 `/calendar` 页面（侧边导航「内容日历」）：月视图与周视图切换、上/下一周期与回到今天、日期格子展示排期与已发布选题（状态徽标）、点击可选日期改期、点击选题跳转灵感选题页。

#### Scenario: 周视图切换
- **WHEN** 用户切换到周视图
- **THEN** 页面展示当前选择日期所在周的 7 天列，排期与已发布选题按天展示