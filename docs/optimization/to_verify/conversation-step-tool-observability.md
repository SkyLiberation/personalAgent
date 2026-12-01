# 按模型步骤查看工具调用

问题编号 `CONVERSATION-STEP-TOOL-OBS-001`。本方案服务于排查 Agent 行为的开发者和运维人员。给定一个可读的 Turn 和一个主模型 Step，一次只读查询应能列出模型提出的工具调用、每次调用的网关执行情况、会话已提交的结果，以及紧接着的主模型请求是否包含配对结果。当前处于设计阶段，准入见 [Future 队列](../../future/design-optimization-backlog.md)。

## 1. 一个需要跨记录才能回答的问题

在 Toolathlon 的邮件任务 `apply-phd-email` 中，第 5 步一次提交了三个工具调用。今天，开发者先从 Turn Trace 找出助手消息里的调用 ID，再用这些 ID 查网关审计，回到会话观察核对结果。要回答“下一步是否带上了这三份结果”，还要核对第 6 步封存的请求。本例归档的网关审计 `step_id` 恰好是调用 ID。现行实现将业务子目标或任务 ID 写入该字段，模型步骤号由 Journal 的 `ModelDecisionRecord.step_no` 持有。[工具网关](../../../src/personal_agent/governance/gateway.py) · [决策与回执模型](../../../src/personal_agent/application/conversation/models.py)

下表是从原件核对出的**设计基线**。Turn 为 `turn_8af149685d75609d1c6d1c15`，读取的 Trace 修订为 210。表中缩写调用 ID，耗时是网关单次逻辑调用的总耗时，保留两位小数。

| 第 5 步的模型调用（按提交顺序） | 调用 ID 末四位 | 网关尝试 | 网关耗时 | 提交到会话的结果 | 第 6 步请求 |
| --- | --- | ---: | ---: | --- | --- |
| 搜索邮件 `emails_search_emails` | `7cdc` | 1 | 28.47 ms | `succeeded` | 含原 ID 配对结果 |
| 读取记忆图 `memory_read_graph` | `7cdd` | 1 | 10.82 ms | `succeeded` | 含原 ID 配对结果 |
| 列出目录 `filesystem_list_directory` | `7cde` | 1 | 8.44 ms | `succeeded` | 含原 ID 配对结果 |

三条调用都在第 5 步返回的原生助手消息中。用完整 ID 核对了三条 `tool.audit`、三条 `ActionObservation`，以及第 6 步封存请求的同一组 `model_history.results`。第 5、6 步的请求原件均与 Journal 引用的内容摘要相符。该基线证明现有事实可以关联，尚无排障耗时或产品质量改善的测量。[Turn Trace](../../../.tmp/mcp-tool-contract-20261130/mail-isolation/original-isolated-on-demand/apply-phd-email/personal/turn.trace.json) · [网关审计归档](../../../.tmp/mcp-tool-contract-20261130/mail-isolation/original-isolated-on-demand/apply-phd-email/personal/web.log) · [第 5 步声明](../../../.tmp/mcp-tool-contract-20261130/mail-isolation/original-isolated-on-demand/apply-phd-email/personal/product-data/conversation_journal/turn_8af149685d75609d1c6d1c15/e6a9bc4b38854604bb034a9bd42a9bef/request.json) · [第 6 步请求](../../../.tmp/mcp-tool-contract-20261130/mail-isolation/original-isolated-on-demand/apply-phd-email/personal/product-data/conversation_journal/turn_8af149685d75609d1c6d1c15/0e3486cdaf234801ba53e0b70cbf8b02/request.json)

## 2. 借鉴 DeepSeek Harness 的哪一部分

对照本地 DeepSeek Harness 提交 `841f76d3c519`。`BatchSettlement` 在启用 Session 记录时写入 `tool/call` 和 `tool/result`，带上轮次和步骤。结果保留原调用 ID，`sourceEventSeqs` 指回发起调用的事件。`session-stats` 在读取侧按调用 ID 匹配发起与结束时间。工具作者只需返回工具结果，统计消费者也无需进入调度流程。[DeepSeek 工具记录](../../../evals/agents/deepseek-harness/packages/core/tools/src/batch.ts) · [DeepSeek 步骤统计](../../../evals/agents/deepseek-harness/packages/session/session-stats/src/projection.ts)

**personalAgent 借鉴“在发起时带上来源，读取时组合事实”的做法。** 会话已知道哪次模型决策发起调用，只需将该身份交给既有网关。网关照常记录实际尝试。查询端再把这两份记录和下一份模型请求配对。以后新增一个邮件搜索类 MCP 工具，工具作者只实现业务能力，通用派发路径会自动带上来源。以后新增诊断界面，界面读取同一视图，主循环无需增加回调。[现行观测边界](../../topics/observability-governance.md) · [会话 Hook](../../architecture/hooks.md)

```mermaid
flowchart TD
    D["会话登记模型决策"] --> J["Journal · 调用与会话回执"]
    D -->|"原决策身份、调用 ID"| G["工具网关"]
    G --> A["工具审计 · 实际尝试"]
    N["下一主模型请求原件"] --> V["按步骤查询"]
    J --> V
    A -->|"已获审计权限"| V
```

**版本边界。** 新版一次替换会话派发、工具审计和读取契约，从空的新版本存储开始使用。旧数据迁移、字段别名、双写、双读和跨版本续跑均不纳入设计。第 1 节的原件只作为历史对照，验收由新代码写出新格式样本。

## 3. 一次查询的读契约

候选入口为 `GET /api/conversation/turns/{turn_id}/steps/{step_no}/tool-calls`。路由沿用现有身份解析、Web 入口策略和 Turn 所有权检查。禁止入口返回 403。其他主体的 Turn、不可见或不存在的 Turn、已授权 Turn 中不存在的 Step 返回 404。调用方不能传入主体、数据库筛选条件或 `reveal`。首片交付可直接使用的诊断 API 和同一投影的离线读取方式。[现有 Turn 路由](../../../src/personal_agent/adapters/web/routes/conversation.py) · [现有管理员审计入口](../../../src/personal_agent/adapters/web/routes/audit.py)

响应根携带 `turn_id`、`step_no`、`invocation_id`、`trace_revision`、步骤记录状态和有序的 `calls`。每行携带原模型工具名、完整 `call_id` 和下列各栏。尚未得到可读取助手消息的步骤，明确返回调用清单证据缺失；已取得完整助手消息且仅有文本时返回已知空清单。两者均不推断执行结果。

| 需求 | 读取什么 | 输出和失败语义 |
| --- | --- | --- |
| **R1 调用归属** | 以 Journal 绑定的主模型 `step_no` 找到决策，按原生助手消息的顺序读取名称和 ID；用该次请求封存的 `action_definitions` 识别业务工具。 | 已知的控制动作和 Agent 委派不计入工具数。模型提出的未声明名称单列为“未声明调用”，保留原 ID 用于查看拒绝反馈。原声明缺失时标记“分类未知”。禁止根据名称前缀或当前工具注册表补历史。 |
| **R2 网关执行** | 在已授权 Turn 内，按原模型 `invocation_id` 和 `tool_call_id` 精确读取 `ToolInvocationEvent`。返回执行端名称、绑定标识、尝试数、耗时、超时、限流和结果校验状态。 | 一行代表一次模型调用。一次网关调用可含两次物理尝试。耗时沿用网关边界，可含排队、重试或退避。并发调用的耗时分别展示。 |
| **R3 会话结果** | 用 `decision_input_indices` 找属于这次决策的输入，按原 ID 区分已提交的工具观察与明确的决策反馈。 | 观察保留原状态。仅有派发前拒绝证据时标“派发前拒绝”；只有网关记录时标“截至本次修订未见会话回执”。结果校验失败、运行结果未知和拒绝分别展示，不折算为单个成功标志。 |
| **R4 下一步请求** | 找同一 Turn 紧接着已登记的主模型步骤，沿 `model_request` 校验不可变请求原件；在 `model_history` 中定位原助手交换及同 ID 的 `results`。 | 返回“已包含”“已核对未包含”“尚无下一主步骤”或“证据不足”，并带所查的步骤号。它证明应用封存的下一份请求包含配对内容。模型是否理解结果、HTTP 是否实际送达应分别由语义和传输证据回答。 |
| **R5 可见范围与可重读性** | 先验证会话可见性，再按服务端授权决定能否附带审计摘要。请求和结果原件在服务内完成校验。 | 普通 owner 可读其会话栏，网关栏固定显示“无审计权限”，跳过审计读取。具有管理员权限且可读该 Turn 时才查询摘要。相同的新格式事实和权限输入，在线与离线产生相同诊断行。 |

[原生调用与配对类型](../../../src/personal_agent/capabilities/contracts/model.py) · [步骤输入归属](../../../src/personal_agent/application/conversation/model_history.py) · [请求原件校验](../../../src/personal_agent/application/conversation/model_invocations.py) · [网关事件字段](../../../src/personal_agent/kernel/contracts/tool.py)

### 三种容易误判的情况

1. **同一调用 ID 出现在不同步骤。** 假设第 5 步的 `call_x` 因参数错误被拒绝，第 6 步复用 `call_x` 并获准。第 5 步显示自己的拒绝，第 6 步显示自己的执行，第 6 步即使晚些恢复，审计也带第 6 步原有的模型身份。会话回执沿用 `decision_input_indices` 已有的拒绝与迟到结果规则。下一步请求须定位原助手交换，再找同 ID 的结果；无法唯一确认该交换时返回“证据不足”。工具名、参数相同的两次提议按各自调用身份展示。
2. **查不到审计。** 查成功但无匹配记录、审计存储不可用、权限不足分别返回。只有明确属于该调用的派发前拒绝（例如参数解码阶段的 `provider_action_tool_payload_invalid`），或已匹配的网关 `attempts=0`，才支持“零次”。普通失败反馈本身不足以作此判断。对有明确 `MCPLoadReceipt` 的本地加载动作，可标“本地处理”。同一逻辑调用匹配多条审计时，保留可证明的独立审计行。不能区分重复记录、恢复派发或其他执行时，尝试总数保持未知。网关尝试数与远端实收数分别取证。
3. **会话和网关在不同时间写入。** 固定一份 Journal 修订作为本次读取边界，审计摘要单独读取并标明来源。两者之间没有跨库原子快照。读到部分证据时返回已知栏及缺失原因，重新查询可看到迟到的证据。已登记请求原件缺失或摘要错误时标明相应栏的证据错误。所有结果都只读，不重发工具、不重新组装 Prompt、不触发恢复。

## 4. 落点和数据边界

### 4.1 发起调用时绑定一次来源

以下是候选内部契约。每次派发继续只保存一份 `tool_call_id`。发起方同时提供带类型的来源 `origin`，模型来源携带已有决策的 `invocation_id`，运行时直接发起的调用使用 `runtime`。模型调用入口要求模型来源，内部工作流入口构造运行时来源。两种入口今天都会使用 `execution_mode="direct"`，这一字段回答执行方式，不能用于判断发起方。[会话工具 Port](../../../src/personal_agent/application/conversation/ports.py) · [工具注册表的两个入口](../../../src/personal_agent/governance/registry.py)

| 边界与事实主人 | 同版改动 | 保证 |
| --- | --- | --- |
| Conversation 拥有模型步骤及原始提议 | 主模型响应解码并绑定决策后，在既有动作派发上下文传入模型来源。并发分支捕获各自的上下文。文件读取和普通 MCP 工具均沿现有工具 Port 传递。 | `step_no → invocation_id` 由 Journal 唯一确定。展示序号无需复制到审计表。来源由服务端填写，模型工具参数中没有这个字段。 |
| Conversation 拥有跨进程继续执行的请求 | 对需要恢复的模型动作，将原 `invocation_id` 随既有被接受请求或派发记录保存。适用位置包括 `AcceptedToolRequest` 各分支、`MCPWriteDispatch` 以及确认后确实会继续调用网关的入口。恢复时直接消费原记录。 | 恢复时只读取已有执行回执，就没有新审计尝试。确实进入网关时继续关联原模型调用。来源只作关联，确认、幂等、重试及副作用仍按原执行契约判断。 |
| Gateway 拥有尝试数、耗时及执行结果 | 在 `ToolGatewayContext`、`tool_invocation_event` 和 `ToolInvocationEvent` 中传递同一来源。替换工具审计字段 `step_id`。结构化日志、审计存储和现有管理员审计列表统一输出新契约。 | 任何能写出模型来源审计的路径都必须有原决策身份；运行时独立派发的事件也能审计，并从模型步骤查询中排除。同一工具实现可以服务这两种入口。 |
| PostgreSQL 负责审计存取 | 在 `tool_audit_events` 定义 `origin_kind`、`model_invocation_id`，与已有 `tool_call_id` 配套。约束要求模型来源有非空决策 ID 和主体、会话、Turn；运行时来源的决策 ID 为空。将依赖审计 `step_id` 的索引替换为主体、会话、Turn、决策、调用的索引。 | 入库、筛选和序列化均只认新字段。删除工具审计表旧列、旧索引定义及面向旧审计表的补列逻辑。业务 `ExecutionScope.task_id`、计划步骤及幂等账本里的同名字段有各自用途，不在删除范围。 |

[会话派发与恢复](../../../src/personal_agent/application/conversation/service.py) · [动作及恢复记录](../../../src/personal_agent/application/conversation/models.py) · [网关上下文](../../../src/personal_agent/kernel/contracts/tool_runtime.py) · [审计事件构造](../../../src/personal_agent/tools/base.py) · [审计存储](../../../src/personal_agent/infra/storage/postgres_tool_governance_store.py)

### 4.2 读取时生成步骤视图

在 `application/conversation` 的候选模块 `step_tool_view.py` 放置步骤投影及只读类型，复用现有 Trace 读取、会话回执归属和请求原件校验。在 `orchestration` 组合根装配已有读者，以及按模型调用身份批量取审计摘要的窄 Port。Web 路由传入已认证身份与审计可见范围。离线评测入口用同一投影读取**本版本封存**的事实，访问范围由归档入口限定。[工程架构](../../architecture/README.md) · [Runtime 装配](../../../src/personal_agent/orchestration/runtime.py) · [会话修订存储](../../../src/personal_agent/infra/storage/sqlite_conversation_journal.py)

数据库按认证主体的完整 `principal_id`（审计列 `user_id`）、`session_id`、`turn_id`、模型来源、`model_invocation_id` 和本步调用 ID 集合批读，一次请求只做一次审计查询。通过封存绑定核对后端身份，允许模型工具名与物理工具名不同。现有管理员列表分页有上限且能读取载荷。步骤查询直接选取名称、绑定标识、耗时、计数及状态码等白名单标量，结果校验错误只返回分类或有无标记。参数、结果正文、原始错误文本及凭据不进入响应。审计存储不可用时该栏给出原因，读取路径不初始化表。[审计存储](../../../src/personal_agent/infra/storage/postgres_tool_governance_store.py) · [认证主体](../../../src/personal_agent/kernel/contracts/scope.py)

这项设计新增一个只读端点、一份投影，以及网关已有写入路径上的来源字段。每次调用新增模型请求数、工具派发数、同步观测通知数和新建事实表数均为零。查询可以在没有监听器的进程中使用。如果调试界面已经订阅 `step/end`，它可以在收到通知后刷新查询。通知本身无需携带工具结果。

## 5. 实施顺序与验收

1. **贯通来源并一次替换审计契约（R2）。** 同版更新会话派发和恢复、Gateway、日志、PostgreSQL 写入、管理员审计查询及其消费者。核查现有直接调用和工作流入口。用新建空库验证建表、写入和读取，保留原归档原样供核对。
2. **组合已有证据（R1、R3、R4）。** 用已封存的模型决定驱动隔离回放，由新代码生成本版本的 Journal、请求原件和审计。实现纯读取投影，先核对第 5 步三行，再核对重试、派发前拒绝和缺件。
3. **开放只读查询（R5）。** 在正式组合根装配权限和审计摘要读取，比较同一份新格式记录在线、离线的输出。通过后将现行契约写入[可观测与治理边界](../../topics/observability-governance.md)，记录跨模块审计协议决定，并更新候选状态。

| 验收项 | 输入与操作 | 必须观察到的结果 |
| --- | --- | --- |
| V1 邮件正例，R1–R5 | 用第 1 节原模型输出及隔离的同场景只读资源回放。经会话派发、网关写审计并构建下一份主请求。以可读该 Turn 的管理员查询，再离线读取本次封存。 | 两侧各三行，与原件的工具顺序、调用 ID、每项一次尝试一致。回执和下一请求各有三条配对结果。耗时逐条等于本次审计值。更换当前注册表、关闭监听后重读同一材料，行内容一致。 |
| V2 同批准入和拒绝，R1–R3 | 在隔离邮件 MCP 中让已开放的查询和参数非法的查询同批发起，另回放同批尚未曝光、执行前已撤权的样本。 | 混批保留两行和各自的原 ID。合法调用派发一次，参数非法项有明确拒绝，派发零次。后两例分别显示对应拒绝，独立核对远端实收为零。[邮件 MCP 阶段材料](../../../.tmp/tool-contract-m2/report.json) |
| V3 执行边界，R2、R3 | 在新格式下复用网关的 `settled_transient` 和 `stale_binding` 场景。对 V1 新样本分别遮去一条审计、一条回执。 | 前者为一次逻辑调用、两次物理尝试。失效绑定在明确派发前被拒绝时为零。遮去审计仍看得到回执，尝试数未知。遮去回执则保留网关事实。[网关阶段材料](../../../.tmp/tool-contract-registry-20261130/gateway-target.json) |
| V4 跨步重复和缺件，R1–R4 | 同一 Turn 先拒绝某 ID，再在下一步骤复用它执行。用相同 ID 加入独立运行时调用。对 V1 新样本分别移去下一决策、原交换的配对项、请求文件，再单独破坏摘要。修改请求内容的对照重新生成有效引用。 | 被拒步骤零次，后一步只匹配自己的审计，两步都排除运行时事件。四种缺件分别得到“尚无下一主步骤”“已核对未包含”“缺原件”“原件校验失败”。重复读取的 Journal 修订及调用数一致。 |
| V5 权限与重读，R5 | 走 Web 正式鉴权，以 owner、可读该 Turn 的管理员和其他主体分别访问。对重复通知、无通知、查询时审计端不可用分别读取。 | owner 的审计查询数为零。管理员只读到本步摘要。其他主体对不存在和不可见的 Turn 都得到 404。重复或缺少通知时行数相同，审计端不可用时会话栏仍可读。[权限边界](runtime-policy-audit-isolation.md) · [步骤通知材料](../../../.tmp/step-end-20261127/report.json) |
| V6 新格式与跨进程恢复，R2、R3 | 空库执行一次模型派发和一次直接调用。在已接受的隔离工作区操作上分别设置“回执已存在”和“按执行协议仍可继续”的恢复点，重建进程。核对物理派发次数、原调用来源、审计列表与步骤视图。 | 模型行带原决策 ID，直接调用标为运行时来源。前一种恢复新增派发为零；后一种若实际进入网关，审计只关联原步骤。新审计表和对外审计记录中均无旧 `step_id`，模型来源缺少决策 ID 时无法产生有效审计记录。 |

**关闭与撤回。** V1–V6 全部满足后，关闭“开发者必须手工关联四处证据”这一问题。串步、越权、恢复增加实际派发或查询触发写入均阻断接入。需要撤回时停用这套版本，旧程序只配其原存储，新旧格式不混用。本文已核对第 1 节基线和源码；写入改造、查询入口及六项验收均待实施。真实模型行为改善、产品任务成功率和排障时长没有测量。
