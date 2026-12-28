# product-foundations Specification

## Purpose

定义灵感罗盘全产品必须遵守的横切行为约束：结论可溯源、本地优先与隐私、采集幂等与诚实降级、指标口径版本化、LLM 成本熔断与数据可导出。任何功能模块的实现都不得违反这些要求。

## Requirements

### Requirement: 结论可溯源
所有 AI 生成的洞察、灵感卡、选题卡与拆解结论 SHALL 绑定可追溯来源（来源类型 source_type、来源标识 source_id、原文摘录 excerpt）；系统 MUST NOT 保存无来源的 AI 结论。人工创建的卡片 MUST 标记为 manual 来源。

#### Scenario: 由评论生成灵感卡
- **WHEN** 用户在评论洞察页点击某条评论的「转为灵感卡」
- **THEN** 生成的灵感卡展示来源类型 comment、原文摘录（评论原文）与所属作品链接，点击来源可定位到该作品详情中的该条评论

#### Scenario: 无来源的 AI 输出被拒绝入库
- **WHEN** 任何 AI 分析入口尝试写入缺少 source_type 或 source_id 的灵感卡或拆解结论
- **THEN** 服务端拒绝写入并返回校验错误，不产生脏记录

### Requirement: 本地优先与隐私边界
系统 SHALL 默认仅绑定 127.0.0.1 提供访问，MUST NOT 内置遥测或向外部上报使用数据；平台登录凭据、采集 Cookie、API Key SHALL 仅存放于环境变量或本地密钥存储，MUST NOT 写入业务数据表、应用日志、导出文件或错误堆栈。系统 MUST NOT 采集私信、手机号、粉丝/关注列表等非公开信息。

#### Scenario: 日志与错误堆栈脱敏
- **WHEN** 采集器请求失败并记录错误日志或 collection_attempts 记录
- **THEN** 日志与该记录中不出现 Cookie、Authorization 头或 API Key 的原文

#### Scenario: 评论导出脱敏
- **WHEN** 用户导出评论 CSV 并勾选脱敏
- **THEN** 导出文件中的评论者昵称被替换为不可逆的匿名标识，且不包含任何用户平台 ID

### Requirement: 采集幂等与诚实降级
同一作品、评论、热榜条目或快照被重复采集时，系统 SHALL 按唯一键幂等写入，MUST NOT 产生重复记录；采集失败或数据缺失时，界面 MUST 明确标注数据缺口或「数据可能不完整」，MUST NOT 用估算值、零值或伪造数据填充缺失的统计字段。

#### Scenario: 重复采集不产生重复行
- **WHEN** 对同一作品连续两次执行评论采集任务（第二次返回与第一次部分重叠的评论）
- **THEN** comments 表中该作品的评论行数不变，重叠评论不新增行

#### Scenario: 缺失统计字段保持空值
- **WHEN** 某对标作品的播放量字段不可得
- **THEN** 该作品的播放量存储为 NULL 并在界面显示为「—」，不显示为 0，也不参与需要播放量的指标计算

### Requirement: 指标口径版本化
所有派生指标（互动量、互动率、爆款指数、起飞指数、爆款判定等）SHALL 记录 metric_version；口径变更时 MUST 以新版本重算，不覆盖旧版本下的结果记录，界面 MUST 能展示当前口径说明。

#### Scenario: 口径升级后新旧结果可区分
- **WHEN** 口径从版本 1 升级到版本 2 并触发重算
- **THEN** 新计算的作品指标带 metric_version=2，历史快照或历史榜单结果仍可按 metric_version=1 查询

### Requirement: LLM 成本熔断
系统 SHALL 按日累计 LLM token 用量（llm_usage）；当日用量达到配置上限的 80% 时 MUST 发出告警，达到 100% 时 MUST 拒绝新的批量 AI 任务入队并提示用户；已生成的内容 MUST 保持可读，人工触发的单条分析是否放行由配置决定且默认不阻断已排队的单条交互。

#### Scenario: 达到日上限后熔断批量任务
- **WHEN** 当日 token 用量已达到上限且系统尝试入队新的评论聚类批量任务
- **THEN** 该任务被拒绝并入队失败，界面显示今日预算已用尽与告警时间，已完成的聚类结果仍可查看

### Requirement: 数据导出
所有列表型数据（账号、作品、评论、热榜、灵感、选题、我的作品）SHALL 支持导出为 CSV 或 Excel；导出 MUST 沿用当前筛选条件并遵守脱敏选项。

#### Scenario: 按筛选条件导出
- **WHEN** 用户在作品库筛选「标签=口播、爆款指数≥90」后点击导出 CSV
- **THEN** 导出文件仅包含符合该筛选条件的作品行
