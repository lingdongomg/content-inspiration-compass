# work-analysis Specification

## Purpose

定义面向对标作品的文案提取与爆款拆解能力：使用本地 Whisper 将视频语音转写为可编辑文案并缓存，结合作品数据通过大模型输出结构化拆解报告，支持人工修订保存并可将拆解要点一键沉淀为灵感卡。

## Requirements

### Requirement: 本地 Whisper 文案转写与缓存
系统 SHALL 支持对作品视频以本地 faster-whisper 转写文案，转写结果写入 work_transcripts 并记录模型、语言与耗时；同一作品重复触发时 MUST 复用已有转写结果，MUST NOT 重复调用转写；转写任务 SHALL 具备状态（none/pending/running/done/failed），失败 MUST 记录原因并允许重试；默认 MUST NOT 将音视频上传到云端转写服务。

#### Scenario: 首次转写并缓存
- **WHEN** 用户对作品 W 首次点击「提取文案」
- **THEN** 系统下载或读取 W 的媒体、执行本地转写并展示可编辑文本，work_transcripts 写入一条记录，works.transcript_status 变为 done

#### Scenario: 二次触发命中缓存
- **WHEN** 用户对已完成转写的作品 W 再次点击「提取文案」
- **THEN** 系统直接返回缓存文案，不新增转写记录、不重复消耗转写时长

#### Scenario: 转写失败可重试
- **WHEN** 转写因媒体下载失败而失败
- **THEN** transcript_status 变为 failed 并显示原因，提供重试按钮；重试成功后状态恢复为 done

### Requirement: 结构化爆款拆解
系统 SHALL 基于作品文案、标题与互动数据，经 OpenAI 兼容 LLM 生成结构化拆解报告并保存至 work_analyses，报告 MUST 至少包含：选题类型、目标人群、前 3 秒钩子、结构分段（开场/冲突/展开/CTA 等）、情绪或金句、可复用套路、风险点；输出 MUST 经 JSON Schema 校验，不合格时 MUST 自动重试一次并在失败后标记为 failed 且保留失败原因；LLM 请求 MUST 记录 prompt_version 与用量，正常网络与配额下单条拆解 MUST 在 60 秒内返回。

#### Scenario: 正常生成拆解草稿
- **WHEN** 用户对已有文案的作品 W 点击「生成拆解」
- **THEN** 60 秒内返回包含全部必填字段的拆解报告并以 draft 保存，works.analysis_status 变为 done

#### Scenario: 输出不合法时重试与失败标注
- **WHEN** LLM 首次返回缺少「前3秒钩子」字段的 JSON
- **THEN** 系统自动重试一次；若仍不合格则 analysis_status 变为 failed，界面显示失败原因与重试入口，不保存半成品为正式报告

### Requirement: 人工修订与版本优先展示
用户 SHALL 可编辑拆解报告任意字段并保存；人工保存后 MUST 标记 edited_by_user=true 且以人工修订内容为最终展示版本；再次点击 AI 重新生成时 MUST 先提示将覆盖人工修订，未经确认 MUST NOT 覆盖已保存的人工结果。

#### Scenario: 人工修订优先于 AI 输出
- **WHEN** 用户在拆解报告中将「钩子」修改为自定义文案并保存
- **THEN** 刷新后展示人工修订后的钩子文本，edited_by_user 为 true，原始 AI 输出仍可在修改历史或原始字段中查看

#### Scenario: 重新生成需确认
- **WHEN** 用户对已有人工修订的报告点击「AI 重新生成」且未确认覆盖提示
- **THEN** 系统不覆盖现有报告内容

### Requirement: 拆解要点转灵感卡
拆解报告中的钩子、结构、金句与风险点 SHALL 支持一键转为灵感卡；生成的灵感卡 MUST 对应正确的洞察类型（hook/structure/golden_line/counter_example），并携带来源作品与摘录文本。

#### Scenario: 将金句转为灵感卡
- **WHEN** 用户在拆解报告的「金句」项点击「存为灵感」
- **THEN** 创建 insight_type=golden_line、source_type=work 的灵感卡，摘录为该金句文本，可点击跳回作品详情
