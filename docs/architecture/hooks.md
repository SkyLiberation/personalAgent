# Agent、Capability、Session 事件与宿主回调

Agent 负责一次驱动中的步骤和请求策略，Capability 负责模型、工具和文件调用阶段，Session 从 Journal 投影已提交事实。三域可以按轮次和调用标识关联，各自保留执行顺序与失败语义。[架构位置](core-architecture-current-state.md#33-会话事件在架构中的位置) · [ADR 0084](../adr/0084-event-runtime.md)

运行阶段区分只读广播、顺序决策和单次执行包装。生产策略在各自业务边界注册，观察者无权替代强制检查。Session 的事件位置在同一轮内递增，重建仍以 Journal 为准。

## 按用途选择入口

| 需要做什么 | 应用入口 | 对执行的影响 |
| --- | --- | --- |
| 观察当前驱动与能力调用 | [`AgentRuntime.observe_live()`](../../src/personal_agent/orchestration/runtime.py) | 受信宿主按认证主体绑定，接收实时元数据 |
| 读取用户原话、工具证据或终态 | [`AgentRuntime.project_session()`](../../src/personal_agent/orchestration/runtime.py) | 订阅期内调用 [`LifecycleReader.poll()`](../../src/personal_agent/application/conversation/observation/lifecycle_reader.py)，逐个隔离观察者异常 |
| 在下次请求中附加核验意见 | [`DecisionExtension`](../../src/personal_agent/application/conversation/agent_events.py) | 同步处理新增事实，构造可见历史时按原步骤查询意见 |
| 在提交答复前检查还有没有补充 | [`TurnStopping`](../../src/personal_agent/application/conversation/agent_events.py) | 同步通知，补充仍通过正式输入入口提交 |
| 测量请求容量、压缩历史或处理窗口拒绝 | [`ConversationContextHooks`](../../src/personal_agent/application/conversation/request_hooks.py) | 在构造或恢复模型请求时运行 |
| 恢复页面、展示输入队列和当前轮次 | [`SessionObservation.frame()`](../../src/personal_agent/application/conversation/observation/session_observation.py) | 只读快照和增量，协议见 [Web SSE](../api.md#sse-响应) |

## Agent 与 Capability 的即时通知

[AgentEvents](../../src/personal_agent/application/conversation/agent_events.py) 由主会话服务创建，活动范围是一次 `TurnLoop.run()`。同一轮可暂停后重新驱动。能力层的 [CapabilityEvents](../../src/personal_agent/capabilities/events.py) 由组合根注入，调用方提供 `ExecutionScope` 和原有调用标识，能力模块无需导入会话循环。

| 事件 | 发出位置与含义 |
| --- | --- |
| `agent/status` | 开始驱动为 `running`，返回时报告交付或等待状态。控制流中断分别为 `steered`、`pending`、`blocked`，其他异常为 `error` |
| `agent/error` | 异常逸出驱动时只通知异常类型，随后报告错误状态并继续抛出。正常返回的 `failed` 交付由状态表示 |
| `agent/created`、`agent/disposed` | 每次驱动分配一个 `activation_id`，无论正常返回、暂停还是异常都释放。恢复同一轮会产生新的驱动标识 |
| `agent/inbox/claimed` | Journal 实际领取一条补充后报告所属步骤。排队、撤回和后续轮输入的状态见 Web 提交索引 |
| `agent/pre-step` | [主循环](../../src/personal_agent/application/conversation/turn_loop.py)领取补充并检查预算后，尝试启动新步骤。待处理的原调用和已付费响应优先恢复 |
| `agent/request`、`agent/request-error` | 新步骤准备请求时给出步骤与调用标识。主决策遇到 `ConversationFailure` 时报告原因，窗口拒绝仍可交给恢复策略 |
| `agent/assistant-stream` | 主模型每次流式传输尝试的首个有效增量，只给出调用、尝试标识和分片序号 |
| `agent/turn-stopping` | 普通 Web 用户轮到达终答前检查时报告候选所在步骤，提交仍可能被新输入打断 |
| `tools/change` | 驱动内主模型首次看到的工具目录以及后续有序名称和目标绑定变化，只公开本次调用标识和工具数 |
| `tools/execute`、`tools/post-execute` | 每次进入派发阶段前报告尝试序号。逻辑调用返回前检查结果一次，拒绝也经过检查。尝试可以在实际执行前超时 |
| `tools/pre-execute`、`tools/result` | [工具网关](../../src/personal_agent/governance/gateway.py)一次逻辑调用的入口与出口。入口在网关校验前，失败返回也有结果。调用标识关联原生声明 |
| `llm/request`、`llm/result` | [注册模型调用](../../src/personal_agent/application/conversation/model_calls.py)进入和离开 `generate`，用 `invocation_id` 关联。原件恢复直接返回时不发。物理发送和重试见[传输 Hook](#模型传输-hook) |
| `fs/read/start`、`fs/read/result`、`fs/edit/start`、`fs/edit/result` | [工作区文件端口](../../src/personal_agent/application/workspace/files.py)实际读取或编辑，以工具调用标识关联。版本观察、恢复已有回执和其他文件系统操作不在此范围 |

能力的入口为 `start`，出口为 `returned`、`failed` 或 `raised`。`failed` 表示返回失败结果，`raised` 表示调用抛出异常，包含上层要处理的重试信号。执行、检查与目录变化分别使用 `executing`、`checking` 和 `changed`。只有网关审计和业务回执能说明执行器是否实际进入与结算。

[订阅管理](../../src/personal_agent/kernel/subscriptions.py)按实例和注册顺序维护绑定。每次通知按当时的快照逐个执行，回调期间不持有注册锁。解绑影响之后的快照。即时观察在生产线程执行，慢监听器会增加耗时，异常按观察者隔离。Web 观察要求主体匹配且入口仍获准，排除子会话与独立 Run。即时通知不重放，跨线程没有全局顺序。

### 工具执行策略

[`ToolGateway`](../../src/personal_agent/governance/gateway.py)持有授权、批准绑定、参数校验、重试和审计。受信装配向 `ToolExecutor` 注入 [`ToolPolicies`](../../src/personal_agent/governance/tool_pipeline.py)，每次尝试先检查截止时间和限流，再顺序执行附加守卫。首个拒绝终止本次调用。

包装器按绑定顺序嵌套，只能在当前线程同步委托一次。未委托或派发前策略失败按 `not_executed` 返回。已执行后包装失败保留原始回执并停止重试，底层已失败时保留原失败分类。结果契约先校验，附加检查只读取成功结果的副本。成功结果被拒绝时单独记入审计，调用方收到 `invalid_result`。超时且尚未结算的调用保留未结算标识。普通观察者没有委托、改写或批准权限。

## 轮次事件的当前归属

[`TurnLifecycle.advance()`](../../src/personal_agent/application/conversation/session_events.py)按认证主体、会话和轮次维护消费位置。`seq` 从 1 开始，在同一轮内连续递增。用 `(scope, seq)` 识别事件。`revision` 是读取坐标，整轮重建时可能不同。过滤保留原位置，订阅子集可见跳号。决策与观察独立推进。

| 事件 | 产生条件与顺序 |
| --- | --- |
| `turn/start` | 首次读取已登记的轮次时发出一次。恢复原轮沿用原标识 |
| `user/message` | 有初始用户原话时紧随轮次开始发出。已领取的补充按 `after_step` 插入，值为 0 时在第一步之前，其余在对应步骤结束之后 |
| `step/start` | 已结算主步骤的步骤号、修订号和可用的原始开始时刻。实时准备看 `agent/pre-step` |
| `assistant/message` | 助手可见文字、有序调用标识及可用的组装时刻。文字可以为空，排除推理字段 |
| `tool/call` | 按声明顺序给出标识、函数名和参数。`source_seq` 指向助手消息。`paired` 有配对结果，`rejected` 有明确拒绝，`accepted` 和 `deferred` 来自控制动作处置，`unpaired` 表示缺少配对依据 |
| `tool/result` | 只发已配对的工具结果，紧随对应调用。`source_seq` 指向调用，`status`、`dispatch_settled` 和受限结果文本保留执行状态。派发前拒绝不生成结果 |
| `step/end` | 本步的工具结果发完后发出。没有工具结果的有效主步骤也会收尾。辅助调用、被替换的调用、尚未消费的决策不计入 |
| `turn/end` | 观察读取端确认终态后发出，`disposition` 为 `answer`、`limitation` 或 `failed`。答复候选和等待状态均不触发 |

[`InteractionTrace.settled_after()`](../../src/personal_agent/application/conversation/models.py)根据上次结算的步骤号选择新增决策。[原生交换配对](../../src/personal_agent/application/conversation/model_history.py)按实际调用归属关联结果。并行工具的完成先后不改变事件顺序。工具、步骤和终态事件中的 `revision` 指向本次投影读取的轮次修订。一次读取可以补发多个步骤，它们可以共用同一修订号。

### 观察读取与恢复

1. [`AgentRuntime.project_session()`](../../src/personal_agent/orchestration/runtime.py)在进入和每次轮询时鉴权，只读主体的 Web 根会话。退出释放消费者与位置，关闭后拒绝轮询。`observe_live` 和 `project_session` 均可用 `EventSelection` 对会话、轮次和事件名取交集，不能扩大权限。
2. [SQLite 读取实现](../../src/personal_agent/infra/storage/sqlite_session_observation.py)通过 `LifecycleSource` 提供会话最新提交序号和分页结果。它与 Web 观察共用 [`SessionCommit` 和 `TurnChange`](../../src/personal_agent/application/conversation/observation/session_observation.py)。每页在同一读事务中筛选影响生命周期的引用，按提交顺序读取相应修订。读事务结束后才调用观察者。一个观察者抛错会被记录，其余观察者继续消费。读取某个会话失败时，读者处理其余会话后汇总错误。
3. [轮次活动事实](../../src/personal_agent/application/conversation/observation/activity.py)优先采用最终消息的状态。没有最终消息且没有待处理交互时，未应用的工作区回执或后台等待关闭也可形成限制结果。等待答复、审阅、审批或后台结果期间保留轮次位置。后台状态可在轮次修订号不变时结束，读者仍按会话提交序号处理。
4. 读者保存每个会话已读的提交序号、已结束的最大轮次号及尚未结束的轮次位置。提交序号不连续时从当前时间线重建，跳过已处理的终态。终态后释放单轮位置。新读者从头读取，跨进程去重由消费者负责。观察者异常不会触发单独重投。

Web 的[提交提示](../../src/personal_agent/infra/storage/sqlite_session_observation.py)只唤醒等待读取的订阅者，提示本身不携带状态。[页面观察路由](../../src/personal_agent/adapters/web/routes/conversation.py)先订阅再读，按签名游标获取 `snapshot` 或 `changes`。提示丢失时，路由会在超时后再查。评测读取端直接轮询提交索引，二者独立推进。

### 决策准备与终答前检查

[`ConversationService`](../../src/personal_agent/application/conversation/service.py)创建 [`AgentEvents`](../../src/personal_agent/application/conversation/agent_events.py)，将同一实例交给轮次循环、请求构造和交付阶段。每个服务持有独立的 Pluggy 管理器。部署插件在 `PluginContribution.extensions` 声明主会话扩展，宿主可通过 `AgentRuntime.bind_agent_extension()` 临时绑定。两者共用同一组阶段签名，均按登记顺序执行。守卫取首个非空决定，决策反馈合并全部返回值。同一实例重复绑定会失败，退出绑定时注销。同步错误向调用方传播。只读观察者仍逐个隔离错误。

- **驱动资源。** `Activation` 进入时返回清理函数，退出时逆序释放。同步扩展按类型指定阶段，`EventSelection` 只限定会话和轮次。此入口仅供受信宿主使用。
- **准备下一次决策。** [`TurnLoop`](../../src/personal_agent/application/conversation/turn_loop.py)先恢复已有调用。存在未消费的主决策时沿原调用接续。准备新请求前，先让每个决策扩展按自己的位置消费已提交事实，再领取补充。如果新增了补充，立即推进到领取后的修订。没有下一次决策时不补做核验，决策扩展也不接收 `turn/end`。
- **决定是否启动。** [目标轮次策略](../../src/personal_agent/application/conversation/session_goal.py)复核目标归属。`StepGuard` 可查看当前步骤边界已经领取的补充，先返回 `block` 的处理器阻止新决策。恢复和终答守卫仍独立执行。
- **构造模型输入。** [历史投影](../../src/personal_agent/application/conversation/model_history.py)只为仍含可见结果的原生交换查询 `feedback(scope, step)`。多份意见按绑定顺序并入 `runtime_feedback`，随后由[请求构造器](../../src/personal_agent/application/conversation/decision_request.py)参与请求计量和登记。重复构造只读取既有意见。Journal 成功提交终态后释放该轮的决策位置，事务回滚保留位置。评测扩展按会话保留跨轮仍需使用的核验历史和反馈。
- **提交答复。** [`FinalDelivery.submit()`](../../src/personal_agent/application/conversation/final_delivery.py)在普通 Web 用户轮的答复候选通过适用检查后调用 `before_answer(event)`。每次调用前都检查补充队列，有新输入就跳过余下通知。[Journal 提交守卫](../../src/personal_agent/application/conversation/journal.py)再次检查并发补充，若有未接续输入则保留候选并继续原轮。只有实际提交终态后，观察者才能读到轮次结束。

例如，助手在同一步先声明工具 A 再声明工具 B，B 先返回。能力观察者可以先收到 B 的 `tools/result`。如果两次调用都已配对，步骤结算后，Session 依次给出 A 的声明与结果、B 的声明与结果，最后给出 `step/end`。决策准备可以直接读取这些事实。

## 评测 Hook 接入

[共用启动器](../../evals/conversation_http.py)通过 `product(..., plugins=(...), observers=(...))` 选择两类能力。`web-settings.json` 记录实际插件配置与观察者。选择评测扩展时，启动器在 `extension-sources.json` 保存插件包和观察代码的 SHA-256。未选择时不加载评测扩展。

| 选择 | 消费位置 | 生命周期 |
| --- | --- | --- |
| `observers=("timeline",)` | [时间线](../../evals/event_timeline.py)同时接收即时通知和轮询事件，记录顺序、身份与时刻，排除用户文字、推理和参数 | Web 退出时先排空[观察线程](../../evals/session_observers.py)，再解除订阅 |
| `observers=("analysis",)` | [独立采集](../../evals/data_analysis_verifier.py)按轮累积工具结果，在步骤结束时输出证据 | 只读订阅，不影响下一步决策 |
| `plugins=("analysis-feedback",)` | [闭环核验器](../../evals/data_analysis_loop_hook.py)通过注入的配置和提示模板创建核验客户端，在下一次请求前提供[反馈](../context/data-analysis-verifier.md) | 宿主装配并释放同步决策扩展，与独立分析互斥 |
| `plugins=("dynarev",)` | [终答前通知](../../evals/plugins/pa_eval_plugins/dynarev.py)通知[评测器](../../evals/DynaRev/browser.py)，由评测器决定是否提交补充 | 仅启用上游终答触发机制时注册 |

工具与同步扩展均由[评测包](../../evals/plugins/pyproject.toml)登记命名工厂。异步补读可能晚于即时通知，分析同一次工具调用时按会话、轮次和调用标识关联。[运行说明](../evals/04-running-and-release.md#评测-hook-装配) · [回放证据](../optimization/completed/event-runtime.md)

## 模型请求准备与历史压缩

[请求准备契约](../../src/personal_agent/application/conversation/request_hooks.py)由 Agent 在登记新请求前分发。Pluggy 对 `prepare_decision` 和 `recover_overflow` 分别按绑定顺序取第一个非空投影。无人处理准备时直接构建和测量，无人恢复时保留原失败。[会话提供方](../../src/personal_agent/orchestration/providers.py)为主会话提供压缩工厂，[`bind_history_context()`](../../src/personal_agent/application/conversation/history_compaction.py)将下列操作绑定到同一压缩器。

| 操作 | 职责 |
| --- | --- |
| `requests` 中的 `prepare_decision` | 用同一构造器和容量计量检查请求，必要时验证裁剪或摘要候选 |
| `read_history` | 读取当前有效的消息、工具交换和附加上下文 |
| `validate_history_resource` | 校验历史原件引用 |
| `overflows` 中的 `recover_overflow` | 在模型拒绝超出窗口的请求后验证缩减结果，供原步骤恢复 |

Journal 保存历史替换、检查点和用量，Artifact 保存原件。评测核验器维护独立历史。[主循环历史契约](../context/agent-loop.md#3-角色历史与压缩边界) · [核验历史压缩](../context/data-analysis-verifier.md#核验历史压缩)

## 会话入口与宿主回调

- [CLI](../../src/personal_agent/adapters/cli/main.py)通过 `on_registered(turn_id)` 保存恢复标识。[会话服务](../../src/personal_agent/application/conversation/service.py)在新轮写入后通知调用方。重复提交匹配已有轮次时也可返回原标识。
- [Web 应用](../../src/personal_agent/adapters/web/api.py)通过 FastAPI 的 `lifespan` 调用 [`WebAppContext`](../../src/personal_agent/adapters/web/context.py) 的启动和退出方法。宿主启动会话服务及飞书监听，退出时排空飞书消息并释放运行资源。

## 模型传输 Hook

[模型适配器](../../src/personal_agent/infra/structured_model.py)为一次物理尝试装配 [HTTPX 回调](../../src/personal_agent/infra/model_transport.py)。`request_hook` 建立请求内观测状态，`trace` 记录传输阶段和失败，`response_hook` 记录响应头并包装响应体以观察接收进度。它们通过 `attempt_id` 关联诊断。调用准入、响应原件、重试与计费见[模型调用组合](cross-cutting.md#2-模型调用的实际组合)。
