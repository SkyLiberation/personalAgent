# personalAgent 当前核心架构

> 本文按现行代码说明全局责任和主链；实际包布局见[代码地图](code-map.md)，横切装配见[横切机制](cross-cutting.md)。实际结果按[公开数据集](../evals/README.md)各自的运行身份解释，未闭环事项见[候选索引](../optimization/to_verify/README.md)。

## 1. 核心判断

personalAgent 是围绕公开任务验证能力的智能体 Runtime。模型根据当前任务和可见工具决定下一步。会话服务检查权限、预算和待处理的审批，工具执行方写入回执，随后模型可以据此继续或交付答复。运行配置与实际效果见[公开数据集评测](../evals/README.md)。

主模型直接交付普通回答，业务用例按其结果契约验证交付。可选 Goal 独立于该链路。[ADR 0066](../adr/0066-session-goal.md)

```text
用户目标 + 可见 Context + 已提交 Observation
  -> 模型产生 typed Proposal
  -> Admission / Policy 接受或拒绝
  -> Tool / Agent / Application Use Case 产生执行事实
  -> 业务明确要求时检查结果契约
  -> Completion 关闭或保留待完成义务
```

Proposal 不是权限、Command、Receipt 或完成证明。工具返回成功、子智能体进入终态、Artifact 存在和 Verifier 单独通过，都只能证明各自阶段的事实。

人工交互通过同一会话快照和增量提供 `pending_interaction`。模型通过澄清工具或提交计划发起问答，工具策略和工作区能力发起操作审批。用户答复绑定原轮及请求引用；决定、派发、实际回执分别由对应能力登记。工作区、普通 MCP 和问题均从同一份持久状态重建等待，Web 只解释卡片和转交用户输入。[会话用户交互](../adr/0077-conversation-user-interactions.md)

## 2. 分层与依赖方向

架构约束的依赖方向是 `Interface -> Application Capability -> Domain/Product Aggregate`。Application 在外部依赖与信任边界消费 Port，外层实现 Port，并在 Composition Root 装配；能力内部的确定性协作可以直接调用。

当前装配从 `AgentService` 创建存储与 `AgentRuntime` 开始，Web 的 `build_web_app_context()` 启用会话宿主并装配飞书渠道。`AgentRuntime` 是运行依赖的集中装配点，同时仍包含部分业务协调方法；不能将其现状描述为纯装配模块。`domain/` 当前只有包声明，领域模型与不变量主要位于对应 `application` 模块及 `kernel` 的现行共享模型，具体坐标和后续修改约束见[代码地图](code-map.md)。

| 层次 | 当前责任 | 禁止承担 |
| --- | --- | --- |
| Interface | Web、CLI 和飞书的协议转换、身份解析与输入校验 | 补全业务语义、直接改写 Aggregate |
| Application Capability | 接收 Use Case，协调领域、模型、治理和执行 Port | 复制领域迁移、伪造执行成功 |
| Domain / Product Aggregate | 拥有 canonical business facts、合法迁移和核心不变量 | 依赖 ORM、LangGraph、网络或模型 SDK |
| Runtime Mechanism | 执行 Tool/Agent、管理 queue/lease、checkpoint、Artifact 与 Trace | 决定用户意图、业务计划或完成结论 |
| Projection / DTO | 从定义、可用性、曝光或资源可见性物化只读视图 | 成为定义或可用性的第二写入口 |

`AgentService` 是外部入口使用的统一外观。独立的业务事实仍归对应能力和存储契约；外观与装配代码中的协调方法不能因此成为第二写入口。


## 3. 正式入口与对话主链

普通用户只需表达目标，不需先选择 Tool 或 Workflow。Web、CLI 和飞书最终复用 `AgentService.converse()` 与 `ConversationService`。已知的业务操作可以直接进入对应 Application Use Case，但必须复用同一 canonical 写入口。

`ConversationService` 在一次对话运行内反复决策和处理结果，直至返回交付、待确认、澄清或限制结果，或遇到运行错误。主链包括：

1. 恢复已提交消息、当前工作项清单和可重读执行结果。
2. 从注册定义、服务可用性和曝光规则生成 `EffectiveCapabilities`；能力投影与调用授权的区别见 [Context](../topics/context-engineering.md#visibility-的定义与分层)。
3. 将用户目标、已提交 `Observation`、反馈及适用的步骤接续信息物化到 LLM Context。
4. 动作相位由模型原生调用提出业务动作或独立工作清单控制；Application 对 Proposal 做 Schema、曝光、权限、预算和业务准入。
5. 已准入动作经 Tool/Agent/Application 执行入口产生 `Observation`，回到同一循环。
6. 模型以完整正文提交普通答复，以 `control_report_turn_status` 报告限制或失败。两者进入同一个 FinalMessage 出口。检索实验由其[领域交付入口](../adr/0037-experiment-submission-first-delivery.md)检查必需结果。

Web 会话宿主推进普通排队输入和可恢复工作。启用 Goal 时另装配自动续轮驱动，可在原 Turn 结束后启动会话 Goal 的下一轮。模型动作与用户命令共用会话服务，旧轮投递不能越过暂停和版本检查。[会话 Goal](../adr/0066-session-goal.md)

相位、提交与重试见 [Runtime](../topics/runtime.md)，判据与交付边界见[核验专题](../topics/verification-and-completion.md)。


`PlanModeState` 保存原任务的模式、送审方案及逐版用户决定。`TodoSnapshot` 保存任务内的进度。执行按派发时的 Todo 引用留痕，用户批准和结果交付仍由各自的入口提交。[Plan Mode 与 Todo](../adr/0075-plan-mode-and-todo.md)

### 3.1 当前主循环的职责混合

普通回答的权限、预算、步骤结算与用户交接由主循环协调。本地控制的参数和处置由步骤绑定的能力解释。规划审阅与进度写入各有负责的模块。业务结果检查位于各自的交付入口。[会话控制工具](code-map.md#2-从功能进入代码)

上述主链是责任说明，当前实现尚未完整隔离各职责。`answer_results.py` 解释完整正文及结构化提交；`ConversationService` 仍驱动请求、业务交付、Journal 和部分 Context 物化。原生协议的生成、交付及恢复证据见 [Loop 运行结果](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/conversation-loop-schema.md#L494)。

网页及其他工具回执供主模型写作，最终答复仍由 Conversation 按统一契约交付。

### 3.2 会话、运行与主决策的现状

**Session** 由认证主体和 `session_id` 确定。Journal 在同一会话内按已提交顺序追加 Turn。`analysis_tasks.py` 从冻结前驱和当前轮选择适用任务历史，`resource_projection.py` 从该范围推导可读资源和 Bash 输入路径。 [任务历史](../../src/personal_agent/application/conversation/analysis_tasks.py) · [资源投影](../../src/personal_agent/application/conversation/resource_projection.py)

**Turn** 由 `InteractionTrace` 持有。新输入创建 `turn_id`，查询、确认和恢复使用原标识。Conversation 校验主体、会话、输入和适用执行绑定。SQLite 记录每轮的原话和已冻结的前驱修订。Trace、运行作用域、Hook 和审计使用 `session_id` 与 `turn_id`。独立的运行使用 `run_id`。[作用域契约](../optimization/to_verify/conversation-loop-boundaries.md#会话作用域的身份命名)

**Step** 对应 Turn 中的一次主模型决策。Journal 分配 `step_no`，逻辑调用用 `invocation_id` 定位，重试消费原调用身份。历史和压缩从原决策记录读取顺序和对应结果。`TodoItemRef` 定位派发当时的清单条目。[代码坐标](code-map.md#2-从功能进入代码) · [生命周期 Spec](../optimization/to_verify/conversation-loop-boundaries.md#320-sessionturn-与-step-生命周期)

续聊只提交当前用户输入。主循环读取已提交前驱，再恢复用户原话、已交付答复和适用的原生工具交互。[生命周期 Spec](../optimization/to_verify/conversation-loop-boundaries.md#320-sessionturn-与-step-生命周期)。

## 4. 后台持续运行边界

Web 的会话 Goal 可推进新的自动轮。后台子任务完成时由原父 Turn 接收回执，依赖明确的结果等待和恢复流程。[会话 Goal](../adr/0066-session-goal.md) · [后台回送](../adr/0064-continuable-agents-and-background-results.md)

应用内 Research 的一次性简报、订阅与后台调度已退役。[ADR 0062](../adr/0062-remove-research-tools.md)

旧后台调查的 Application、Aggregate、持久化、API 和 worker 已按 [ADR 0015](../adr/0015-withdraw-investigation-project.md)删除。普通 Conversation 研究仍有独立质量缺口；最新执行结果和失败边界只由[评测盘点](../evals/02-current-case-inventory.md)维护。

## 5. Context、会话历史与检索

会话历史、模型上下文与原始资料由各自组件维护。

| 类型 | 责任 |
| --- | --- |
| Agent State | 保存当前运行需要的小型结构化状态 |
| LLM Context | 保存本次模型调用实际可见的临时内容 |
| Checkpoint | 保存恢复执行所需的检查点 |
| Artifact Store | 保存大文本、文件和中间产物，State 优先保存 `ArtifactRef` |
| Conversation Journal | 从已提交的会话记录恢复当前任务所需历史 |

Context 按 `Visibility -> Requirement Retrieval -> Semantic Selection -> Budget Materialization` 处理。权限和作用域过滤必须早于语义召回；检索命中不会自动把内容提升为 canonical fact。权限、物化和恢复契约见 [Context 工程](../topics/context-engineering.md)。

## 6. 工具、MCP 与智能体

一次工具调用从本轮能力投影和模型请求开始，经参数、权限与预算检查后执行，回执交回会话。业务交付检查由对应结果契约决定。模型看到的 Tool Schema 从注册定义与当前能力集合物化；资源读取按身份过滤，工具调用由 Admission/Gateway 授权，投影不代表获准执行。

MCP 发现提供远端工具名和 Schema。部署映射声明本地名称、风险、权限范围与结果契约。`AgentService` 持有 MCP 客户端，`bind_mcp_tools()` 发现并绑定工具，`AgentRuntime` 校验名称后注册。Conversation 按当前主体与渠道投影已注册能力。Policy 拥有判定，ToolGateway 只派发允许的调用。部署可将工作区写入映射交给独立 Application，通过正式确认端口执行并持有回执。宿主结束时关闭所持客户端，stdio 断线后由显式重启建立新会话。[工具派发门禁](../adr/0052-tool-policy-dispatch-gate.md) · [装配与关闭](../adr/0051-mcp-client-lifecycle.md) · [工作区授权](../adr/0053-workspace-change-approval.md)

外部智能体委托通过 `AgentGateway` 和类型化 `DelegationGrant` 执行。子运行的 definition、submission binding、status 和 `ArtifactRef` 由智能体运行存储拥有；父级 Application 仍负责判断子结果是否满足用户目标。用户取消和预算超时分别记录为 `cancelled` 与 `timed_out`，两者不共用一个业务原因。

## 7. 模型与服务提供方边界

模型调用的正式 Port 是 `StructuredModelClient`，由组合根注入，覆盖结构化、原生工具调用和文本请求。默认结构化承载按 `StructuredConfig.output_transport` 选择 `StrictJsonSchemaAdapter` 或 `JsonObjectStructuredAdapter`；请求也可明确声明 `native_tool` 或 `prompted_json`，均由同一 Pydantic 契约校验结果。

模型适配的阅读入口按职责组织：`infra/structured_model.py` 拥有公开工厂、SDK 调用、超时、协议修复、重试与观测装配；`infra/model_response.py` 集中响应 envelope、流内容、原生动作调用和用量归一化。现有 Adapter 与计量包装器直接消费这些解析函数，业务准入仍由 Application 拥有。解析规则的局部修改从新模块及其 typed 契约进入，调用与恢复问题从原适配入口进入。

普通轮次由主模型使用获准工具或直接提交 Markdown。启用了会话 Goal 的顶层 Web 会话可通过专用工具创建、查询或更新目标。检索实验按本业务的执行事实检查交付。[主循环上下文](../context/agent-loop.md) · [会话 Goal 决定](../adr/0066-session-goal.md)

模型工厂以显式包装器组合单次调用准入、观测、用量和重试，实际顺序、SDK 流式 transport 与正式 SSE 的边界见[横切机制](cross-cutting.md#2-模型调用的实际组合)。模型配置见[生成式模型配置](../env.md#llm-配置)；JSON Object Adapter 把版本化 Schema instruction 与 Pydantic 校验绑定，不做运行时 transport 降级。网页搜索绑定与正文读取配置由[工具专题](../topics/tools.md)和[环境配置](../env.md)拥有。配置只证明部署选择，不证明服务健康或产品结果。

GPT Researcher 在独立进程中运行，不会继承主工程的 `STRUCTURED_OUTPUT_TRANSPORT`。远端 `choose_agent()` 的自由文本 JSON 处理属于 GPT Researcher 调用边界，不能通过切换主工程 Adapter 修复。

## 8. 持久化、恢复与观测

PostgreSQL 保存工具治理、策略审计、委派运行与轨迹。Artifact Store 保存大结果；其他状态只保存带责任主体和作用域的资源引用。

本地 Agent Team 以认证主体和根会话标识定位共享任务板。独立的 SQLite 任务修订账本保存成员提交的任务变化，Conversation 从中读取当前图。子会话和激活仍由现有委派系统拥有，团队不另建成员名册。[ADR 0078](../adr/0078-agent-teams.md)

组合根为 Conversation 配对装配 `SqliteInteractionJournal` 和 `FileModelInvocationOriginals`。SQLite Journal 持有 Session、Turn、冻结前驱、修订事务及补充指令队列。资源组件从已提交记录投影当前任务的可见输入。工具准入冻结已接纳请求，工作区编辑、Bash 和检索实验通过各自的执行记录绑定命令、执行事实与回执。模型调用记录按轮次与调用保存原件，再向同一 Journal 提交引用与用量。[Conversation 代码入口](code-map.md#2-从功能进入代码) · [会话职责决定](../adr/0054-session-run-step-journal.md#存储启用与验收)

会话保存用户选择的沙箱模式。工作区能力按照部署上限解析实际目录权限，并在直接文件、Bash 和审批派发时用同一个执行锁复核。Bash 持有进程与运行事实，工作区持有任务盘和文件观察版本。[工作区授权](../adr/0076-session-workspace-sandbox.md)

待确认命令及副作用回执沿所属业务入口恢复。普通 MCP 写调用在派发前登记，恢复时缺少结果的已登记写调用生成未知回执，交回原轮次的模型决策。 [MCP 派发与恢复](../mcpDesign/README.md#普通-mcp-写调用的进程恢复)

会话锁内，Journal 复用同一主体、会话和修订下已校验的当前轮与前驱。数据库在每次读取时确定实际修订，释放会话锁后释放该次解码视图。轮内修订以增量提交，首次终态保存完整快照，恢复时从最近快照重建所需修订。[读取机制与验收](../optimization/to_verify/conversation-loop-boundaries.md#轮内增量修订)

恢复必须重放已冻结的 Command 和执行事实，不得重新调用模型生成 Command，也不得重复外部副作用。幂等 digest、submission key、Receipt 和 journal 只在确有审批、跨请求恢复或外部结果关联时使用。

Trace、event、receipt 和评测归档记录事实，不改变生产决策。发布资格只由匹配代码身份、配置样本组、评测器、追踪记录和 checksum 的证据建立。

策略决定以 `PolicyDecisionEvent` 传给所属 Runtime 的 `PolicyDecisionRecorder`，由组合根将本实例存储绑定到三个调用点；日志与可选持久化不再通过全局 setter 路由。可选 sink 错误隔离及实际验收边界见[横切机制](cross-cutting.md#4-横切实现的强制边界)和 [ADR 0034](../adr/0034-runtime-policy-audit-isolation.md)。

## 9. 当前不变量

事实归属、唯一写入口与依赖方向由 [ARC](../devSpec/architecture-ownership.md)约束；Proposal、准入、执行和完成的边界由 [EXE](../devSpec/agentic-execution.md)约束；跨层类型和 Prompt 契约由 [COD](../devSpec/code-structure.md)约束。这些是维护门禁，具体实现与差异按上文和代码地图核对。

## 10. 当前证据边界

- Conversation、Tool 和多种治理机制已有各自限定范围的实际证据，不能拼成“所有智能体能力都已交付”。
- Conversation 的任意目标后台持续调查当前不是产品能力；普通 Conversation 使用工具资料完成答复，外部资料任务的完整用户结果按对应证据验收。
- 定向 E2E、Offline Eval 和历史回归只支持已声明范围；当前发布资格须绑定目标代码与完整产品矩阵。单元测试按 [QLT](../devSpec/quality-security.md#1-测试职责与覆盖)停用。

证据结论、命令和归档坐标不在本文重复维护，统一见：

- [公开数据集与配对运行](../evals/README.md)和[历史自建用例盘点](../evals/02-current-case-inventory.md)。
- [Baseline-first 审计](../evals/03-baseline-first-audit.md)；
- [评测执行与发布](../evals/04-running-and-release.md)；
- [候选索引](../optimization/to_verify/README.md)。

旧核验机制的真实运行保留在[历史实验](../optimization/to_verify/verify_results/analysis-correctness.md)。本版验收由[会话目标规格](../optimization/to_verify/analysis-goal-maintenance.md#准入与验收)记录。
