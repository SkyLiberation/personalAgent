# personalAgent 当前核心架构

> 本文按现行代码说明全局责任和主链；实际包布局见[代码地图](code-map.md)，横切装配见[横切机制](cross-cutting.md)。实际结果按[公开数据集](../evals/README.md)各自的运行身份解释，未闭环事项见[候选索引](../optimization/to_verify/README.md)。

## 1. 核心判断

personalAgent 以会话主循环推进用户任务。模型根据可见上下文选择工具或提出答复，应用层检查准入条件，执行系统产生回执，Journal 提交轮次事实。交付阶段按任务契约检查候选答复。启用会话 Goal 后，宿主还可以发起后续轮次。[会话 Goal](../adr/0066-session-goal.md)

**事件分为 Agent、Capability、Session 三个域。** 前两者让宿主观察运行和调用，Session 供观察和决策扩展读取已提交事实。执行、审批、恢复和交付由主循环和显式业务入口负责。[事件位置与信息流](#33-会话事件在架构中的位置)

模型提议不能授予权限或证明执行成功。工具回执、子智能体终态和产物引用各自证明对应阶段的事实。整体交付按[结果契约](../topics/verification-and-completion.md)判断。

人工交互通过同一会话快照和增量提供 `pending_interaction`。模型通过澄清工具或提交计划发起问答，工具策略和工作区能力发起操作审批。用户答复绑定原轮及请求引用；决定、派发、实际回执分别由对应能力登记。工作区、普通 MCP 和问题均从同一份持久状态重建等待，Web 只解释卡片和转交用户输入。[会话用户交互](../adr/0077-conversation-user-interactions.md)

## 2. 分层与依赖方向

架构约束的依赖方向是 `Interface -> Application Capability -> Domain/Product Aggregate`。Application 在外部依赖与信任边界消费 Port，外层实现 Port，并在 Composition Root 装配；能力内部的确定性协作可以直接调用。

当前装配从 `AgentService` 创建 `AgentRuntime` 开始，后者创建存储并[装配受信任模块](code-map.md#受信任模块装配)，Web 的 `build_web_app_context()` 启用会话宿主并装配飞书渠道。`AgentRuntime` 是运行依赖的集中装配点，同时仍包含部分业务协调方法；不能将其现状描述为纯装配模块。`domain/` 当前只有包声明，领域模型与不变量主要位于对应 `application` 模块及 `kernel` 的现行共享模型，具体坐标和后续修改约束见[代码地图](code-map.md)。

| 层次 | 当前责任 | 禁止承担 |
| --- | --- | --- |
| Interface | Web、CLI 和飞书的协议转换、身份解析与输入校验 | 补全业务语义、直接改写 Aggregate |
| Application Capability | 接收 Use Case，协调领域、模型、治理和执行 Port | 复制领域迁移、伪造执行成功 |
| Domain / Product Aggregate | 拥有 canonical business facts、合法迁移和核心不变量 | 依赖 ORM、LangGraph、网络或模型 SDK |
| Runtime Mechanism | 执行 Tool/Agent、管理 queue/lease、checkpoint、Artifact 与 Trace | 决定用户意图、业务计划或完成结论 |
| Projection / DTO | 从定义、可用性、曝光或资源可见性物化只读视图 | 成为定义或可用性的第二写入口 |

`AgentService` 是外部入口使用的统一外观。独立的业务事实仍归对应能力和存储契约；外观与装配代码中的协调方法不能因此成为第二写入口。

## 3. 正式入口与对话主链

各渠道共用 [`ConversationService`](../../src/personal_agent/application/conversation/service.py)，输入受理和轮次推进的时机由各入口决定。

| 入口 | 何时开始或继续执行 |
| --- | --- |
| [Web 会话输入](../../src/personal_agent/adapters/web/routes/conversation.py) | `POST /api/conversation/sessions/{session_id}/inputs` 提交输入并取得回执。入队后，宿主通过 [`SessionDrive`](../../src/personal_agent/orchestration/session_drive.py) 仲裁待处理工作。后续任务由 `respond()` 开启新轮，同轮补充由原轮领取 |
| [CLI](../../src/personal_agent/adapters/cli/main.py)、[飞书](../../src/personal_agent/adapters/feishu/service.py)和 Web 显式恢复 | 经 [`AgentService.converse()`](../../src/personal_agent/orchestration/service.py) 和 [`AgentRuntime.converse()`](../../src/personal_agent/orchestration/runtime.py) 进入 `respond()`。恢复时带上原轮次标识 |
| [Web 页面观察](../api.md#sse-响应) | 读取已提交的会话视图。断线后可以续读，执行恢复另走原轮的 `/resume` 或宿主恢复路径 |

### 3.1 会话主循环的职责

1. **登记与恢复。** 会话服务持有写锁，校验主体、会话和输入，处理重复提交并恢复既有轮次。续聊从冻结的前驱修订中恢复适用的用户原话、已交付答复和工具交换。
2. **准备决策。** [轮次循环](../../src/personal_agent/application/conversation/turn_loop.py)检查目标和预算，优先接续已有调用。准备新决策时处理已结算步骤和用户补充。[请求构造器](../../src/personal_agent/application/conversation/decision_request.py)根据可用能力、曝光规则、用户目标、工具结果和适用反馈物化模型输入。[可见性与授权](../topics/context-engineering.md#visibility-的定义与分层)
3. **选择与执行。** [主决策](../../src/personal_agent/application/conversation/model_decision.py)处理模型调用和解码。[工具批次](../../src/personal_agent/application/conversation/tool_batch.py)区分控制操作和业务调用，[执行入口](../../src/personal_agent/application/conversation/tool_execution.py)负责准入、审批和恢复。[调度器](../../src/personal_agent/application/conversation/tool_scheduler.py)只对允许并行的相邻调用分组，完成的结果交回写者结算。
4. **结算与交付。** [步骤结算](../../src/personal_agent/application/conversation/step_settlement.py)在最新修订上合并回执、用量和调用处置。模型可提交完整正文，也可用 `control_report_turn_status` 报告限制或失败。[交付阶段](../../src/personal_agent/application/conversation/final_delivery.py)按需检查计划、后台工作及实验结果。终答提交前有未接续的补充时，Journal 阻止本次交付，原轮继续决策。

`PlanModeState` 保存原任务的模式、送审方案及逐版用户决定。`TodoSnapshot` 保存任务内的进度。执行按派发时的 Todo 引用留痕，用户批准和结果交付仍由各自的入口提交。[Plan Mode 与 Todo](../adr/0075-plan-mode-and-todo.md)

### 3.1 会话主循环的职责

[服务入口](../../src/personal_agent/application/conversation/service.py)持有会话写锁，处理输入登记、重复提交和恢复准备。[轮次循环](../../src/personal_agent/application/conversation/turn_loop.py)检查目标和预算，先向已绑定的[决策准备扩展](hooks.md#轮次事件的当前归属)交付上一步，再领取用户补充。已封存的未消费响应沿原调用接续。

[主决策](../../src/personal_agent/application/conversation/model_decision.py)调用请求构造、历史压缩和模型传输，解码后移交工具批次或答复候选。[工具批次](../../src/personal_agent/application/conversation/tool_batch.py)协调控制与业务调用。[工具执行](../../src/personal_agent/application/conversation/tool_execution.py)做准入、审批与恢复。[调度器](../../src/personal_agent/application/conversation/tool_scheduler.py)对相邻且允许并行的调用分组，每个结果完成即交给写者结算。

[步骤结算](../../src/personal_agent/application/conversation/step_settlement.py)在最新修订上合并回执、用量和调用处置。Journal 拥有提交顺序、会话隔离与终答提交守卫。[交付](../../src/personal_agent/application/conversation/final_delivery.py)检查计划、后台工作和实验契约。普通 Web 用户轮可按序运行终答前扩展。提交前有新补充时，同一轮继续决策。Journal 提交终态后释放决策位置。[观察读取端口](../../src/personal_agent/application/conversation/observation/lifecycle_reader.py)从提交索引独立投影事件。[接入与恢复](hooks.md#轮次事件的当前归属)

### 3.2 会话、运行与主决策的现状

**Session** 由认证主体和 `session_id` 确定。Journal 在同一会话内按已提交顺序追加 Turn。`analysis_tasks.py` 从冻结前驱和当前轮选择适用任务历史，`resource_projection.py` 从该范围推导可读资源和 Bash 输入路径。 [任务历史](../../src/personal_agent/application/conversation/analysis_tasks.py) · [资源投影](../../src/personal_agent/application/conversation/resource_projection.py)

**Turn** 由 `InteractionTrace` 持有。新轮次分配 `turn_id`。同轮补充、查询、确认和恢复沿用原标识。Conversation 校验主体、会话、输入和适用执行绑定。SQLite 记录每轮的原话和已冻结的前驱修订。Trace、运行作用域、Hook 和审计使用 `session_id` 与 `turn_id`。独立的运行使用 `run_id`。[作用域契约](../optimization/to_verify/conversation-loop-boundaries.md#会话作用域的身份命名)

**Step** 对应 Turn 中的一次主模型决策。Journal 分配 `step_no`，逻辑调用用 `invocation_id` 定位，同一调用的传输尝试由 `attempt_id` 区分。窗口恢复可在原步骤内登记替换调用。历史和压缩从原决策记录读取顺序和对应结果。`TodoItemRef` 定位派发当时的清单条目。[代码坐标](code-map.md#2-从功能进入代码) · [生命周期 Spec](../optimization/to_verify/conversation-loop-boundaries.md#320-sessionturn-与-step-生命周期)

### 3.3 会话事件在架构中的位置

同一次工具执行产生的回执有多个读者。主循环读取原事实以继续决策，评测扩展可以核验这次交换，页面独立展示会话变化。下图的实线表示执行和提交，虚线表示读取、投影或可选反馈。

```mermaid
flowchart TD
    Loop["会话主循环"] --> Agent["Agent 步骤策略"]
    Agent --> Request
    Agent -.-> Live["即时观察"]
    Model -.-> Capability["Capability 调用进度"]
    Tools -.-> Capability
    Capability -.-> Live
    Request["请求准备与历史策略"]
    Request --> Model["模型决策"]
    Model --> Tools["工具准入、执行包装与结算"]
    Model --> Delivery["答复候选与交付检查"]
    Tools --> Journal["Journal 提交轮次修订"]
    Delivery --> Journal
    Journal -.-> Facts["已提交的轮次事实"]
    Facts -.-> Loop
    Facts -.-> Prep["决策前按需投影"]
    Prep -.-> Feedback["同步扩展产生意见"]
    Feedback -.-> Request
    Journal --> Index["同一事务追加会话变更引用"]
    Index -.-> Reader["生命周期读取端口"]
    Facts -.-> Reader
    Reader -.-> Observer["Session 事件采集"]
    Index -.-> Web["Web 快照与增量"]
    Facts -.-> Web
```

- **即时通知。** Agent 标出驱动、步骤、请求和交付阶段。Capability 关联工具尝试、目录、模型和文件活动。两者只在执行现场广播，观察者异常隔离。
- **事实归属。** `InteractionTrace` 保存原轮次的决策和结果。会话提交索引保存有序变更引用。生命周期事件由读者按需生成，执行恢复仍以 Journal 和对应业务回执为准。
- **同步策略。** 主循环在领取补充后检查能否启动新步骤。请求准备与窗口恢复由历史策略处理，工具侧按准入、执行包装和结果校验协作。核验反馈和终答前检查由相应阶段直接调用。授权、预算和最终提交由业务入口强制执行。
- **独立观察。** 生命周期读者和页面观察各自管理读取位置。观察失败不会撤销提交。轮次结束表示该轮已进入终态，包含失败和限制结果，任务是否达成仍需核对交付证据。

事件种类、顺序、错误隔离与恢复由[三域契约](hooks.md#按用途选择入口)说明。模型请求的追踪、重试和策略审计见[横切装配](cross-cutting.md)。

## 4. 后台持续运行边界

[Web 宿主](../../src/personal_agent/orchestration/deferred_host.py)协调排队输入、等待中的工作和到期重试。启用会话 Goal 后，宿主可在原轮结束后启动自动轮。模型工具和用户命令共用目标服务，自动推进受目标状态和版本约束。[会话 Goal](../adr/0066-session-goal.md)

后台任务的执行方保存回执。父任务通过等待和领取协议接收结果，适用时由同源目标轮或独立结果轮领取。单次观察通知不能替代结果领取。[后台回送](../adr/0064-continuable-agents-and-background-results.md)

## 5. Context、会话历史与检索

会话历史、模型上下文与原始资料由各自组件维护。

| 类型 | 责任 |
| --- | --- |
| Agent State | 保存当前运行需要的小型结构化状态 |
| LLM Context | 保存本次模型调用实际可见的临时内容 |
| Checkpoint | 保存恢复执行所需的检查点 |
| Artifact Store | 保存文件和中间产物。其他组件使用带归属和修订号的 [`ResourceRef`](../../src/personal_agent/kernel/contracts/resource.py) 引用资源 |
| Conversation Journal | 从已提交的会话记录恢复当前任务所需历史 |

Context 按 `Visibility -> Requirement Retrieval -> Semantic Selection -> Budget Materialization` 处理。权限和作用域过滤必须早于语义召回；检索命中不会自动把内容提升为 canonical fact。权限、物化和恢复契约见 [Context 工程](../topics/context-engineering.md)。

## 6. 工具、MCP 与智能体

一次工具调用从本轮能力投影和模型请求开始，经参数、权限与预算检查后执行，回执交回会话。业务交付检查由对应结果契约决定。模型看到的 Tool Schema 从注册定义与当前能力集合物化；资源读取按身份过滤，工具调用由 Admission/Gateway 授权，投影不代表获准执行。

[MCP 来源](../../src/personal_agent/orchestration/mcp_bindings.py)根据部署映射发现并绑定工具。`AgentRuntime` 持有连接的资源栈，将来源交给工具装配入口。外观统一转发关闭。来源负责目录刷新，并根据失败类型重连、等待凭据或停止重试。会话按主体和渠道投影工具。网关核对授权，工作区写入另由所属用例处理确认和回执。[接入契约](../mcpDesign/README.md) · [工作区授权](../adr/0076-session-workspace-sandbox.md)

主会话与每次本地子激活各自装配一份 `SessionTools`。它按原授权绑定和当前轮次生成工具能力、动作声明与指引，调用前重查权限。宿主管理共享连接器，执行网关独立核对身份和授权。部署选择的具名预设在首次派工时绑定到子会话，续发和领取都要匹配。[ADR 0079](../adr/0079-agent-tool-presets.md)

会话保存用户选择的沙箱模式。工作区能力按照部署上限解析实际目录权限，并在直接文件、Bash 和审批派发时用同一个执行锁复核。Bash 持有进程与运行事实，工作区持有任务盘和文件观察版本。[工作区授权](../adr/0076-session-workspace-sandbox.md)

本地 Agent Team 以认证主体和根会话标识定位共享任务板。独立的 SQLite 任务修订账本保存成员提交的任务变化，Conversation 从中读取当前图。子会话和激活仍由现有委派系统拥有，团队不另建成员名册。[ADR 0078](../adr/0078-agent-teams.md)

[外部智能体网关](../../src/personal_agent/agents/gateway.py)按 `DelegationGrant` 执行委托。[子运行记录](../../src/personal_agent/kernel/contracts/agent.py)保存定义、状态投影、产物索引和子运行事件。取消和超时分别记录为 `cancelled` 与 `timed_out`。父任务仍须按交付契约判断结果是否满足用户目标。

## 7. 模型与服务提供方边界

模型调用共用 [`StructuredModelClient` 契约](../../src/personal_agent/capabilities/contracts/model.py)。会话主决策通过 `SessionModelCatalog` 获取绑定本步骤的 `PreparedModelCall`。固定的结构化调用按 `StructuredConfig.output_transport` 选择 `StrictJsonSchemaAdapter` 或 `JsonObjectStructuredAdapter`，请求也可指定 `native_tool` 或 `prompted_json`。输出由请求声明的类型契约校验。

[模型适配器](../../src/personal_agent/infra/structured_model.py)负责工厂、SDK 调用、协议修复与追踪装配。[响应解析](../../src/personal_agent/infra/model_response.py)统一处理响应结构、流内容、原生工具调用和用量。[横切机制](cross-cutting.md#2-模型调用的实际组合)说明准入、物理派发、失败分类与重试的具体顺序。配置及默认参数见[环境说明](../env.md)。

GPT Researcher 在独立进程中运行，不会继承主工程的 `STRUCTURED_OUTPUT_TRANSPORT`。远端 `choose_agent()` 的自由文本 JSON 处理属于 GPT Researcher 调用边界，不能通过切换主工程 Adapter 修复。

## 8. 持久化、恢复与观测

PostgreSQL 保存工具治理、策略审计、委派运行与轨迹。会话修订、模型调用原件和文件产物分别由对应的存储组件持有。

组合根为 Conversation 配对装配 `SqliteInteractionJournal` 和 `FileModelInvocationOriginals`。SQLite Journal 持有 Session、Turn、冻结前驱、修订事务及补充指令队列。资源组件从已提交记录投影当前任务的可见输入。工具准入冻结已接纳请求，工作区编辑、Bash 和检索实验通过各自的执行记录绑定命令、执行事实与回执。模型调用记录按轮次与调用保存原件，再向同一 Journal 提交引用与用量。[Conversation 代码入口](code-map.md#2-从功能进入代码) · [会话职责决定](../adr/0054-session-run-step-journal.md#存储启用与验收)

待确认命令及副作用回执沿所属业务入口恢复。普通 MCP 写调用在派发前登记，恢复时缺少结果的已登记写调用生成未知回执，交回原轮次的模型决策。 [MCP 派发与恢复](../mcpDesign/README.md#普通-mcp-写调用的进程恢复)

会话锁内，Journal 复用同一主体、会话和修订下已校验的当前轮与前驱。数据库在每次读取时确定实际修订，释放会话锁后释放该次解码视图。轮内修订以增量提交，首次提交最终消息时保存完整快照，恢复时从最近快照重建所需修订。[读取机制与验收](../optimization/to_verify/conversation-loop-boundaries.md#轮内增量修订)

恢复已派发操作时复用原命令和执行记录。缺少确认回执时，由对应业务协议决定能否重试。观察游标只表示已读位置，不能据此重新派发工具或确认副作用。

| 坐标 | 范围与用途 |
| --- | --- |
| `seq` | 同一主体、会话的提交序号。用于读取输入、轮次、目标等变更 |
| `revision` | 一个轮次的修订号。多个步骤可在同一修订中读到，后台状态变化也可以沿用已有修订 |
| `step_no` | 一个轮次内的主决策序号。核验意见按主体、会话、源轮次和该序号定位 |
| `invocation_id` 与 `attempt_id` | 分别定位逻辑模型调用和物理尝试，供原件恢复、预算核对及传输诊断使用 |

[会话提交事务](../adr/0074-session-append-transaction.md) · [会话观察](../adr/0068-web-session-observation.md) · [模型调用恢复](../adr/0073-model-request-recovery.md)

## 9. 当前不变量

事实归属、唯一写入口与依赖方向由 [ARC](../devSpec/architecture-ownership.md)约束；Proposal、准入、执行和完成的边界由 [EXE](../devSpec/agentic-execution.md)约束；跨层类型和 Prompt 契约由 [COD](../devSpec/code-structure.md)约束。这些是维护门禁，具体实现与差异按上文和代码地图核对。

## 10. 当前证据边界

- 从代码可以确认各阶段的控制权和已装配的消费者。观察者读到轮次终态，只能证明该轮已经结束。
- 后台工作限于已装配的会话推进、委派和作业能力。涉及外部资料的任务仍需按用户可见结果验收。
- 定向 E2E、Offline Eval 和历史回归只支持已声明范围；当前发布资格须绑定目标代码与完整产品矩阵。单元测试按 [QLT](../devSpec/quality-security.md#1-测试职责与覆盖)停用。

会话事件的顺序、扩展组合和状态释放已有[运行策略和会话投影回放](../optimization/completed/event-runtime.md)。完整产品结果与发布资格分别查阅[公开数据集评测](../evals/README.md)和[运行与发布](../evals/04-running-and-release.md)。未闭环事项见[候选索引](../optimization/to_verify/README.md)。
