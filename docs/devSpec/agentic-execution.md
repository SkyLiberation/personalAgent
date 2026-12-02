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

### 2.1 Plan 控制与具体工具不得混装

**新增或修改 Plan 与 ToolCall 协议时，模型只在工作状态发生变化时更新 Plan，具体工具只接收完成业务动作所需的参数。** 禁止要求模型在每次搜索、读取、写入或智能体调用中重复提交 canonical Plan 已经拥有的步骤标识；这种镜像字段不能增加语义信息，只会扩大服务提供方 Schema、Admission 和恢复失败面。

普通进度清单可以直接创建和更新。用户要求先审阅时，模型须在相关执行前登记审阅限制。已生效的审阅限制只允许 Policy 投影为 planning-safe 的业务调用。没有该限制时仍按各业务调用的授权执行，先于新计划开展的非 planning-safe 执行会关闭事前审阅迁移。[计划审阅与同批结算](../adr/0025-revisable-plan-progress.md#2026-12-02-送审与同批调用)

Plan 协议必须遵守以下责任边界：

1. 模型通过独立 Plan 控制 Proposal 创建、修订或终止工作项，可把当前推进的工作项标记为 `in_progress`；等待用户审阅时不得存在活动工作项。进度判断允许根据新证据修订，包括重开 completed；历史执行事实不可改写。
2. `ConversationWorkingPlan` 或对应 Product Aggregate 唯一拥有 canonical 工作状态。Admission 只校验版本、引用、唯一活动项和合法迁移，不根据工具名、步骤顺序或自然语言猜测活动项。
3. ToolCall 和 Agent Delegation 只表达具体业务动作。执行网关在 Admission 后读取 canonical `in_progress` 工作项，并把其标识写入内部 `Observation`、`AgentArtifact` 或等价执行事实；没有活动项时关联为空，不得以 Plan 进度代替权限或禁止本来合法的工具调用。多个活动项仍由 Plan Admission 确定性拒绝。
4. 同一活动项下可以连续执行多个动作，不要求逐动作更新 Plan。模型只有在验收条件满足、用户改变目标、新事实要求修订，或需要切换工作项时才提交 Plan 变更。
5. 与 canonical Plan 完全一致的 Proposal 是幂等 no-op，不创建新版本，也不得阻塞同一 Proposal 中其他合法动作；幂等接受不能替模型完成、切换或改写工作项。

空参数读取清单。提交步骤默认替换，合并模式按现有步骤 ID 更新并追加。Journal 保存清单与原生调用回执。同一未交付任务的修订保留身份，新计划边界以 Journal 已接纳的 answer 为准。整体决定见 [ADR 0025](../adr/0025-revisable-plan-progress.md)。

工具或 Command 的成功只产生 Execution Fact。模型可以根据执行事实提出中间工作项完成，但 Admission 只能校验状态迁移；它不能用 Receipt 自动生成语义完成事实。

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
