# Spec Delta

## Purpose

定义多账号矩阵能力：一个用户可绑定多个 `role=me` 的「我的账号」，在其中一个激活账号下工作，各账号数据相互隔离。

## ADDED Requirements

### Requirement: 多我的账号绑定与激活
`POST /api/me/bind` SHALL 将目标账号置为 `role='me'` 并设为当前激活账号，**不**降级其他已有 me 账号；激活账号记录在 `app_settings['me.active_account_id']`。`GET /api/me/accounts` 返回全部 me 账号及 `is_active`；`POST /api/me/switch`（body `{account_id}`）切换激活账号，目标不存在或非 me 时返回 404/400。

#### Scenario: 绑定第二个账号
- **WHEN** 已有 me 账号 A，调用 bind 绑定账号 B
- **THEN** A、B 的 role 均为 me，激活账号为 B；A 的历史 my_works 与 works 均保留

#### Scenario: 切换账号
- **WHEN** 调用 switch 切回 A
- **THEN** GET /api/me/overview 返回 A 的资料与作品统计；GET /api/me/accounts 中 A.is_active=true、B.is_active=false

### Requirement: 接口按激活账号隔离
`/api/me/*` 端点（overview、works、import、reviews 等）MUST 仅作用于激活账号；支持可选 `account_id` 参数（查询参数或请求体）指定其他 me 账号；非 me 账号 MUST 被拒绝（404）。偏好设置（如归因标签）与列表/导入/快照 MUST 不跨账号泄露或写入。

#### Scenario: 切换后作品列表隔离
- **WHEN** A 有 3 条作品、B 有 1 条作品，激活账号为 B
- **THEN** GET /api/me/works 返回 total=1；带 account_id=A 返回 total=3

### Requirement: 解绑与回退
`POST /api/me/unbind` SHALL 支持可选 `account_id`（缺省为当前激活账号）：将该账号 role 改回 benchmark 并保留其历史数据；若解绑的是激活账号且存在其他 me 账号，MUST 自动将激活账号回退到最早创建的其他 me 账号；否则激活账号清空。

#### Scenario: 解绑后自动回退
- **WHEN** me 账号 A、B 同时存在且激活 B，调用 unbind 解绑 B
- **THEN** B 变为 benchmark，激活账号回退为 A（role 仍为 me），overview 返回 A 的数据

### Requirement: 多账号切换器
前端「我的账号」页 SHALL 展示账号切换器（列出全部 me 账号，标识当前激活账号，支持切换与解绑），切换后概览、作品列表、复盘数据随之刷新。

#### Scenario: 页面切换账号
- **WHEN** 用户在下拉中选择账号 A
- **THEN** 页面重新加载 A 的概览、作品与复盘计划，当前账号显示 A