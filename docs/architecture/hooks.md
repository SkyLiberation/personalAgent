# Agent、Capability、Session 事件与宿主回调

要看执行现场，订阅 Agent 和 Capability 的即时通知。要重建一轮对话，按提交记录读取 Session 事件。要影响下一步决策，使用显式的同步扩展。[架构位置](core-architecture-current-state.md#33-会话事件在架构中的位置) · [ADR 0084](../adr/0084-event-runtime.md)

## 按用途选择入口

| 需要做什么 | 应用入口 | 对执行的影响 |
| --- | --- | --- |
| 限制本轮和共享任务的资源 | [`ResourcePolicy`](../../src/personal_agent/application/conversation/resource_policy.py) | 预设必装的同步决策。检查新步骤、物理发送、工具派发和后台预留，拒绝时保留原执行事实 |
| 观察当前驱动与能力调用 | [`AgentRuntime.observe_live()`](../../src/personal_agent/orchestration/runtime.py) | 受信宿主按认证主体绑定，接收实时元数据 |
| 读取用户原话、工具证据或终态 | [`AgentRuntime.project_session()`](../../src/personal_agent/orchestration/runtime.py) | 订阅期内调用 [`LifecycleReader.poll()`](../../src/personal_agent/application/conversation/observation/lifecycle_reader.py)，逐个隔离观察者异常 |
| 提供系统指令或本步环境 | [`PromptProvider`](../../src/personal_agent/plugins/core/system_prompt/sections.py) | 预设通过 `prompt_providers` 声明，宿主通过 `runtime.system_prompt.bind()` 临时注册。每个提供方声明具名区块、条件和变量。每步捕获一次注册集合，按[分区规则](../context/systemPrompt.md#从预设到模型请求)组装，提供方异常会中止请求 |
| 在下次请求中附加核验意见 | [`DecisionExtension`](../../src/personal_agent/plugins/core/agent/events.py) | 同步处理新增事实，构造可见历史时按原步骤查询意见 |
| 在提交答复前检查还有没有补充 | [`TurnStopping`](../../src/personal_agent/plugins/core/agent/events.py) | 同步通知，补充仍通过正式输入入口提交 |
| 决定模型传输失败后的重试 | [`RequestErrorHandler`](../../src/personal_agent/capabilities/contracts/model_failure.py) | 受信模型插件以 `host_services` 注册。按部署顺序处理 `ModelRequestError`，返回重试计划、停止原因或交给下一项。观察者无法用通知触发重试。[调用顺序](cross-cutting.md#会话主决策和固定模型调用) |
| 测量请求容量、压缩历史或处理窗口拒绝 | [`ConversationContextHooks`](../../src/personal_agent/application/conversation/request_hooks.py) | 在构造或恢复模型请求时运行 |
| 恢复页面、展示输入队列和当前轮次 | [`SessionObservation.frame()`](../../src/personal_agent/application/conversation/observation/session_observation.py) | 只读快照和增量，协议见 [Web SSE](../api.md#sse-响应) |

## Agent 与 Capability 的即时通知

[AgentLifecycle](../../src/personal_agent/plugins/core/agent/lifecycle.py) 在调用 `TurnLoop.run()` 前向[活跃表](../../src/personal_agent/plugins/core/agent/registry.py)登记本次激活。先发出创建通知，再进入同步扩展。退出时逆序释放扩展，报告状态并撤销登记，最后用原句柄发送释放通知。主驱动共用一组即时观察者，每次子激活有独立的观察范围。发起方只标识这次驱动，跨线程委派继续显式传递父任务授权。同一轮暂停后可以再次驱动。[`CapabilityEvents`](../../src/personal_agent/capabilities/events.py) 根据调用方提供的 `ExecutionScope` 和调用标识发布通知。

受信任的宿主通过 `runtime.agents.get(principal, session_id)` 查询单个活跃实例，`list(principal)` 列出该主体当前的实例，`current_initiator()` 只返回调用链仍持有的活跃实例。通知内使用 `event.agent` 识别原激活。句柄不授予会话读取权限。按轮次恢复持久状态请使用会话投影。

| 事件 | 发出位置与含义 |
| --- | --- |
| `agent/status` | 开始驱动为 `running`，返回时报告交付或等待状态。控制流中断分别为 `steered`、`pending`、`blocked`，其他异常为 `error` |
| `agent/error` | 异常逸出驱动时只通知异常类型，随后报告错误状态并继续抛出。正常返回的 `failed` 交付由状态表示 |
| `agent/created`、`agent/disposed` | 每条 Agent 通知携带只读的 `event.agent`。新轮次的 `source` 为 `create`，再次推进已有轮次为 `resume`。释放回调可以读取原身份，此时活跃查询和发起方均已失效。[生命周期](../adr/0114-agent-identity.md) |
| `agent/inbox/claimed` | Journal 实际领取一条补充后报告所属步骤。排队、撤回和后续轮输入的状态见 Web 提交索引 |
| `agent/pre-step` | [主循环](../../src/personal_agent/plugins/core/agent_loop/turn_loop.py)经资源策略允许领取补充并启动新决策后发布，随后检查 Goal 和可选守卫。待处理的原调用和已付费响应优先恢复 |
| `agent/request`、`agent/request-error` | 新步骤准备请求时给出步骤与调用标识。主决策遇到 `ConversationFailure` 时报告原因，窗口拒绝仍可交给恢复策略 |
| `agent/assistant-stream` | 主模型每次流式传输尝试的首个有效增量，只给出调用、尝试标识和分片序号 |
| `agent/turn-stopping` | 普通 Web 用户轮到达终答前检查时报告候选所在步骤，提交仍可能被新输入打断 |
| `tools/change` | 驱动内主模型首次看到的工具目录以及后续有序声明变化，包括同名工具的描述、参数、分支和绑定变化，只公开本次调用标识和工具数 |
| `tools/pre-execute`、`tools/result` | [工具网关](../../src/personal_agent/governance/gateway.py)一次逻辑调用的入口与出口。入口在校验前，拒绝与失败也有出口通知 |
| `tools/execute`、`tools/post-execute` | 尝试通过守卫和外层包装、即将委托底层派发时报告尝试序号。逻辑调用返回前检查结果一次，拒绝也经过检查。实际进入执行器前仍可能超时 |

| `llm/request`、`llm/result` | [注册模型调用](../../src/personal_agent/plugins/core/agent_loop/model_calls.py)进入和离开 `generate` 或 `stream`，用 `invocation_id` 关联。原件恢复直接返回时不发。物理发送和重试见[传输 Hook](#模型传输-hook) |
| `fs/read/start`、`fs/read/result`、`fs/edit/start`、`fs/edit/result` | [工作区文件端口](../../src/personal_agent/application/workspace/files.py)实际读取或编辑，以工具调用标识关联。版本观察、恢复已有回执和其他文件系统操作不在此范围 |

能力的入口为 `start`，出口为 `returned`、`failed` 或 `raised`。`failed` 表示返回失败结果，`raised` 表示调用抛出异常，包含上层要处理的重试信号。执行、检查与目录变化分别使用 `executing`、`checking` 和 `changed`。只有网关审计和业务回执能说明执行器是否实际进入与结算。

[订阅管理](../../src/personal_agent/kernel/subscriptions.py)按实例和注册顺序维护绑定。每次通知按当时的快照逐个执行，回调期间不持有注册锁。解绑影响之后的快照。即时观察在生产线程执行，慢监听器会增加耗时，异常按观察者隔离。`observe_live()` 只转发主体匹配、入口仍获准且正由主服务驱动的 Web 轮次事件，排除子会话与独立运行。即时通知不重放，跨线程没有全局顺序。

### 工具执行策略

[`ToolGateway`](../../src/personal_agent/governance/gateway.py)持有授权、审批、校验和审计。[部署策略](../../src/personal_agent/governance/default_tool_policies.py)由 `tool_plugins` 选择。超时取工具期限和调用方期限中较早者，限流按网关、操作与主体计数。重试插件只为瞬时失败返回退避时间。网关保留次数上限，禁止对已批准、非只读、不可安全重试或未结算的操作重试。重试前重新检查权限。

预设插件通过 `services` 贡献 [`ToolHooks`](../../src/personal_agent/capabilities/tool_hooks.py)。网关每次尝试、本地执行、会话控制共用 `pre_execute`、`execute`、`post_execute`。前置返回拒绝原因即停止，执行包装器可同步委托，后置观察读取调用状态。网关的截止时间和限流先于这些钩子。工作区逐项批准后，在所属预设的专用网关执行。恢复已有回执不重复触发执行。

包装器按绑定顺序嵌套，只能在当前线程同步委托一次。以下为网关的失败处理。未委托或派发前策略失败按 `not_executed` 返回。已执行后包装失败保留原始回执并停止重试，底层已失败时保留原失败分类。结果契约先校验，附加检查只读取成功结果的副本。成功结果被拒绝时单独记入审计，调用方收到 `invalid_result`。超时且尚未结算的调用保留未结算标识。普通观察者没有委托、改写或批准权限。

## 轮次事件的当前归属

[`TurnLifecycle.advance()`](../../src/personal_agent/application/conversation/session_events.py)为单轮推进消费位置。轮内 `seq` 从 1 开始连续递增，与[会话提交序号](core-architecture-current-state.md#8-持久化恢复与观测)分别计数。用 `(scope, seq)` 识别事件。`revision` 是读取坐标，整轮重建时可能不同。过滤保留原位置，订阅子集可见跳号。决策与观察独立推进。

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

### 绑定活跃会话

宿主插件通过 `Plugin.host_services` 提供 [SessionHooks](../../src/personal_agent/plugins/core/session_store/store.py)。服务工厂返回同步回调，按部署装配一次。每个回调只接收本次进入的不可变 `SessionRef`。它包含主体、会话 ID 和进入时的尾轮 ID。相同会话再次进入会得到新的引用。下例按本次进入持有资源，资源服务由插件提供。

```python
from personal_agent.plugins.core.session_store.store import SessionHooks
from personal_agent.orchestration.plugin_api import Plugin

def lifecycle(resources: SessionResources) -> SessionHooks:
    return SessionHooks(
        created=resources.acquire,
        flush=resources.flush,
        disposed=resources.release,
    )

plugin = Plugin(host_services=(SessionResources, lifecycle))
```

- `created` 在登记之后、Agent 激活之前运行。抛错会终止进入。插件需要允许只完成部分初始化的资源被释放。
- `flush` 在最外层正常退出时运行。所有回调均会尝试，异常以 `ExceptionGroup` 返回。已经提交的数据和工具执行结果继续有效。
- `disposed` 在移除登记后逆序运行，覆盖创建失败及业务异常。释放错误记录日志，其他回调继续执行。

回调仍在后端写锁内，禁止在创建和刷新期间重新进入同一会话。宿主应按引用隔离并发资源。普通预设不能提供这些服务。通过 `AgentRuntime.sessions.get(principal, session_id)` 或 `list(principal)` 可查询当前部署中的活跃身份，包括该主体的本地子会话。结果仅用于关联。持锁线程上的 `current(principal, session_id)` 和 [AgentHandle.session](../../src/personal_agent/plugins/core/agent/registry.py) 指向同一身份。单独读取历史无需激活会话。详见 [ADR 0112](../adr/0112-session-lifecycle.md)。

### 注册会话投影

受信插件通过 `Plugin.session_projections` 声明[投影定义](../../src/personal_agent/plugins/session/session_projection/state.py)。键由插件名和单段投影名组成。部署拒绝重名和冒用其他插件名的定义。转换函数只根据当前状态和已提交记录计算新状态，可修改自己的工作副本，不能修改记录或产生外部副作用。

例如名为 `audit` 的插件可以统计开始的轮次，并通过 [StateSchema](../../src/personal_agent/plugins/session/session_projection/cache.py) 指定缓存版本和状态结构。

```python
from pydantic import TypeAdapter

from personal_agent.plugins.session.session_projection.cache import StateSchema
from personal_agent.plugins.session.session_projection.state import ProjectionDefinition
from personal_agent.plugins.core.session_data.commits import TurnChange
from personal_agent.orchestration.plugin_api import Plugin

turns = ProjectionDefinition(
    "audit.turns", int,
    lambda count, event: count + int(isinstance(event, TurnChange) and event.started),
    StateSchema(1, TypeAdapter(int)),
)
plugin = Plugin(session_projections=(turns,))
```

消费者从宿主注入的 [ProjectionRegistry](../../src/personal_agent/plugins/session/session_projection/registry.py) 或 `AgentRuntime.session_projections` 取得注册表。用声明时的同一个定义对象获取句柄。读取和订阅都受主体与根会话范围约束。

```python
handle = registry.handle(turns)
with registry.reader(principal, session_id, handle) as read:
    snapshot = read()
    print(snapshot.through, handle.state_of(snapshot))

def report(change):
    print(change.keys, handle.state_of(change.previous), handle.state_of(change.current))

with registry.subscribe(principal, session_id, handle, listener=report) as poll:
    poll()
```

订阅建立时只记录基线。保持订阅作用域打开，本进程提交后同步补读。跨进程写入由消费者调用 `poll()` 补读。一次可传多个句柄，同一提交中实际改变的键合并通知一次。监听器异常会记录日志，已提交事实不受影响。回调应尽快返回。退出作用域、卸载定义或关闭部署后，旧读取器和订阅失效，已交付快照保留原值。

未提供 `StateSchema` 时只在当前读取器保留进度。提供后，[读取器](../../src/personal_agent/plugins/session/session_projection/replay.py)在成功追平后保存检查点，重开按键恢复，补读后续提交。状态结构或含义、转换规则改变时须提升版本。临时定义用 `with registry.register(definition) as handle`，不能声明持久缓存。故障处理见 [ADR 0111](../adr/0111-projection-recovery.md)。

[Agent](../../src/personal_agent/plugins/core/agent/projections.py)按轮次保留最后一次提交的引用，另为生命周期保留每个有效修订。[主循环](../../src/personal_agent/plugins/core/agent_loop/projections.py)读取输入、规划选择和目标引用。[会话存储](../../src/personal_agent/plugins/core/session_store/projections.py)读取沙箱选择。审批、工具执行和输入领取各自回查原始记录。

[完整快照与分页](../../src/personal_agent/plugins/session/session_projection/replay.py)都由存储端在同一读事务内提供提交和原件。完整快照按键恢复到固定上限。观察增量从空状态计算本页，每轮和每个输入只返回最后引用，保留首次出现顺序。游标超过当前上限时返回重置快照。发现提交缺口时拒绝恢复，避免用最新轮次掩盖中间丢失的修订。

### 观察读取与恢复

1. [`AgentRuntime.project_session()`](../../src/personal_agent/orchestration/runtime.py)在进入和每次轮询时鉴权，只读主体的 Web 根会话。退出释放消费者与位置，关闭后拒绝轮询。`observe_live` 和 `project_session` 均可用 `EventSelection` 对会话、轮次和事件名取交集，不能扩大权限。
2. [会话读取实现](../../src/personal_agent/plugins/core/session_data/persisted/observation.py)通过 `LifecycleSource` 提供会话最新提交序号和分页结果。它与 Web 观察共用 [`SessionCommit` 和 `TurnChange`](../../src/personal_agent/plugins/core/session_data/commits.py)。每页在同一已提交视图中筛选影响生命周期的引用，按提交顺序读取相应修订。读完该页后才调用观察者。一个观察者抛错会被记录，其余观察者继续消费。读取某个会话失败时，读者处理其余会话后汇总错误。
3. [轮次活动事实](../../src/personal_agent/application/conversation/observation/activity.py)优先采用最终消息的状态。没有最终消息且没有待处理交互时，未应用的工作区回执或后台等待关闭也可形成限制结果。等待答复、审阅、审批或后台结果期间保留轮次位置。后台状态可在轮次修订号不变时结束，读者仍按会话提交序号处理。
4. 读者保存每个会话已读的提交序号、已结束的最大轮次号及尚未结束的轮次位置。读取遇到提交缺口时报告冲突，保留已消费位置。终态后释放单轮位置。新读者从头读取，跨进程去重由消费者负责。观察者异常不会触发单独重投。

[Web 装配](../../src/personal_agent/plugins/api/session_controller/host.py)为观察帧和任务结果绑定同源游标和轮次展示逻辑。[Agent 的生命周期读取器](../../src/personal_agent/plugins/core/agent/plugin.py)按订阅独立推进。Web 的[提交提示](../../src/personal_agent/plugins/core/session_data/persisted/observation.py)只唤醒等待读取的订阅者，提示本身不携带状态。[控制器](../../src/personal_agent/plugins/api/session_controller/observation.py)先订阅再读，按签名游标获取 `snapshot` 或 `changes`。提示丢失时，控制器会在超时后再查。评测读取端直接轮询提交索引，二者独立推进。

### 决策准备与终答前检查

[循环插件](../../src/personal_agent/plugins/core/agent_loop/plugin.py)为每个驱动创建独立的 [AgentEvents](../../src/personal_agent/plugins/core/agent/events.py)，供决策准备、轮次推进和交付阶段共用。[Agent 插件](../../src/personal_agent/plugins/core/agent/plugin.py)将同步扩展绑定到各驱动的 Pluggy 管理器，退出时逆序解绑。

| 绑定入口 | 生效范围 |
| --- | --- |
| [`PluginContribution.hooks`](../../src/personal_agent/orchestration/plugin_api.py) | 按[预设和作用域](code-map.md#受信任模块装配)绑定到主服务或本地子激活。回调对象可由同预设的会话共享，可变状态须按主体、会话和轮次隔离 |
| [`AgentRuntime.bind_agent_extension()`](../../src/personal_agent/orchestration/runtime.py) | 临时绑定到所有主预设的服务，退出时解绑。不会随本地子激活传播 |

两种入口共用阶段签名。同一实例在同一管理器中重复绑定会失败。同步处理按登记顺序执行，守卫取首个非空决定，反馈合并所有返回值。同步异常向调用方传播。

- **驱动资源。** `Activation` 进入时返回清理函数，退出时逆序释放。同步扩展按类型指定阶段，`EventSelection` 只限定会话和轮次。此入口仅供受信宿主使用。
- **准备下一次决策。** [`TurnLoop`](../../src/personal_agent/plugins/core/agent_loop/turn_loop.py)先恢复已有调用。存在未消费的主决策时沿原调用接续。准备新请求前，先让每个决策扩展按自己的位置消费已提交事实，再领取补充。如果新增了补充，立即推进到领取后的修订。没有下一次决策时不补做核验，决策扩展也不接收 `turn/end`。
- **决定是否启动。** [主循环](../../src/personal_agent/plugins/core/agent_loop/turn_loop.py)在领取补充前复核资源，在新决策前依次检查资源、分发 `agent/pre-step`、检查轮次策略并调用同步守卫。[Goal 续轮](../../src/personal_agent/application/conversation/goal_rounds.py)通过必经的轮次策略复核归属，轮次过期时给出停止原因。已派发命令仍未结算时先阻塞。此检查先于可选守卫，候选交付和实际工具派发时也会重查。`StepGuard` 可查看当前步骤边界已经领取的补充，先返回 `block` 的处理器阻止新决策。恢复和终答守卫仍独立执行。
- **构造模型输入。** [历史投影](../../src/personal_agent/application/conversation/model_history.py)只为仍含可见结果的原生交换查询 `feedback(scope, step)`。多份意见按绑定顺序并入 `runtime_feedback`，随后由[请求构造器](../../src/personal_agent/plugins/core/agent_loop/decision_request.py)参与请求计量和登记。重复构造只读取既有意见。Journal 成功提交终态后释放该轮的决策位置，事务回滚保留位置。评测扩展按会话保留跨轮仍需使用的核验历史和反馈。
- **提交答复。** [`FinalDelivery.submit()`](../../src/personal_agent/application/conversation/final_delivery.py)在普通 Web 用户轮的答复候选通过适用检查后调用 `before_answer(event)`。每次调用前都检查补充队列，有新输入就跳过余下通知。[Journal 提交守卫](../../src/personal_agent/plugins/core/session_data/journal.py)再次检查并发补充，若有未接续输入则保留候选并继续原轮。只有实际提交终态后，观察者才能读到轮次结束。

例如，助手在同一步先声明工具 A 再声明工具 B，B 先返回。能力观察者可以先收到 B 的 `tools/result`。如果两次调用都已配对，步骤结算后，Session 依次给出 A 的声明与结果、B 的声明与结果，最后给出 `step/end`。决策准备可以直接读取这些事实。

## 评测 Hook 接入

[共用启动器](../../evals/conversation_http.py)通过 `product(..., plugins=(...), observers=(...))` 选择两类能力。`web-settings.json` 记录实际 Profile 与观察者。选择评测扩展时，启动器在 `extension-sources.json` 保存插件包和观察代码的 SHA-256。未选择时不加载评测扩展。

| 选择 | 消费位置 | 生命周期 |
| --- | --- | --- |
| `observers=("timeline",)` | [时间线](../../evals/event_timeline.py)同时接收即时通知和轮询事件，记录顺序、身份与时刻，排除用户文字、推理和参数 | Web 退出时先排空[观察线程](../../evals/session_observers.py)，再解除订阅 |
| `observers=("analysis",)` | [独立采集](../../evals/data_analysis_verifier.py)按轮累积工具结果，在步骤结束时输出证据 | 只读订阅，不影响下一步决策 |
| `plugins=("analysis-feedback",)` | [闭环核验器](../../evals/data_analysis_loop_hook.py)通过注入的配置和提示模板创建核验客户端，在下一次请求前提供[反馈](../context/data-analysis-verifier.md) | 按预设绑定决策扩展。[LongDS 命令行](../../evals/longDS/run_longds.py)禁止同时选择独立分析 |
| `plugins=("dynarev",)` | [终答前通知](../../evals/plugins/pa_eval_plugins/dynarev.py)通知[评测器](../../evals/DynaRev/browser.py)，由评测器决定是否提交补充 | 仅启用上游终答触发机制时注册 |

工具与同步扩展均由[评测包](../../evals/plugins/pyproject.toml)登记 `Plugin` 对象。异步补读可能晚于即时通知，分析同一次工具调用时按会话、轮次和调用标识关联。[运行说明](../evals/04-running-and-release.md#评测-hook-装配) · [回放证据](../optimization/completed/event-runtime.md)

## 模型请求准备与历史压缩

[`ConversationContextHooks`](../../src/personal_agent/application/conversation/request_hooks.py) 的 `plugins` 提供请求准备和窗口恢复实现。`project_summary` 与 `validate_history_resource` 是独立字段。[`AgentEvents`](../../src/personal_agent/plugins/core/agent/events.py) 把 `plugins` 中的实现注册到 Pluggy，两个请求阶段各取首个非空结果。

[预设贡献](../../src/personal_agent/orchestration/plugin_api.py)在启用 [`history`](../../src/personal_agent/plugins/context/history/plugin.py) 且有固定模型时提供唯一的上下文工厂。[循环插件](../../src/personal_agent/plugins/core/agent_loop/plugin.py)分别为主驱动和每次本地子激活调用 [`bind_history_context()`](../../src/personal_agent/application/conversation/history_compaction.py)，把下列操作绑定到该驱动的压缩器。只有同预设提供 [`compaction-tool-result-pruner`](../../src/personal_agent/plugins/context/compaction_tool_result_pruner/policy.py) 时才先尝试裁剪。未提供工厂时使用默认历史读取和普通请求构造。子驱动不取得主服务。[装配依据](../adr/0101-agent-context.md)

| 操作 | 调用与失败边界 |
| --- | --- |
| `prepare_decision` | 登记新请求前测量容量。达压时按[裁剪规则](../context/context-management.md#1-历史压缩)提交长回执替换，重测后决定是否需要摘要。没有插件返回投影时，直接构造并测量请求 |
| `project_summary` | 仅在摘要生效时校验原件并返回保留的输入和恢复提示。普通请求、容量预览与超窗恢复统一使用[会话消息视图](../adr/0123-session-surface.md)与 `project_loop_history` |
| `validate_history_resource` | 压缩器校验历史原件引用。未配置时该回调为 `None` |
| `recover_overflow` | [步骤准备器](../../src/personal_agent/plugins/core/agent_loop/requests.py)在服务方明确拒绝超窗后尝试缩减输入。替换请求须保留本步工具声明。没有可用投影时保留原失败，已替换的调用不能再次替换 |

Journal 保存历史替换、检查点和用量，Artifact 保存原件。评测核验器维护独立历史。[主循环历史契约](../context/agent-loop.md#3-角色历史与压缩边界) · [核验历史压缩](../context/data-analysis-verifier.md#核验历史压缩)

## 会话入口与宿主回调

- [CLI](../../src/personal_agent/adapters/cli/main.py)通过 `on_registered(turn_id)` 保存恢复标识。[会话服务](../../src/personal_agent/application/conversation/service.py)在新轮写入后通知调用方。重复提交匹配已有轮次时也可返回原标识。
- [Web 应用](../../src/personal_agent/adapters/web/api.py)通过 FastAPI 的 `lifespan` 调用 [`WebAppContext`](../../src/personal_agent/adapters/web/context.py) 的启动和退出方法。宿主启动会话服务及飞书监听。退出时先排空飞书消息，再关闭运行资源，最后关闭 PostgreSQL 连接池。

## 模型传输 Hook

[模型适配器](../../src/personal_agent/plugins/llm/llm/infra/sdk.py)为一次物理尝试装配 [HTTPX 回调](../../src/personal_agent/plugins/llm/llm/infra/http_transport.py)。`request_hook` 建立请求内观测状态，`trace` 记录传输阶段和失败，`response_hook` 记录响应头并包装响应体以观察接收进度。它们通过 `attempt_id` 关联诊断。调用准入、响应原件、重试与计费见[模型调用组合](cross-cutting.md#2-模型调用的实际组合)。
