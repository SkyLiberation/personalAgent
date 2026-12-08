# 智能体决策与受治理执行细则（EXE）

> 本细则在任务涉及 Proposal、Plan 审阅与 planning-safe、Admission、ToolCall、Command、Approval、digest、Receipt、Execution、Verification、Completion、replay 或 durable execution 时生效。

## 1. Proposal、Admission 与降级边界

模型可提出 Goal、Plan、ToolCall、业务参数、恢复建议或最终回答；权力边界遵守[根规范第 2.4 节](../../AGENTS.md#24-决策执行与完成不得混装)。直接回答不得为形式统一伪造 Task、Command、Receipt 或 CompletionReport。

Admission 按根规范接受或拒绝 Proposal，不得拼接业务约束或重排 Plan。拒绝须返回 typed `DecisionFeedback`，说明原因、mutable/immutable fields、required repair、revision scope 和 disposition。

模型不可用或 Proposal 连续不合法时，运行系统只能按既有契约 fail closed、暂停、请求用户或外部权威输入、请求缺失能力、等待环境变化、执行仍获授权的冻结 Command，或进行有界技术重试。尚未成功完成的模型请求可在原输入契约与预算内重试，服务提供方等价绑定按 [CTX](context-memory-retrieval.md#3-capability-projection-与服务提供方绑定)执行；已有执行事实和冻结 Command 的恢复遵守第 4 节。禁止由确定性代码生成替代 Goal、Plan、查询、写入内容或业务回答。

Procedure 只封装 prepare、confirm、commit、receipt、compensate 和 reconcile 等稳定事务不变量；不得选择目标、决定 payload 或猜测失败后的替代路径。

确定性检查只能证明机械关系。禁止用模型自述、字符串包含、相似度、排名或自然语言断言冒充语义保持、授权或唯一性证明。

## 2. Execution、Verification 与 Completion

执行事实、语义验证与结果契约完成按[根规范第 2.4 节](../../AGENTS.md#24-决策执行与完成不得混装)分离。以下规定 Plan 与最终交付如何接入这三类责任。

### 2.1 Plan 审阅、Todo 进度与具体工具分开

**Plan Mode 记录用户的规划选择、送审原文和审核决定。Todo 记录模型报告的执行进度。** 具体工具只接收完成业务动作所需的参数。Todo 条目和修订由系统在派发时绑定，模型无需在业务参数中复述这些身份。

用户要求事前审阅时，在相关执行前启用 Plan Mode。生效期间，只派发 Policy 标为 `planning_safe` 的业务调用。用户批准当前版本后才进入实施，具体工具仍按其授权和审批判定。已开始的非规划安全执行不能追认为事前审阅。[审阅和进度决定](../adr/0075-plan-mode-and-todo.md)

`todo_write` 提交同一任务的完整成员集合。系统校验冻结版本、条目引用及唯一进行中项。相同内容复用版本，可重新打开已完成项。同一活动项可关联多个工具调用；缺少活动项时不影响合法动作。工具和 Command 的成功产生执行事实。任务交付时保留模型最后上报的 Todo 状态，模型根据已有证据独立判断是否更新进度。

### 2.2 FinalMessage 才触发整体结果验收

**整体结果只在模型提交 FinalMessage 后进入 Semantic Verification，不能由“所有 Plan 步骤已完成”或预算耗尽触发。** Plan 表达工作状态，FinalMessage 才表达模型准备交付给用户的整体结果；即使所有工作项已经完成，运行系统也必须等待模型提交实际答案。

最终交付顺序必须是：

1. Admission 校验 FinalMessage 的 Schema、身份、作用域和确定性不变量；
2. 适用时由 Verifier 判断答案是否满足 Goal 与 review criteria；
3. Completion Gate 检查 required result contract 和所需证据是否齐全；
4. 任一语义判断或结果契约失败时返回 typed feedback，不产生最终交付事实，继续模型决策；模型可补证或修订 Plan，不由 Runtime 猜测要重开的步骤；
5. 两道门禁通过后，运行系统才把剩余 `pending` 或 `in_progress` 工作项物化为已完成，并提交最终答案。

FinalMessage 不得通过重复枚举全部 Plan Step ID 来替代 Verifier。工具成功、Plan 状态、模型自述和固定预算也都不能替代 Semantic Verification 或 Completion Gate。

研究最终产物接入 `FinalMessage` 的具体契约见 [Runtime 的 Conversation loop](../topics/runtime.md#conversation-loop)。

## 3. Tool、Command、digest 与 Receipt

是否形成 Command 按[根规范第 2.4 节](../../AGENTS.md#24-决策执行与完成不得混装)判断；禁止为形式统一持久化只读、低风险且可安全重试的 ToolCall。

获准的 Command 不可覆盖；参数变化创建替代 Command，并重新满足授权与确认契约。授权可以缩权，但不能通过修改冻结 payload 表达缩权。

digest 是冻结 canonical payload 的一致性指纹，不是身份、授权或执行证明。默认使用一个 canonical `CommandDigest` 绑定 Confirmation、Journal 和 Receipt。

框架只允许统一 Confirmation 的认证、授权、digest 绑定、审计和 outcome contract。具体 Application 或 Aggregate 拥有待确认 Command、pending/rejected/executed 状态、合法 decision、确认后的事务或恢复，以及 Receipt 业务含义。通用确认入口只能分发到 canonical Application 写入口，禁止直接改写业务状态。

只有同时满足以下条件时，才允许拆分 `AuthorizationDigest` 与 `ExecutionCommandDigest`：

- 用户授权后仍存在独立的 Command 编译、Provider binding 或 Grant 阶段；
- 两个 digest 有不同 owner、输入字段和信任边界；
- 系统可机械证明最终执行命令未超出授权；
- ADR 和验收计划覆盖重绑定、参数变化、越权拒绝与 replay。按 [EVD](change-evidence.md#12-按实际影响选择证据)选择相应证据。

若授权内容与最终执行内容相同，禁止使用双 digest。客户端回传服务端生成的 digest 不能替代认证、Policy 或 Confirmation。

Command、Event、Receipt 不得机械成套创建：

- Command 按本节首段及根规范第 2.4 节的条件创建；
- 仅当已发生事实有独立审计、订阅或重放消费者时创建 Event；
- 仅当需要幂等执行证据、外部结果关联或恢复依据时创建 Receipt；Receipt 本身不证明跨外部系统的 exactly-once；
- Projection 或 View 必须可从 canonical facts 重建，且禁止成为第二业务写入口；有实际需求时可按 [ARC 派生存储规则](architecture-ownership.md#61-派生缓存与投影)持久化和受控刷新。

## 4. 持久执行契约（Durable execution contract）

具体 Application Capability 或 Product Aggregate 只有确需跨请求、进程、审批或恢复边界时才使用 durable execution。按实际跨越的边界说明并验证以下契约，不为补齐形式创建无消费者状态、checkpoint 或补偿流程：

- 明确生命周期和合法状态迁移；
- 基于 canonical 持久状态或必要 checkpoint 恢复，复用已有事实；
- 重试或恢复可能重复执行动作时，保持相同 digest 的幂等与未知结果处理；
- replay 不重新调用模型生成 Command；
- typed 失败与有界 retry policy；部分完成或外部执行结果不确定时，定义适用补偿或 reconcile；
- required result contract 所需证据缺失时 fail closed，未要求独立报告时不新建 report。
