# SDD 工作流说明（OpenSpec 驱动）

本项目从 2026-12-27 起用 OpenSpec（spec-driven）驱动 P0 开发；本文件说明如何一层一层推进，避免「跳步实现」。

## 1. 层级与载体

| 层级 | 载体 | 数量（当前） |
|---|---|---|
| 大任务（产品） | change `tracklens-product`：`openspec/changes/tracklens-product/` | 1 |
| 规格（能力契约） | `openspec/changes/tracklens-product/specs/<capability>/spec.md` | 9 个 capability |
| 模块（任务组） | `tasks.md` 的 `## 0.`–`## 9.`（T0–T9） | 10 |
| 功能 | `tasks.md` 的 `### T#-F#` | 50 |
| 子任务（五类阶段） | 每条 checkbox：`[调研] [选项] [分析] [实现] [验证]` | 250 |

9 个 capability：`product-foundations`、`collector`、`account-library`、`work-library`、`work-analysis`、`trend-radar`、`comment-insights`、`inspiration-topics`、`own-account-review`。

## 2. 推进规则（Gate）

1. **按模块顺序推进**：T0 → T1 → … → T9；后一模块以 `design.md` 声明的依赖为准，不并行起多个未完成模块。
2. **功能内必须先想清再做**：`[调研]`、`[选项]`、`[分析]` 三个子任务全部勾选后，才允许开始 `[实现]`。
3. **调研有固定产物**：每个功能的分析结论写入 `docs/research/<模块>-<功能>.md`（模板 `docs/research/_模板.md`）；示例：`docs/research/T1-F1.md`。未落文档不算完成。
4. **验证对照规格**：`[验证]` 必须逐条对应该功能在 `specs/` 中的 Scenario（写清测试命令、实测结果或证据路径）。
5. **每天记录进度**：完成情况与证据追加到 `docs/progress/YYYY-MM-DD.md`；每次完成子任务立即把 `tasks.md` 中该行改为 `[x]`。
6. **规格是源，不是实现**：实现细节变化不改规格；行为契约变化必须显式修改对应 `specs/` 并在调研文档中记录原因。

## 3. 常用命令（项目根目录）

```bash
openspec list --json                                   # 查看进行中的 change
openspec status --change tracklens-product --json       # 规划/实现进度
openspec validate tracklens-product --json              # 规格与任务校验（每模块完成跑一次）
openspec show tracklens-product                         # 查看 change 摘要
openspec instructions apply --change tracklens-product --json   # 下一步实现指引
```

任务进度跟踪以 `tasks.md` 的复选框为准；归档用 `openspec archive tracklens-product --yes`（仅在 T9-F4 执行，归档后 delta specs 合并进 `openspec/specs/`）。

## 4. 每轮迭代的固定动作（AI 与人的协作）

1. 读取 `tasks.md` 中第一个未完成模块的第一个未完成功能。
2. 做 `[调研]`：查资料/读代码/实测，写「调研」节。
3. 做 `[选项]`：至少两个可替代方案，列维度对比，不预设结论。
4. 做 `[分析]`：给出决策、否决理由、对规格/设计的影响；如需要，更新 `design.md` 或 `specs/`（并在当日日志说明）。
5. 汇报决策与实现计划（涉及不可逆或成本决策时等用户确认）。
6. 做 `[实现]`：代码 + 最小必要测试；完成即勾选。
7. 做 `[验证]`：对照 Scenario 逐条验证，记录证据；不通过不勾选，回到实现修复。
8. 模块完成后：`openspec validate` + 模块回归测试 + 当日日志；再进入下一模块。

## 5. 规范与产物位置

- OpenSpec 规则：`openspec/config.yaml`（项目上下文、artifact 规则、apply/archive 指引）。
- 产品需求：`docs/PRD-v0.2-灵感罗盘-同赛道创作情报工作台.md`（需求基线；变更走版本递增）。
- 技术设计：`openspec/changes/tracklens-product/design.md`（架构、端口、目录、测试策略）。
- 调研与决策：`docs/research/`；进度日志：`docs/progress/`。
- 既有 W1 资产：`w1/`（基础栈 Compose、25 表 DDL、探测脚本、端点模板），在 T0/T1 中复用。
