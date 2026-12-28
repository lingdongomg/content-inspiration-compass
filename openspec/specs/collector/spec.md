# collector Specification

## Purpose

定义抖音公开数据的采集能力：通过统一 Adapter 抽象接入自托管采集器并支持多后端切换，以任务队列驱动账号、作品、评论与热榜的采集，遵守频控与登录态失效处理，并提供手动/CSV 导入降级通道。

## Requirements

### Requirement: 统一采集适配层
系统 SHALL 通过统一的 CollectorAdapter 接口提供账号资料、主页作品列表、作品详情、评论（含二级回复）与热榜五类采集能力；每条采集任务与尝试记录 MUST 记录实际使用的 adapter 名称与结果。

#### Scenario: 按能力路由到不同后端
- **WHEN** 能力配置指定账号与作品由 adapter-a 提供、评论由 adapter-b 提供，并执行一次作品评论采集
- **THEN** 该评论任务在 collection_attempts 中记录的 adapter 为 adapter-b，而同账号的资料刷新任务记录的 adapter 为 adapter-a

#### Scenario: 未配置后端时的明确失败
- **WHEN** 某类采集能力未配置任何可用 adapter 而被触发
- **THEN** 任务失败并在任务中心显示「该能力未配置采集器」的明确原因，不重试到死循环

### Requirement: 任务队列、去重与重试
采集任务 SHALL 按优先级与计划时间执行；同一活跃去重键（dedupe_key）的排队/运行中任务 MUST NOT 重复入队；失败任务 SHALL 按退避重试直至达到 max_attempts，达到后 MUST 标记为 dead 并保留最后一次错误原因供界面查看。

#### Scenario: 重复触发只入队一次
- **WHEN** 用户在短时间内两次点击同一作品的「采集评论」
- **THEN** collection_jobs 中该作品仅存在一条 queued 或 running 状态的评论采集任务，第二次操作不新增任务

#### Scenario: 连续失败后进入 dead
- **WHEN** 一个采集任务连续失败达到 max_attempts（默认 3）
- **THEN** 任务状态变为 dead，任务中心显示每次尝试的时间、错误摘要与 HTTP 状态，且不再自动重试

### Requirement: 频控与登录态失效处理
采集器 SHALL 对相邻请求施加随机间隔（默认 2–8 秒）并串行执行同一账号的任务，MUST NOT 并发压测；当返回登录失效、验证码或持续 403 时，系统 MUST 暂停该账号后续采集、将账号状态置为 login_required 并提示用户重新登录，同时在频控冷却期内熔断该账号的新任务。

#### Scenario: 登录态失效后暂停账号
- **WHEN** 采集账号 A 的作品池时采集器返回登录失效或验证码信号
- **THEN** 账号 A 状态变为 login_required，其后续排队任务被取消或挂起，界面提示重新登录，其他账号的任务不受影响

#### Scenario: 请求间隔可观测
- **WHEN** 连续执行同一账号的 3 次采集请求
- **THEN** 采集器日志记录的相邻请求发起间隔均不小于配置的最小间隔，且不存在同一账号的并发请求

### Requirement: 热榜快照采集
系统 SHALL 按配置周期（默认 30–60 分钟）采集抖音热榜/热搜等榜单并快照入库（hot_items），保留每个快照批次；缺采批次 MUST 可被补采任务发现，最近快照时间 MUST 可被上层查询。

#### Scenario: 热榜快照按时入库
- **WHEN** 热榜快照任务在 10:00 与 10:30 各成功执行一次
- **THEN** hot_items 中存在 snapshot_at 对应两个批次且 rank 从 1 连续编号的条目，接口返回最近快照时间 10:30

#### Scenario: 缺采可补采
- **WHEN** 10:30 批次因采集器错误缺失，稍后执行补采任务并成功
- **THEN** 该批次条目以 snapshot_at=10:30 补写入库，与已有批次互不覆盖

### Requirement: 手动与文件导入通道
系统 SHALL 提供账号、作品、评论的手动录入与 CSV/Excel 导入通道作为降级数据源；导入记录 MUST 标记 source 为 manual 或 import，与采集数据一同可查询且 MUST 在界面区分数据来源；导入校验失败时 MUST 返回具体失败行号与原因且不写入部分脏数据。

#### Scenario: 导入含错误行
- **WHEN** 用户导入的 CSV 中第 5 行缺少必填的作品链接
- **THEN** 导入接口返回第 5 行的失败原因，整批导入不落库（或以错误报告列出失败行），界面可下载错误明细

### Requirement: 采集可观测
系统 SHALL 为每个任务记录每次尝试（collection_attempts）的耗时、结果、HTTP 状态与条目数，并提供任务列表接口支持按状态、类型、账号筛选与手动重试/取消。

#### Scenario: 任务中心展示失败详情与重试
- **WHEN** 用户打开采集任务中心并按状态 failed 筛选
- **THEN** 列表展示失败任务的目标、类型、重试次数与最近错误，点击重试可生成新的执行尝试
