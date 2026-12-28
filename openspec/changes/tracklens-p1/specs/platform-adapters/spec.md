# Spec Delta

## Purpose

定义多平台采集适配能力：在既有 `CollectorAdapter` 协议与能力路由基础上支持快手、小红书平台，保持抖音路径完全兼容。

## ADDED Requirements

### Requirement: 平台感知的能力路由
采集注册表 SHALL 支持 `平台:能力`（如 `kuaishou:profile`）形式的精细路由键，并在未配置精细路由时回退到默认 `能力` 路由；未知能力或指向未声明该能力的后端 MUST 在加载配置时报错。

#### Scenario: 快手精细路由
- **WHEN** 配置中 `backends.kuaishou_gateway` 声明 profile/works 能力且 `routing["kuaishou:profile"]="kuaishou_gateway"`
- **THEN** `backend_for("profile", platform="kuaishou")` 返回 `kuaishou_gateway`，而 `backend_for("profile")` 与 `backend_for("profile", platform="douyin")` 仍返回默认抖音后端

#### Scenario: 未配置平台回退默认
- **WHEN** 平台未配置精细路由但默认 `profile` 路由存在
- **THEN** 按默认路由返回后端；若平台为未知平台且无默认路由则抛出 CAPABILITY_NOT_CONFIGURED

### Requirement: 快手与小红书采集适配
系统 SHALL 提供 `collection_gateway` 类型适配器，以可配置的 HTTP 网关统一访问 `kuaishou` 与 `xiaohongshu` 的用户资料、作品列表、作品详情、评论与热榜，并将上游响应归一化为统一 DTO（AccountProfile / WorkBrief / WorkDetail / CommentItem / HotBoard）；上游缺失字段 MUST 保持 None 而不补 0；配置缺失或上游异常 MUST 映射为既有 CollectorError 体系。

#### Scenario: 小红书资料归一化
- **WHEN** 网关返回 code=200 且 data 含 user_id/nickname/follower_count 与 note 列表
- **THEN** 适配器返回 platform='xiaohongshu' 的 AccountProfile 与 Page[WorkBrief]，字段映射正确、信封违规抛 CollectorResponseError

#### Scenario: 网关未配置
- **WHEN** 未配置对应的网关 base_url 环境变量
- **THEN** 账号建档或采集返回明确的配置错误（COLLECTOR_CONFIG_ERROR），不影响抖音采集

### Requirement: 多平台账号输入解析
账号输入解析 SHALL 识别抖音、快手、小红书的主页链接（含短链/分享文案）并返回平台与平台账号标识；解析出的账号建档 MUST 以对应 platform 入库并在账号同步时使用该平台路由；无法识别平台或链接 MUST 返回 400 INVALID_ACCOUNT_INPUT。

#### Scenario: 快手主页链接
- **WHEN** 用户粘贴 `https://www.kuaishou.com/profile/3xabc123`
- **THEN** 解析得到 platform='kuaishou'、platform_uid='3xabc123'，建档后 accounts.platform='kuaishou'

#### Scenario: 小红书主页链接
- **WHEN** 用户粘贴含 `https://www.xiaohongshu.com/user/profile/64f0a1b2c3d4e5f60718293a` 的分享文案
- **THEN** 解析得到 platform='xiaohongshu'、platform_uid='64f0a1b2c3d4e5f60718293a'

#### Scenario: 非支持平台链接
- **WHEN** 用户粘贴不支持的站点链接或空文本
- **THEN** 接口返回 400 INVALID_ACCOUNT_INPUT 并说明支持的平台