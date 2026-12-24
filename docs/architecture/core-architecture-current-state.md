# personalAgent 当前核心架构

## 1. 核心判断

personalAgent 以会话主循环推进任务。模型提出工具调用或答复，应用层检查权限、预算与当前状态，执行方返回回执。会话日志（Journal）提交轮次修订。工具成功、子任务结束和产物生成分别证明对应的执行事实。整体交付还要满足[任务结果契约](../topics/verification-and-completion.md)。

## 2. 分层与依赖方向

[架构规范](../devSpec/architecture-ownership.md#5-依赖方向与模块职责)规定依赖方向为 `Interface -> Application Capability -> Domain/Product Aggregate`。应用层通过接口（Port）调用外部服务，装配层注入实现。[核心插件目录](code-map.md#八个核心插件的源码入口)按职责组织，插件内的应用逻辑、宿主装配和协议适配分别遵循对应层的依赖约束。沿会话链路可以看到三处实际分工。

- **入口与装配。** Web 会话入口使用 [api-session-controller](../adr/0124-session-controller.md)，CLI 和飞书通过 `AgentService` 访问运行系统。`AgentRuntime` 创建部署容器并负责入口授权和宿主协调。[Agent 插件](../adr/0106-agent-lifecycle.md)校验预设，管理主、子驱动和活跃登记。[agent-loop 插件](../adr/0107-agent-loop.md)注册主、子会话工厂，管理输入、唤醒与模型步骤。[tools 插件](../adr/0108-tool-steps.md)管理工具注册表、步骤声明和批次执行。[其余五个核心插件](../adr/0094-core-runtime-plugins.md)分别管理模型调用、提示组装、数据持久化、会话投影和会话恢复。[装配关系](code-map.md#3-正式入口与装配)
- **业务事实。** `ConversationService` 协调轮次和交付，工作区、委派、产物等用例各自维护领域规则。查找具体规则时从[业务模块及共享契约](code-map.md#1-逻辑角色与实际包)进入。
- **执行与读取。** 模型适配器、工具网关和存储实现返回各自的调用或提交结果。页面与观察者从已提交事实生成视图，执行恢复读取原记录。

## 3. 正式入口与对话主链

各渠道通过 [`ConversationService`](../../src/personal_agent/application/conversation/service.py) 推进对话。Web 的输入受理、执行和页面观察分开进行。

| 入口 | 何时开始或继续执行 |
| --- | --- |
| [Web 会话输入](../../src/personal_agent/adapters/web/routes/session_inputs.py) | `POST /api/sessions` 创建空会话，`POST /api/sessions/{session_id}/inputs` 提交输入并取得回执。入队后，`agent-loop` 插件通过 [`SessionDrive`](../../src/personal_agent/plugins/core/agent_loop/host/drive.py) 仲裁待处理工作。后续任务由 `respond()` 开启新轮，同轮补充由原轮领取 |
| [CLI](../../src/personal_agent/adapters/cli/main.py)、[飞书](../../src/personal_agent/adapters/feishu/service.py)和 Web 显式恢复 | 经 [`AgentService.converse()`](../../src/personal_agent/orchestration/service.py) 和 [`AgentRuntime.converse()`](../../src/personal_agent/orchestration/runtime.py) 进入 `respond()`。恢复时带上原轮次标识 |
| [Web 页面观察](../api.md#sse-响应) | 读取已提交的会话视图。断线后可以续读，执行恢复另走原轮的 `/resume` 或宿主恢复路径 |

### 3.1 会话主循环的职责

1. **登记或恢复。** [会话服务](../../src/personal_agent/application/conversation/service.py)在会话写锁内检查身份、输入和已有轮次。重复提交须匹配原记录。续聊按冻结的前驱修订读取历史。
2. **确定接续位置。** [轮次循环](../../src/personal_agent/plugins/core/agent_loop/turn_loop.py)先恢复未完成的工具批次，再按[轮次策略](../../src/personal_agent/plugins/core/agent_loop/turn_policy.py)决定继续、收尾或停止，接续已登记的主调用。准备新决策时，[同步扩展](hooks.md#决策准备与终答前检查)先消费已结算事实。领取补充后，扩展再读取新增事实。仍有效的答复候选可以直接进入交付检查。
3. **请求模型决策。** 新步骤通过[预设资源策略](../adr/0088-budget-plugin.md)和步骤守卫后，[请求构造器](../../src/personal_agent/plugins/core/agent_loop/decision_request.py)组合可见历史、工具声明与反馈。[步骤准备器](../../src/personal_agent/plugins/core/agent_loop/requests.py)区分新步骤、冻结请求恢复和超窗替换。[主决策](../../src/personal_agent/plugins/core/agent_loop/model_decision.py)负责派发、解码和提交结果。响应同时含工具调用和正文时，优先处理调用。
4. **执行与结算。** [工具批次](../../src/personal_agent/plugins/core/tools/batch.py)协调控制操作与业务调用。[工具执行入口](../../src/personal_agent/plugins/core/tools/execution.py)处理准入、审批和恢复。[调度器](../../src/personal_agent/plugins/core/tools/scheduler.py)在并发上限内为相邻的并行调用补位。独占操作等待前面的调用结束，未结算或异常时停止补位并收取已启动调用的结果。[步骤结算](../../src/personal_agent/plugins/core/agent_loop/step_settlement.py)在最新修订上合并回执、用量和调用处置。[控制工具](../../src/personal_agent/plugins/core/tools/control_tools.py)返回拒绝反馈或处置及对应变更。待办按任务从已提交的版本读取，轮次工作集不另存一份。
5. **检查交付。** [交付阶段](../../src/personal_agent/application/conversation/final_delivery.py)按[交付策略](../../src/personal_agent/application/conversation/delivery_policy.py)先检查后台工作和计划审阅。通过后持久化候选，再按[原部署绑定](../../src/personal_agent/application/conversation/execution_profile.py)验证证据。恢复已交付答复时复核相同要求。需要补做时，反馈交回主循环。普通 Web 用户轮在提交答复前可运行同步扩展。若提交时仍有未接续的补充，[Journal](../../src/personal_agent/plugins/core/session_data/journal.py)阻止提交，原轮继续推进。模型也可通过 `control_report_turn_status` 报告限制或失败。

### 3.2 会话、运行与主决策的现状

| 要定位的对象 | 标识与适用范围 |
| --- | --- |
| 会话（Session） | 认证主体和 `session_id` 共同确定会话。主会话头在创建时绑定主预设，见[预设校验](code-map.md#受信任模块装配) |
| 轮次（Turn） | [`InteractionTrace`](../../src/personal_agent/application/conversation/models.py) 保存 `turn_id` 和前驱引用。同轮补充、确认和恢复沿用原标识。`revision` 标记该轮的一个已提交版本 |
| 步骤（Step） | `step_no` 标记轮内的一次主模型决策。窗口恢复可以在同一步登记替换调用 |
| 模型调用与尝试 | `invocation_id` 定位逻辑调用，`attempt_id` 区分物理尝试。原件与用量按[调用记录](../../src/personal_agent/plugins/core/session_data/model_invocations.py)关联 |

同一轮次可以经历多次驱动。[AgentLifecycle](../../src/personal_agent/plugins/core/agent/lifecycle.py) 按主体和会话登记唯一活跃 Agent，每次进入循环分配独立的 `activation_id`。退出时先释放扩展并注销，再用原始[激活句柄](../adr/0114-agent-identity.md)通知观察者。会话提交和轮内事件另有各自的[顺序坐标](#8-持久化恢复与观测)。

### 3.3 会话事件在架构中的位置

主循环通过 Journal 记录模型调用、工具结果和交付。评测扩展可以核验已结算的交换，页面独立展示会话变化。下图的实线表示执行和提交，虚线表示读取、投影或可选反馈。

```mermaid
flowchart TD
    Loop["会话主循环"] --> Agent["Agent 步骤策略"]
    Agent --> Request["请求准备与历史策略"]
    Agent -.-> Live["即时观察"]
    Model -.-> Capability["Capability 调用进度"]
    Tools -.-> Capability
    Capability -.-> Live
    Request --> Model["模型决策"]
    Model --> Tools["工具准入、执行包装与结算"]
    Model --> Delivery["答复候选与交付检查"]
    Tools --> Journal["Journal 提交轮次修订"]
    Model --> Journal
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

Agent 通知反映一次驱动的进度，Capability 通知反映现场调用。Session 事件从已提交修订按需投影。决策扩展与独立观察者各自维护读取位置。事件顺序、同步策略、异常隔离与释放见[事件与宿主回调](hooks.md#按用途选择入口)。

## 4. 后台持续运行边界

[AgentLoop](../../src/personal_agent/plugins/core/agent_loop/host/coordinator.py)接收宿主提供的任务来源，用[同一个调度器](../../src/personal_agent/plugins/core/agent_loop/host/scheduler.py)管理后台恢复和 Goal 续轮。每个主体的同一会话最多有一个后台驱动，运行中的唤醒在退出后合并复查。详见 [ADR 0115](../adr/0115-loop-scheduling.md)。`agent-loop` 插件的 [SessionDrive](../../src/personal_agent/plugins/core/agent_loop/host/drive.py) 通过 [SessionStore](../../src/personal_agent/plugins/core/session_store/store.py) 进入会话，和主轮、子轮收尾共用写锁管理。在锁内，[session-data](../../src/personal_agent/plugins/core/session_data/plugin.py) 从同一快照取得尾轮和队首。会话插件先[登记并发布本次会话](../adr/0112-session-lifecycle.md)，再由 `Agents` 核对预设。驱动退出后释放最外层会话资源。历史查询通过[只读快照](../../src/personal_agent/plugins/core/session_data/persisted/reader.py)读取已提交修订，不占用会话写锁。详见 [ADR 0099](../adr/0099-session-services.md)。

`session-store` 按当前写入线程、认证主体和会话 ID 登记活跃实例。同线程嵌套复用同一实例。最外层退出时先注销实例，再释放写锁。跨线程使用、已退出或同名重开后的旧句柄均会被拒绝。用户续轮、Goal 和后台结果轮通过 `Session.delivered_history` 取得可接续的消息。交付视图必须对应原轮，待答、待审或执行未结算时不能接续。原始修订与前驱绑定由数据层在事务内校验。详见 [ADR 0104](../adr/0104-session-store.md)。

[会话消息视图](../adr/0123-session-surface.md)按步骤读取。`Session.surface` 检查当前租约与归属，按任务选定的冻结轮次回放有效节点、摘要和裁剪。主循环用 `SessionSurface.derive_messages` 将本步系统提示、后台来源及已交付对话绑定到消息，再由 `project_loop_history` 处理摘要、原生工具交换、反馈和来源映射。[裁剪插件](../../src/personal_agent/plugins/context/compaction_tool_result_pruner/plugin.py)按长度裁剪可见工具结果，历史服务在达压或超窗时调用，提交后重测。授权诊断直接按请求绑定的修订回放，不要求活跃写入者。

[会话数据插件](../../src/personal_agent/plugins/core/session_data/plugin.py)在部署时把[物理存储契约](../../src/personal_agent/plugins/core/session_data/storage.py)装配为[轮次事务](../../src/personal_agent/plugins/core/session_data/transactions.py)。[修订服务](../../src/personal_agent/plugins/core/session_data/journal.py)、[后台回执](../../src/personal_agent/plugins/core/session_data/deferred_journal.py)和[用户答复](../../src/personal_agent/application/conversation/turn_interactions.py)共用 `TurnJournal`。提交时校验输入、前驱和修订，按同一事务更新恢复索引和会话事件。详见 [ADR 0118](../adr/0118-session-transactions.md)。

[输入服务](../../src/personal_agent/plugins/core/session_data/inputs.py)判断后续任务、轮中补充和被动上下文的接收条件。[步骤服务](../../src/personal_agent/plugins/core/session_data/steps.py)在预留主模型步骤时按[规划规则](../../src/personal_agent/application/conversation/plan_transitions.py)处理待生效选择，并冻结本步的模型和传输身份。[会话事务](../../src/personal_agent/plugins/core/session_data/persisted/facts.py)在同一视图核对事实，按会话追加一个批次。

[SessionDrive](../../src/personal_agent/plugins/core/agent_loop/host/drive.py) 在写锁内仲裁工作。原轮正在等待答复、审阅或审批时，先检查等待是否仍有效，后续任务留在队列中。原轮可恢复时，优先接续到期的模型重试、补充输入或该轮等待的结果。

处理完原轮后，驱动先检查排队任务，再处理其他可领取的后台结果。执行方保存回执，领取方可以是原轮、同源目标轮或独立结果轮。[后台回送](../adr/0064-continuable-agents-and-background-results.md)

[目标插件](../../src/personal_agent/plugins/interaction/goal.py)提供目标服务和命令，自动轮由会话驱动在用户任务之后尝试。该路径要求 Web 宿主启用会话 Goal，且主预设包含 `tool-goal`。用户命令与模型工具共用目标服务，自动推进受目标状态和版本约束。[会话 Goal](../adr/0066-session-goal.md)

## 5. Context、会话历史与检索

[任务历史](../../src/personal_agent/application/conversation/analysis_tasks.py)从冻结前驱和当前轮选择适用记录。[任务文件](../../src/personal_agent/application/conversation/task_files.py)核对本地父子激活，合并已共享的材料与当前分支自身的可读记录。[资源投影](../../src/personal_agent/application/conversation/resource_projection.py)将同一批文件提供给读取、搜索和 Bash 只读输入。文件原件由产物服务保存，其他组件通过带归属与修订的 [`ResourceRef`](../../src/personal_agent/kernel/contracts/resource.py) 引用。

[请求构造器](../../src/personal_agent/plugins/core/agent_loop/decision_request.py)把本次可见的内容交给模型。涉及检索时先按身份和范围过滤，再召回、选择并按预算组织材料。历史压缩会改变下一次请求中的可见内容，已提交的原始交换仍可按引用追溯。[可见性与授权](../topics/context-engineering.md#visibility-的定义与分层) · [历史压缩](hooks.md#模型请求准备与历史压缩)

## 6. 工具、MCP 与智能体

**工具范围。** [预设](code-map.md#受信任模块装配)决定服务能使用的插件和工具上限。`SessionTools` 从任务历史、当前目录和访问条件生成新步骤的可见声明。[工具插件](../adr/0120-tool-declarations.md)统一生成原生动作和各自的执行提示，系统提示插件只按可见动作选择指引。处理已封存的模型响应时，按原请求恢复 `ToolStep`，业务与控制调用共用同一份声明索引。[本地子会话](../adr/0092-child-tool-access.md)每次构建清单核验一次父任务，通信和任务板使用该次取得的父预设。准入和实际派发分别复核授权。[工具派发](../adr/0116-tool-dispatch.md)从同一个当前定义取得实现和结果契约。[MCP 来源](../../src/personal_agent/plugins/mcp/client/source.py)按部署映射发现工具并刷新目录，连接由部署容器管理。[客户端插件](../adr/0119-mcp-client.md)分别提供通过校验的执行结果与模型正文，工具插件按展示字节决定内联和卸载。[工具契约](../topics/tools.md) · [MCP 接入](../mcpDesign/README.md)

**交互与授权。** 澄清问题、计划审阅和操作审批在页面上共用 `pending_interaction`。用户决定绑定原轮和请求。计划状态保存方案及逐版决定，Todo 记录进度。[沙箱宿主插件](code-map.md#工作区与作业)在授权会话的锁内复核文件、进程与审批权限。普通共享目录可并行执行，任务盘、单写者与具名服务目录独占。实际执行由对应能力记录。[用户交互](../adr/0077-conversation-user-interactions.md) · [计划与进度](../adr/0075-plan-mode-and-todo.md) · [工作区授权](../adr/0076-session-workspace-sandbox.md)

**本地委派。** [子智能体插件](code-map.md#子智能体插件)按父预设登记可选成员，首次派工绑定子会话，续发和领取时核对绑定。同一 Web 主会话可在后续轮次继续符合条件的成员，每次激活单独核对当前父任务和可见资源。团队按认证主体和根会话共享[任务板](../adr/0078-agent-teams.md)。任务板维护依赖、认领与修订，成员激活和结果回送归委派服务。

**外部委派。** [外部智能体网关](../../src/personal_agent/agents/gateway.py)复核主预设已选成员的 `DelegationGrant` 与提供方绑定，向原目标执行委托，保存[子运行记录](../../src/personal_agent/kernel/contracts/agent.py)。提交结果不明时，重试受提供方查询能力约束。父任务根据实际结果判断交付。[GPT Researcher 调用链](../workflow/gpt-researcher-a2a-workflow.md)

## 7. 模型与服务提供方边界

[模型插件](../../src/personal_agent/plugins/llm/llm/plugin.py)为每个驱动提供[模型绑定](../../src/personal_agent/plugins/llm/llm/driver_models.py)。[目录](../../src/personal_agent/plugins/llm/llm/infra/catalog.py)管理路线与派发授权，[运行时](../../src/personal_agent/plugins/llm/llm/infra/runtime.py)准备调用，[模型生成](../adr/0117-llm-generation.md)管理单次传输、重试与协议解码，[调用协调器](../../src/personal_agent/plugins/core/agent_loop/model_calls.py)负责登记与核账。主会话的决策按步骤绑定选择，子会话和历史摘要使用部署固定模型。两类调用共用准备、授权、追踪和派发流程。调用原件由会话数据插件保管。[模型调用的实际组合](cross-cutting.md#2-模型调用的实际组合)

[模型调用组合](cross-cutting.md#2-模型调用的实际组合)说明两条路径的准入、追踪、派发、响应登记和重试。提供方参数见[配置绑定](../env.md#provider-选择与参数绑定)。

## 8. 持久化、恢复与观测

| 事实 | 存储与恢复入口 |
| --- | --- |
| 会话、轮次与输入 | [会话运行时](../../src/personal_agent/plugins/core/session_data/persisted/persistence.py)保存轮次修订、冻结前驱和输入队列。[JSONL 插件](../../src/personal_agent/plugins/session/session_persistence_jsonl/plugin.py)为每个会话单独追加日志，刷盘后发布内存视图并通知订阅者。见 [ADR 0118](../adr/0118-session-transactions.md)。[修订存储](../../src/personal_agent/plugins/core/session_data/persisted/revision.py)从快照与后续增量重建指定版本 |
| 模型请求、响应与传输记录 | [原件存储](../../src/personal_agent/plugins/session/session_persistence_jsonl/infra/model_originals.py)保存文件，Journal 登记引用与用量。恢复时先核对已有响应，再决定是否继续发送。[模型调用恢复](../adr/0073-model-request-recovery.md) |
| 文件与工具执行 | [产物服务](../../src/personal_agent/application/artifacts/service.py)保存文件及元数据。[各类持久工具记录](../../src/personal_agent/application/conversation/records/)绑定命令、派发与回执。已登记派发但缺少结果的普通 MCP 写调用按[未知结果](../mcpDesign/README.md#普通-mcp-写调用的进程恢复)交回原轮 |
| 治理与委派 | [部署提供方](../../src/personal_agent/orchestration/providers.py)使用 PostgreSQL 保存工具治理、策略审计和外部子运行。[子 Agent 运行时](../adr/0122-subagent-runtime.md)由父会话投影发现成员，PostgreSQL 保存创建绑定、单次激活、租约和回送确认，团队任务修订单独存入 [SQLite 账本](../../src/personal_agent/plugins/team/agent_team/infra/sqlite_journal.py) |

**读取时先区分两个 `seq`。** [`SessionCommit.seq`](../../src/personal_agent/plugins/core/session_data/commits.py) 在同一主体的会话内排序，覆盖输入、轮次、目标和私有扩展记录。Web 只返回公开条目，提交序号保持连续。[Session 事件的 `seq`](hooks.md#轮次事件的当前归属) 从每轮的 1 开始，按投影顺序编号。一次读取可以从同一 `revision` 投影多个事件。[投影订阅](hooks.md#注册会话投影)按完整提交比较选定状态，独立检查点只加速累计状态恢复。[业务插件](../adr/0121-projection-owners.md)各自解释投影。完整观察帧在同一读事务内恢复到固定提交位置，增量和生命周期只计算当前页。观察游标只用于续读。恢复执行需回到原轮及所属业务的回执。

[提交事务](../adr/0074-session-append-transaction.md) · [页面观察](../adr/0068-web-session-observation.md) · [事件回放证据](../optimization/completed/event-runtime.md)

## 9. 证据边界

本文说明源码中的职责和调用关系。轮次终态包含答复、限制和失败。用户目标是否达成、哪些场景已验证，分别查阅[核验与交付](../topics/verification-and-completion.md)和[评测归档](../evals/README.md)。
