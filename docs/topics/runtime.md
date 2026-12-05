# 当前 Runtime

**Runtime 负责装配和执行机械事实，不拥有用户目标、领域状态或最终完成语义。** 当前普通交互是一个基于 typed Observation 的 Conversation loop；固定事务由各自 Application/Domain 拥有。

Conversation 循环拥有执行、计量和最终答复。普通答复由主模型直接交付。检索实验由专有的结果契约检查。[ADR 0066](../adr/0066-session-goal.md)

主循环采用原生 assistant 消息与动作协议，实施决定见 [ADR 0045](../adr/0045-native-intent-loop-and-recorded-model-output.md)。原生交换在真实 assistant／tool 消息之后追加对应 Runtime 反馈，取消了“仅最新”筛选；但新的真实运行已复现跨 run 同号回执被误删，以及两次压缩后仍超容量，当前完整历史契约尚未通过。归属、已成立部分与重新打开范围见[目标维护 Spec §9.18—§9.19](../optimization/to_verify/analysis-goal-maintenance.md#918-核验反馈与实际修复按原交互进入主循环)。实际生成、完整任务结果及限制由[统一设计](../optimization/to_verify/conversation-loop-schema.md)与[评测盘点](../evals/02-current-case-inventory.md)维护。

## 依赖与 owner

```text
HTTP / CLI / Message Adapter
  -> AgentService
  -> AgentRuntime (composition root)
       -> ConversationService
       -> ArtifactService
       -> ToolExecutor / AgentGateway / Model ports
       -> persistence adapters
```

`AgentRuntime` 集中创建依赖和 Adapter，当前仍保留部分业务协调方法；业务事实继续由对应用例拥有。实际包布局和边界由[代码地图](../architecture/code-map.md)解释，不能把装配现状描述为已完全纯化。Application 通过 Port 消费外部依赖，具体存储和服务提供方实现由组合根注入。

## Conversation loop

同一轮内，模型可以使用业务工具并消费回执，也可以直接交付。长任务可通过 `create_goal` 或用户的 `/goal` 创建，宿主在会话空闲且已激活时接纳新的自动轮。[会话服务和驱动](../adr/0066-session-goal.md)

后台 Bash 的版本化结果由 Conversation Journal 接收。原轮按步骤或等待边界领取。普通 Web 原轮可以先收尾，由同源 Goal 读取并领取结果，或按原任务的权限和剩余额度接纳独立、只读的结果轮。可推进的当前轮优先恢复，已受理的用户后续轮优先于自动开轮。[后台作业契约](../adr/0064-continuable-agents-and-background-results.md)

Web 用户消息先写会话收件箱。宿主在原轮可恢复或前驱正常释放后推进，浏览器关闭不改变已接纳输入。插件事实随合法模型步骤领取；等待计划审阅时，仅原版本决定可以解除该阻塞。[会话收件箱](../adr/0067-web-session-input-inbox.md)


`AgentRuntime` 装配 Conversation 的预算组件。它根据已提交用量和运行截止判断能否发起新模型请求或派发动作，并分配工具及 Agent 委派额度。Journal 持有用量、执行预留和结算，恢复沿用原截止。具体关口见[运行预算](../budge/README.md)。

通用 Python 分析可按显式主体／对话许可独立装配。Trace 保存该授权摘要；Journal 在对话锁内聚合原 run 消费，并投影成功程序及工作产物，后继 run 不复制 usage 或压缩 checkpoint。当前剩余 tokens 按已知消费受 per-run 和任务阈值约束；模型费用不完整时保留未知标记，仍可调用模型、压缩及跨用户轮继续，不以完整性标记判断任务完成。未决工具执行、授权和截止继续守原边界；原件读取经 Artifact 校验。通用授权不触发检索领域冻结／test；实现契约及尚未完成的真实验收见 [ADR 0040](../adr/0040-scoped-python-analysis-authorization.md)和 [Python Spec](../optimization/to_verify/python-data-analysis-tool.md#35-longds-用例的条件适配)。

```text
messages + authenticated principal
  -> scoped context/capability materialization
  -> action phase: one or more compatible Provider action calls
  -> deterministic Admission / budget / concurrency checks
  -> governed Tool/Agent/Application action execution
  -> ActionObservation | DecisionFeedback
  -> 模型继续选择动作，或以原生 assistant 正文／带属性提交形成完整候选
  -> 绑定检索实验：完整候选 -> SubmittedFinal -> 引用及实验文件检查 -> Completion
  -> 普通答复按提交的原文交付
```

网页读取和其他工具回执作为模型成文的材料。成功读取网页后仍沿同一提交协议交付完整回答，引用可空；需要绑定已读取的来源时，由 Runtime 从当次可见原文核对坐标。

部署绑定的检索实验通过同一协议提交完整候选。`SubmittedFinal` 与实际用量持久后检查引用、实际执行、冻结、test 及权限，再返回同一 Final。恢复沿同稿完成校验。领域检查由 [ADR 0037](../adr/0037-experiment-submission-first-delivery.md)拥有。

主循环的职责及代码落点见[架构现状](../architecture/core-architecture-current-state.md#31-当前主循环的职责混合)。[主循环边界 Spec](../optimization/to_verify/conversation-loop-boundaries.md)拥有待验证的整理方案。

模型决定开放语义和下一步 Proposal；代码决定 schema、scope、policy、唯一推导、预算与不变量；执行系统产生 execution fact；Verifier 和 Completion Gate 分别判断语义满足与 required result contract。

ConversationService 提交模型决策产生的 `DecisionFeedback` 时绑定 `decision_turn`，Journal 恢复后仍可把每条反馈与原调用配对。可修复的拒绝随下一步模型请求送达，主决策和 token 预算及运行截止条件控制是否发起下一步。[Runtime 拦截反馈](../context/runtime-feedback.md) · [运行预算](../budge/README.md)

终止计划没有可执行活动项，直接提交新工具仍会被拒绝。反馈明确允许模型提出后续计划，沿已有交互模式与唯一活动项准入继续执行；不把历史已完成工作项重新标为未完成，也不把计划终止等同于用户任务完成。

Conversation 把本轮 `EffectiveCapabilities` 物化为逐动作 `ModelActionDefinition`，服务提供方通过原生工具调用返回动作名和 typed 参数。Tool/Agent 动作 Schema 不暴露 `plan_step_id`；模型通过独立 `control_working_plan` 修订进度，最多一个 `in_progress`；执行系统有活动项时关联它，没有时记录空关联，不用进度完成禁止工具。completed 可因新证据重开，历史执行事实不可改写。Provider Adapter 返回结构化原调用，Conversation 的模型接口 decoder 再将合法 wire 解码为现有 Proposal；Admission、权限、预算和执行网关仍在模型之外决定是否执行。

原生 function.arguments 只含该操作的直接业务参数，精确工具名、Schema 与解码由同轮 Definition 绑定；内部 Proposal 的 kind、调用身份和执行字段由 Runtime 恢复。实验工具按既有 descriptor 恢复领域 action，不要求模型重复输出通用包装。结构反馈使用实际 wire 坐标、原调用及缺失字段，不解析英文报错或自动填值。见[工具模型接口](tools.md#当前生产链路)与 [ADR 0043](../adr/0043-direct-code-agent-tool-parameters.md)。

主循环使用 `action_choice=auto`，有调用时先处理调用，无调用的完整合法 assistant 正文由回答模块解释为候选。内部 typed 输出工具按请求声明要求输出；服务提供方参数适配由[模型组合](../architecture/cross-cutting.md#2-模型调用的实际组合)拥有。

当前原生引用候选由 `FinalMessage.segments` 唯一保存正文及引用，`message` 仅为按序拼接的只读属性；旧正文写字段已删除，外部 `ConversationMessage.content` 仍为字符串。Runtime 交付已提交的正文。最新完整提交与原子修订契约见 [ADR 0031](../adr/0031-complete-final-revisions.md)，完整交接检查点已成立，局部合并仅有 Offline 消费证据，完整 E2E 未通过。原生分段迁移与证据边界见 [ADR 0023](../adr/0023-native-answer-segments-and-visible-citations.md)。

Plan 是否开始新一轮以同一会话和身份下 Journal 已接纳的 answer 为边界。未交付任务的修订保持 Plan 身份，跨轮恢复保留该 Plan 的成功执行资料。普通进度更新直接继续，用户要求先审阅时用工具进入等待。读写字段及可见性见[本地工具](../context/local-tools.md#5-conversation-直接声明的本地动作)，整体决定见 [ADR 0025](../adr/0025-revisable-plan-progress.md)。

无工具调用的完整 Markdown 正文形成 `answer` 候选。模型单独调用 `control_report_turn_status(message, disposition)` 时形成 `limitation` 或 `failed` 候选。两者进入同一 `FinalMessage` 出口。有工具调用时，正文用于说明当前动作。空白、reasoning、截断或非法角色不形成候选。交付前检查预算、计划及未决执行。回答被拒后，原稿及真实反馈回原循环，模型继续取证或重新提交完整回答，见 [ADR 0049](../adr/0049-answer-regeneration-in-original-loop.md)。

意图判断及后台来源修订使用 `prompted_json`，以通用 Schema 指令、原始 JSON 文本和严格类型／来源校验承载，不请求工具或 API 格式功能。其他已迁移的内部 typed 能力使用原生输出声明，由 Infra 通过 LangChain 公共转换导出参数。两类承载都保留原件，按请求执行有限修复，不强转业务值。模板与版本见 [Prompt Registry](../llm-prompts.md)，验证范围见[统一设计 §15](../optimization/to_verify/conversation-loop-schema.md#15-内部意图判断采用提示式json的候选)。


### 回答测试模式

使用 `PERSONAL_AGENT_ANSWER_RESULT={"test_mode":true}` 启动测试部署。`test_mode` 默认 `false`。Runtime 在创建对话运行时绑定这项配置。

普通模式通过独立的 `control_request_clarification` 提交需要用户回答的问题。它独占当次模型调用。Runtime 保存调用身份和实际问题，并以 `clarification_required` 向客户端返回。客户端在同一会话继续发送用户回复，主循环按原时间顺序消费问题和回复。普通答案由无工具调用的完整正文提交，限制或失败由独立状态报告提交。

LongDS 无人值守入口采用测试模式。步骤声明省略 `control_report_turn_status`、`control_request_clarification`、`control_restrict_execution` 和 `control_working_plan`。工作清单能够进入人工审阅，因此在该模式中一并撤下。请求构造和 Runtime 解码消费同一份声明，未声明调用沿原路径拒绝。模型以普通 Markdown 交付可确认的结果，并在正文说明局限或缺失依据。真实执行失败、预算和权限仍由 Runtime 处理。配置随答复协议绑定到运行及会话。[t12 依据与验收](../optimization/to_verify/conversation-control-tools.md#无人值守评测的流程控制)

早期独立澄清验证覆盖中英文以及当时的目标待维护和普通答复阶段。正常交互允许独立提问和接续用户回复，无人值守声明拒绝该调用。[澄清协议和历史验收](../adr/0055-unified-conversation-answer.md#澄清由独立工具提交)

整稿 verifier 注册为 `workflow_activity`，由运行系统调用并生成 `SemanticVerificationReceipt`，不进入模型可见能力。Verifier 聚合 `passed|failed`；运行系统将失败反馈交回主循环，模型可重新作答或继续取证。下一轮额度耗尽时停止。

新主决策在能力物化前检查步数、token 和截止。普通工具额度耗尽后，Runtime 在派发前拦截调用，有决策余额时提示模型基于已取得的结果作答。已有付费原件可继续解码，交付仍经过适用的业务结果检查。用量阈值按已知消费检查，在途请求可超出阈值。[预算执行](../budge/README.md#主决策与工具额度独立) · [评测盘点](../evals/02-current-case-inventory.md)

正常动作批次在 Plan／continue 准入后、工具持久接受前，先由现有 Journal 提交本批已发生的模型费用、Context 和已接纳 Plan。后续提交写完整用量并保留 latest 业务事实，两个动作不重复累加同一响应费用；提交失败不继续派发。该顺序的真实阶段反事实已验收，完整重启与交付仍独立验收，见[研究 Spec](../optimization/to_verify/verify_results/research-experiment.md#2-决策状态先于持久接受)与 [ADR 0035](../adr/0035-research-experiment-artifact-delivery.md)。

## Context materialization

每次模型调用按以下顺序构造输入：

1. visibility/scope 过滤；
2. 已授权的附件及按任务选定的会话历史；
3. capability/tool schema 投影；
4. committed Observation/Feedback；
5. 适用的计划恢复和技能目录。


Conversation 的查询执行说明与可引用来源由[Context 专题](context-engineering.md#查询执行事实与来源证据)统一定义；原 Context 路径消费带查询说明的引用投影，不增加查询缓存或新循环。整体 Context 候选的撤回边界见 [ADR 0026](../adr/0026-separate-query-facts-from-cited-evidence.md)。

## Durable execution

应用内 Research 及其内置 Procedure 已退役。[ADR 0062](../adr/0062-remove-research-tools.md)

通用 Procedure 目录、CLI 的流程评测登记、部署与试运行、步骤投影校验器，以及执行回放管理接口和它们的存储与契约已于 2026-12-04 删除。删除前这些接口在 `src`、`evals`、`scripts` 中没有生产消费者。见[删除记录](../optimization/completed/procedure-replay-admin-removal.md)。

`runtime/run_manager.py` 的运行与 lease 原语、`execution/contracts/journal.py` 的执行日志契约和 `infra/storage/postgres_run_repository.py` 仍没有调用方，不属于本次删除。

- Conversation Journal 保存会话顺序、冻结的前驱修订、本轮原话、typed inputs、用量、执行顺序、最终消息和工作清单。全量会话消息由已提交事实重建。
- 待确认的工作区变更和执行回执留在原 Turn 中，恢复时继续使用同一命令身份。
- 外部子智能体按已登记的运行和 provider task identity 恢复。
- replay 复用冻结 Command 和已提交副作用，不重新调用模型生成它们。当前不提供响应结束后继续运行的动态调查能力。

## Model retry

Model Port 统一拥有传输重试；Schema 或语义错误按各自输出协议处理，不当作临时网络故障。主循环设置 `max_output_repairs=0`，无效动作由 Application 决策循环反馈和修复；Adapter 不隐式重新生成。结构合法但未声明的动作由 `decode_model_action_invocations` 拒绝，整批不执行，原调用和字段诊断交给下一轮模型。Adapter 不猜测参数、补造调用身份或改写业务值。

内部 typed 能力保留各请求声明的有限修复次数，并在同一承载中修复。部署的默认结构化承载由 `STRUCTURED_OUTPUT_TRANSPORT` 选择，请求级 `native_tool` 或 `prompted_json` 使用各自声明；失败不自动切换格式。配置与服务提供方差异见[环境说明](../env.md#provider-选择与参数绑定)。

每份完整响应先保存原件与实际费用，恢复通过稳定调用身份和 continuation 优先解码已付费输出，Journal 原件只存一次，Trace 保存 typed 引用。失败携带已完成响应的用量，外层重试累计失败与恢复消费；后续传输失败不抹去先前已知费用。缺失的输入或输出用量保持未知，`total_tokens` 记录已知下界，延迟覆盖整个操作与等待。协议、原件和恢复契约见 [ADR 0045](../adr/0045-native-intent-loop-and-recorded-model-output.md)。

## Grounded answer

Conversation 拥有最终答复。模型根据当前目标选择可读附件、网页和已授权的 MCP 工具，引用实际取得的材料，适用的核验与完成门禁按同一答复契约执行。[检索与证据推理](retrieval-reasoning.md)

## 可观测与评测

- `InteractionTrace` 记录 typed inputs、usage、context composition、执行顺序和 final message；
- `conversation.model_failure` 记录 component、stage、operation、reason code、Provider host/status、retryable，以及同一 typed `ProviderFailureDiagnostics`；服务方业务错误码、错误类型、信息、请求 ID 和 `Retry-After` 在 Adapter 中按白名单提取。连接失败另保留最多八层异常类型及允许的传输异常消息、`ModelTransportDiagnostics` 快照。每个字符串最多 512 字符，密钥、认证值和 URL 脱敏；SDK HTTP 错误的完整字符串、响应体、Prompt 和 action 参数不进入诊断日志。现行 retry 的 scheduled/exhausted 日志沿用该对象，缺失仍未知；
- 完整工具响应被 `content_filter` 拒绝时，Adapter 在动作解码前停止且不重试，通过原错误对象携带真实响应和 `provider_response_complete=true`。Conversation 按原计量器保存其中的实际 usage；该标志不代替用量字段完整性，缺用量仍未知，真实断流仍按原规则标未知。完整过滤既不执行动作，也不进入参数修复；
- `llm.http.headers` 在正文读取前记录真实状态、白名单头和头到达时间；`llm.http.failed` 记录失败阶段，`llm.http.body_closed` 记录首末正文块时间、块／字节数及是否完整读取。每个物理请求有独立 `attempt_id`，状态随 Request 传递；时间以该请求开始为原点。`connect_host/port` 来自实际 TCP 连接事件，`peer_host/port` 来自当前 socket；复用连接时前者可缺失，未知不回填代理环境值。这些事实不代表 SDK 解析完成、用量完整或用户目标完成；
- SDK 在 SSE `[DONE]` 后正常关闭 HTTP 迭代器产生的 `GeneratorExit` 不记录为传输失败。原始 HTTP 正文未迭代至末尾时 `body_complete` 仍可为 false，须结合最终 SDK 完成观察判断模型响应是否完整；
- 公开数据集按各自入口保存运行身份，以及实际取得的评分、用量和耗时。正式发布证据按目标版本归档。[评测运行与发布](../evals/04-running-and-release.md#正式发布验证)

## 不变量

- Runtime 不从关键词猜 intent、payload 或业务 plan；
- Proposal、Observation、Receipt、Verification 与 Completion 互不冒充；
- Tool schema 不是权限，Gateway 才产生受治理执行事实；
- 一个业务事实只有一个 owner 和写入口；
- 没有失败 baseline 与生产消费者时，不增加 Planner、Workflow、checkpoint、Registry 或兼容层。

REST 查询和会话 SSE 共享已提交交付的安全错误投影，分别标明模型输出协议、上游请求或本地运行错误。需要先于下一次模型决策完成的评测计算通过决策前扩展加入，纯采集者跟随会话提交。[API](../api.md#sse-响应) · [ADR 0068](../adr/0068-web-session-observation.md)

旧核验实验及当时使用的配置见[历史评测](../optimization/to_verify/verify_results/analysis-correctness.md)。
