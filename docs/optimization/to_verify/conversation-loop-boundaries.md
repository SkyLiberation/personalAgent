# 会话主循环与 Journal 职责

当前分工见[会话架构](../../architecture/core-architecture-current-state.md)和[工具专题](../../topics/tools.md)。本页保留已实施的轮次与步骤契约，以及 Journal 拆分尚待回放的检索实验检查点。

## 工具粒度和模型可见面的收敛

可见的工具取决于当前步骤的声明、调用方权限和执行环境。工具专属的准入、调度及结果投影由对应能力处理。[工具装配](../../topics/tools.md) · [工具贡献与真实回放](conversation-tool-contributions.md)

## 3.11 Context 压力与压缩

主循环在历史超出预算时处理可重读回执与摘要，检查压缩后请求的实际大小。对研究实验，E3 须在自然压力下观察到原件被恢复、剩余工作继续推进并按原要求交付。LongDS 的独立压缩记录按该次工作负载解释。[当前压缩实现与阈值](../../context/context-management.md#1-历史压缩) · [E3 判据](research-experiment-acceptance.md#22-用例与证明范围)

## Conversation 的 step/end 事件

同一个主模型 Step 可以分别提交模型响应、工具结果和答复候选。Conversation 在完成这一步的处理后发布统一的 `step/end`，供核验、进度等受信消费者订阅。

DeepSeek Harness 在处理一步及补记中断的工具结果后，于 `finally` 追加 `step/end`，负载为 `{turn, step}`。Session 先提交事件，再通过 `session/event` 通知监听器，逐个隔离异常。本项目复用 Journal 已保存的 Turn 和 Step 身份，采用同样的收尾时序和通知边界。 [DeepSeek Step 收尾](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/core/agent-loop/src/agent.ts#L357-L389) · [事件类型](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/core/session/src/types.ts#L314-L317) · [事件提交](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/core/session/src/index.ts#L667-L683) · [监听器异常隔离](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/core/session/src/index.ts#L152-L169)

- **L-06a 逐步通知。** `StepEndEvent` 的 `type` 固定为 `step/end`，`scope` 提供主体、会话和 Turn 身份，`step` 沿用 Journal 的主模型 Step 编号。进入下一次循环前，以及当前轮次驱动退出时，Conversation 按已提交的 Step 消费事实顺序发布。工具批次、副模型请求、审批准备和终答沿用所属 Step 的现有行为。已消费的失败步骤也可发布，事件表达一步收尾。可恢复的未消费 Step 继续由原流程处理。轮次恢复跳过驱动前已消费的 Step。
- **L-06b 可选订阅。** `AgentRuntime` 构造时通过 `session_event_listeners` 装配同步监听器。各监听器按装配顺序收到同一个不可变事件。异常只记诊断，其余监听器照常接收。监听器负责短时处理，返回值不参与执行或交付决策。默认订阅为空，主循环跳过派发，不增加 Journal 记录或外部调用。Journal 继续持有唯一持久事实，事件为进程内通知。核验回写、权限判断和 Completion 消费各自具名契约。
- **实施与验收。** 用同一订阅接口移除专用 `verifier_step_hook`，沿用现有组合根和步边界。以 [DynaRev 封存](../../problems/DynaRev/cruise-steering.md) 的 9 个 Step 修订及 [Netflix Task 2 第 2 轮](../../../.tmp/longds-persistent-bash-pair-2g-20261125/personal/turn-02.trace.json) 的已交付快照回放。验收事件类型和原身份、逐步顺序、重复观察、工具结果、终态和恢复。两个订阅者中第一个抛错后，第二个仍收到该事件。以源码对照验证空订阅沿原模型、工具和提交路径执行。执行一轮离线回放及适用静态检查，外部模型请求预算为零。遇到事件漏发、重发、监听器互相阻断或默认路径语义差异即停止并修正。

**验证结果。** DynaRev 的 54 个提交修订回放得到 9 个有序事件，两个监听器都收到每个 Step 一次。首个监听器在 Step 2 抛错时，另一个仍收到同一个事件。Netflix Task 2 第 2 轮的两个 Step 与工具结果通过回放。恢复已交付轮次时，空订阅和带订阅返回同一答复，旧 Step 未再次派发。源码对照确认空订阅沿原循环。验证没有调用外部模型。 [离线回放报告](../../../.tmp/step-end-20261127/report.json)

## Conversation 的 turn/start 事件

DeepSeek Harness 在轮次开始时追加 `turn/start`，再领取首步输入和执行 `agent/pre-step`。工作区变更插件通过 `session/event` 消费这一事件并开始记录本轮活动。这里复用已有的 Conversation 事件订阅和 Journal 的首次提交，提供同样的轮次开始通知。 [DeepSeek 主循环](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/core/agent-loop/src/agent.ts#L323-L349) · [工作区变更订阅](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/deliverables/workspace-changes/src/index.ts#L148-L157)

**L-06c 轮次开始通知。** Conversation 成功提交新 Turn 的初始 Journal 记录后，先通过 `session_event_listeners` 同步发布 `TurnStartEvent`，再调用入口原有的 `on_registered` 并进入首步。事件携带 `type=turn/start` 和作用域 `scope`。重复提交、恢复及同轮接续复用已有 Turn，因此跳过开始事件。首步失败不改变已经提交的轮次开始事实。宿主的 `on_registered` 继续负责向调用方返回轮次标识。两个生命周期事件共用监听器派发和异常隔离，Journal 保有唯一持久事实。订阅为空时跳过事件构造和派发。

**实施与验收。** 扩展既有事件类型，合并两处会话事件的派发逻辑，触发点留在首次 Journal 提交处。使用 [DynaRev 的封存自然输入](../../problems/DynaRev/cruise-steering.md)经 `ConversationService.respond` 回放到首个模型 Port，核对新轮次初始记录可读、事件先于宿主登记回调和首步、重复提交及恢复时无重复通知。一位监听器抛错后，另一位仍收到同一事件，模型请求与空订阅对照一致。复用既有 `step/end` 封存回放检查事件分发收敛后的兼容行为。各场景运行一次，外部调用预算为零。遇到顺序、身份、去重或默认行为差异即停止并修正。

**验证结果。** DynaRev 原始输入在两种装配下均到达相同的首个模型请求。带监听器时，初始 Journal 记录可在 `turn/start` 回调中读取，此时首步尚未登记。首次提交、重复提交和恢复合计只发布一次。一个监听器抛错后，另一个继续收到同一事件。DynaRev 与 Netflix Task 2 的 11 个 Step 通过原有 `step/end` 回放。验证停止在离线模型 Port，外部模型请求为零。 [回放报告](../../../.tmp/turn-start-20261127/report.json)

## Conversation 的 user/message 事件

DeepSeek Harness 在消息进入 Session 日志后，通过 `session/event` 通知观察者。其 `UserMessage` 携带正文和来源，监听器可区分真人输入与运行时上下文。Conversation 采用相同的提交后通知模式，覆盖用户实际提交的新轮输入和同轮补充。模型请求内物化的上下文仍由各自的生产者拥有。[DeepSeek 消息提交](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/core/agent-loop/src/agent.ts#L450-L469) · [消息事件契约](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/core/session/src/types.ts#L319-L325)

**L-06d 用户消息通知。** 不可变的 `UserMessageEvent` 携带作用域、用户原文 `content` 及来源 `source`。新轮输入在首次 Journal 提交后、`turn/start` 之后发布，`source` 为 `user`。同轮补充在 Journal 领取并提交时按接续顺序发布，`source` 为 `steering`。重复提交和轮次恢复复用已有记录。只有本次首次提交的输入和刚接续的补充产生事件。进程内通知复用 `session_event_listeners` 和现有异常隔离，日志只记录事件身份及异常类型。空订阅跳过通知分支。

**实施与验收。** 复用新轮首次提交与 Journal 接续入口。正常循环和限制收尾共用补充领取协作，沿用原存储与模型输入。用 [DynaRev 封存输入与补充](../../problems/DynaRev/cruise-steering.md)离线回放 `ConversationService.respond`。核对原文、来源和顺序，首次消息在首步前发布，补充仅在入队后正式领取时发布。重复提交和恢复不重发。对照默认与带订阅的模型请求，复用原 `step/end` 回放验证既有通知。检查限制收尾复用同一领取入口。外部模型请求预算为零，发现原文、顺序、重复派发或空订阅差异即停止并修正。

**验证结果。** 按 DynaRev 归档的实际预算离线回放，新轮输入和第 7 步后的已提交补充各产生一次事件。两个事件的原文、来源和作用域均与记录一致，重复提交和恢复未重发。带监听器和空订阅的首步及补充接续模型请求摘要分别一致。一位监听器抛错后，另一位仍收到原文。限制收尾通过同一领取入口，DynaRev 和 Netflix Task 2 的 11 个 `step/end` 已有回放通过。验证停止在模型 Port，未发起外部请求。 [回放报告](../../../.tmp/user-message-event-20261127/report.json)

## 3.20 Session、Turn 与 Step 生命周期

**状态（2026-11-19）**。服务端持有有序会话历史，正式入口只提交本次用户输入。SQLite 接管新轮次及其修订。验收范围见下文。[现行架构](../../architecture/core-architecture-current-state.md#32-会话运行与主决策的现状) · [ADR 0054](../../adr/0054-session-run-step-journal.md)

### 问题与目标

用户换设备或重启服务后，希望凭原 `session_id` 和一句新问题继续。优化前，文件 Journal 能找到同主体的候选轮次，但 `prior_analysis_turns` 还要求客户端消息以候选轮次的原输入开头，紧接该轮已交付的助手消息。LongDS 第 17、18 轮的同一真实输入反事实中，提交原前缀匹配到 1 个前驱，只提交第 18 轮原话匹配到 0 个。差异发生在模型派发前。任务 2 第四轮还曾误删第二轮的同号核验回执，跨轮历史中的动作身份必须带所属 Turn。[LongDS 基线](../../../.tmp/session-run-step-20261115/history-baseline.json) · [同号回执反例](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/analysis-goal-maintenance.md#L1332)

| 编号 | 行为规格 |
| --- | --- |
| L-12 会话接续 | 每个认证主体下的 `session_id` 对应一条有序历史。续聊只提交本次用户输入，Journal 确定可接续的上一轮。会话不存在或对当前主体不可见时拒绝。同一 Session 内只允许追加。 |
| L-13 轮次与恢复 | 新输入创建一个 Turn，冻结原话、附件、前驱和执行绑定。重试取回同一 Turn。审批、断连和进程重启按原 `turn_id` 恢复，未决副作用由原业务执行边界核对。 |
| L-14 步骤推进 | 每次主模型决策在请求前登记一个 Step。技术重试沿用原 Step；消费反馈后发起下一次主决策时分配下一 Step。同一个 Turn 可以有多个 Step，也可在首次决策前因前置条件结束。 |
| L-15 评测与 Bash | Toolathlon 每次用例执行先分配独立 Session，再提交题面创建首个 Turn。回放或续跑同一执行时保留原身份。Bash 容器默认按 Turn 延迟创建，跨该 Turn 的 Step 复用，每条命令独立启动进程。 |

### 从 DeepSeek Harness 采用的边界

DeepSeek Harness 固定于 `2e39e70496aa02986ca6a820c5d497e816b69d7e`。headless 指定 Session ID 时，先检查已有会话，取得写句柄并读取持久事件，重建 Session，再将新问题交给 `agent.followup`。模型请求从 Session 派生消息。LangGraph 的独立对照也由服务端根据 `thread_id` 和可选检查点身份读取持久状态及未决写入。本工程采用身份定位、有序提交和从已提交事实重建历史。[headless 恢复](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/bundle/headless/src/index.ts#L255-L302) · [追加新输入](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/bundle/headless/src/index.ts#L416-L421) · [模型消息派生](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/core/agent-loop/src/agent.ts#L732-L749) · [LangGraph 检查点消费者](https://github.com/langchain-ai/langgraph/blob/7d6b5790ba84ce38c26f27a533d8419a31103c36/libs/langgraph/langgraph/pregel/main.py#L1428) · [SQLite 读取](https://github.com/langchain-ai/langgraph/blob/7d6b5790ba84ce38c26f27a533d8419a31103c36/libs/checkpoint-sqlite/langgraph/checkpoint/sqlite/__init__.py#L216-L270)

DeepSeek Harness 的冷恢复会给中断尾部补结尾与缺失工具结果。本工程有待确认 Command 和按原轮次接续的契约，因此保留原 Turn 及其已提交的执行事实。遇到已派发而无回执的动作，由原执行责任主体核对，结果未知时禁止盲重派。已交付澄清问题或计划审阅提示属于可接续的轮次边界，用户自然语言回复开启下一 Turn。工作区批准和知识保存决定仍作用于原 Turn。知识删除沿既有生命周期 Command 决定入口处理，Conversation 按原 Turn 读取其结果。[DeepSeek Harness 尾部修复](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/core/agent-loop/src/index.ts#L793-L818) · [现行原轮次接续](../../../src/personal_agent/application/conversation/service.py#L580)

### 事实归属与提交

| 对象 | 权威事实 | 责任 |
| --- | --- | --- |
| **Session** | 认证主体、`session_id`、所属 Turn 的序号 | Conversation 接收新输入。Journal 依据同一 Session 的已提交顺序确定末轮，分配下一序号。 |
| **Turn** | `turn_id`、会话内序号、本次用户原话、附件、前驱的 `turn_id` 和已提交修订、执行绑定、已有状态和结果 | Conversation 驱动原决策、授权、执行、核验和交付。前驱修订冻结当时接受的事实，后续读取不因旧轮次更新而改写前史。 |
| **Step** | `(turn_id, step_no)`、逻辑主模型调用及原件引用 | 主循环在派发前登记。逻辑调用用 `invocation_id`，传输尝试用 `attempt_id`。工具请求和回执沿原动作身份配对。 |

Web、CLI 和飞书进入同一个 Conversation 提交用例。认证后，Journal 按主体和 Session 读取最近提交的轮次。首次提交在一个 SQLite 事务中登记带会话身份和幂等键的首轮及其初始修订。续聊在事务中分配下一序号并冻结前驱修订。会话锁约束同一 Session 的运行和恢复。SQLite 存放于单主机持久卷，模型调用、外部执行和等待确认都在数据库事务外。登记成功后才派发模型。[Runtime 装配](../../../src/personal_agent/orchestration/runtime.py) · [提交用例](../../../src/personal_agent/application/conversation/service.py) · [SQLite Journal](../../../src/personal_agent/infra/storage/sqlite_conversation_journal.py)

历史消费者按已提交顺序恢复原话、答复和适用的原生交互。SQLite 每轮保存本轮原话和前驱的已交付答复投影，各修订保存 typed 事实及原件引用。投影同前驱修订绑定，每一轮只保存一次。原始模型请求和响应仍按调用保存为文件。现有任务选择、可见性、工具配对及压缩决定最终入模范围。[主循环上下文](../../context/agent-loop.md#1-目标与输入责任)

### 正式入口与评测

普通 Web 补充指令经会话输入入口，以 `steer` 和原轮 ID 受理。入口和恢复契约见 [ADR 0067](../../adr/0067-web-session-input-inbox.md)。

### 终答提交前接续（L-18）

**需求与基线。** 普通 Web 对话生成可交付的回答后，受信调用方可在提交终答之前完成最后一次补充投递。DynaRev 邮轮历史严格试次两端均为 3/5，第二次修订在 DeepSeek Harness 的补发试次进入原轮并完成 5/5。personalAgent 已证明原轮接收第一条用户消息，现有 DynaRev 入口仍拒绝为其开启提前收尾补发。第一个缺少的环节是可等待的终答候选通知。 [原始归档](../../problems/DynaRev/cruise-steering.md) · [DeepSeek Harness 收尾顺序](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/core/agent-loop/src/agent.ts#L400-L406)

**职责与实施。** Web 组合可向普通 Conversation 提交传入可选的同步通知。Conversation 在候选通过原有核验后、写终答前等待通知返回。已有排队补充时直接进入现有 Journal 提交检查。通知没有业务数据，DynaRev 适配器为每条独立试次装配一个本机端点，按原评测规则决定是否补发，继续使用鉴权的 `/steer`。通知请求超时为 15 秒，传输或 HTTP 失败由试次记录。Journal 原子判断能否提交终答，遇到排队补充时保留候选过程并接续原轮。默认 Web 组合无通知消费者。移除评测参数对 DeepSeek 单方的限制，保留严格里程碑作为默认策略。

**验收 L-18。** 用已封存邮轮试次核对基线提前收尾及指令原文。目标由正式 Web 入口运行同一个 DynaRev 样本，保持模型与上游评分条件，启用补发策略。机制判据为至少一次终答前补发、原轮 HTTP 202、该原文在后续实发模型请求中只出现一次、最终只发布一次终态。两条原文同轮消费及五项约束全部满足为整题通过，分别报告机制与整题。相邻反事实为通知未产生补充时正常提交终答。一次 live 试次，模型总预算 160 万 tokens、评测限时 600 秒，遇环境失败保留归档，有界诊断再决定是否复跑。无新权限入口或存储 Schema。采用失败时撤回通知与评测接线，继续保留既有 `/steer`。

**验证结果（2026-11-24）。** 正式 Web 实跑一例。第一条经网页里程碑送入，第二条经终答提交前通知送入。两条均收到原轮 HTTP 202，原文在实发模型请求中各以用户角色出现一次。评测器没有剩余指令时，第二次通知返回后正常提交终答，SSE 只发出一次 `done`。机制判据通过，原题上游评分 5/5。 [运行命令与证据](../../problems/DynaRev/cruise-steering.md#2026-11-24-personalagent-提前收尾补发验证)

| 操作 | 入口契约 |
| --- | --- |
| 创建与续聊 | 会话输入入口按 `followup` 受理。首次显式传 `create_session: true`，续聊提交新的请求标识。未知或不可见会话返回 404，重复创建返回 409。 |
| 重复提交 | 沿用 `submitted_turn_id` 根据主体、Session 和 `client_request_id` 得到稳定 `turn_id`，先查原 Turn。冻结操作类型、输入、附件和执行绑定相同则返回原 ID 和状态，仍执行中返回 202。请求键相同但绑定有变化时返回 409，且零新派发。 |
| 新输入遇到未结束轮次 | 若末轮正在执行、可恢复未结束、等待阻塞性结构化决定或还有未决副作用，返回 409，并在权限允许时指向原 `turn_id`。恢复或决定处理完，且原轮已到可接续边界后，用户可再次提交新输入。已交付的澄清或计划审阅提示允许下一条自然语言输入。 |
| 查询、恢复与决定 | `GET /api/conversation/turns/{turn_id}` 只读。原 `resume` 和各决定入口继续定位同一 Turn，检查认证主体、入口权限和原执行绑定。从原输入、Step 和回执接续，已结束则返回原结果。 |
| CLI | 显式选择新会话或传已有 `session_id`。新会话可由 CLI 生成 ID；提交时携带请求键，结果显示 Session 与 Turn 身份。脚本重提沿用原请求键，显式恢复使用 `--resume-turn-id`。 |
| 飞书 | 已认证事件提供现有渠道 Session ID 和 `event_id`。Conversation 在同一事务内为首个合法事件创建 Session，后续事件只追加。事件重投读取原 Turn 及已登记附件。用户可以在原会话发送 `恢复轮次 <turn_id>`。 |
| SSE | 已接入的 Turn 通过只读 `GET /api/conversation/turns/{turn_id}/events` 观察。断开后可用原轮次重读。 |

例如，第 17 轮列出了五个待复核的市场。客户端丢失本地聊天记录后提交 `{"session_id":"S","client_request_id":"r18","text":"复核上一轮列出的五个市场"}`。Journal 读取已提交的第 17 轮答复，建立第 18 轮并冻结前驱。若第 17 轮仍待工作区批准，返回 409，用户从原轮次处理批准。

前驱确定本次可读取的历史。Agent 依据用户原话和可见历史解释新请求。统计口径等指代有多种合理解释且会影响结果时，沿现有澄清流程询问用户。[每轮接续顺序](../../context/agent-loop.md#2-每轮接续顺序)

Toolathlon 的 Runner 为每次用例执行生成独立 `session_id`，同一个值进入 Bash 部署授权、首个请求和归档。批准操作恢复原 Turn。新的用户输入创建同一 Session 的下一 Turn。原题、工具集合和评分器由现有评测负责。[Toolathlon 比较入口](../../../evals/Toolathlon/compare/suite.py)

Bash 执行适配器从 `ExecutionScope.turn_id` 取得轮次身份。普通输入、Toolathlon 共享工作区和部署网络许可由现有授权决定。Toolathlon 的任务卷由该次用例环境管理，Bash 命令和评分器消费同一份交付文件。普通和 MCP 许可在 Turn 终态释放容器，可恢复暂停保留原身份、期限和未决执行处理。显式启用分析任务工作区时，命令仍保留各自的 Turn 身份，Docker 容器由任务许可回收。[Bash 生命周期](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/python-data-analysis-tool.md#L44) · [分析任务工作区](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/python-data-analysis-tool.md#L78)

### 会话作用域的身份命名

Journal 以同一对 Session 和 Turn 标识校验认证主体及轮次归属，旧作用域把它们写作 `thread_id` 和 `execution_id`。这使 Hook、工具和产物消费者必须各自理解旧名。DeepSeek Harness 在 headless 恢复入口按 `SessionId` 查找并附接历史，随后用 `followup` 提交新输入。Agent 将 `turn` 和 `step` 序号写入该 Session 日志，在 `step/start` 后派发模型步骤。本工程沿用自己的全局 Turn 标识和轮内 `step_no`，按标识所属生命周期命名作用域。[固定版恢复入口](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/bundle/headless/src/index.ts#L255-L296) · [固定版循环](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/core/agent-loop/src/agent.ts#L323-L369)

Conversation 的 Trace、轮次视图和 `ExecutionScope` 共用 `session_id`、`turn_id`，Journal、Hook、技能、工具网关、Bash 和产物服务直接消费这些标识。独立的直接工具、研究和离线复现使用 `run_id`。一个作用域只绑定一个 Turn 或独立 Run，Turn 必须绑定 Session。工具和策略审计按实际绑定提供 `session_id`、`turn_id` 和独立 `run_id`。子 Agent 仍有独立的 `agent_run_id`。部署配置中的工作区授权标识在装配时转为 Session 绑定。

部署切换时使用按当前契约初始化的 SQLite、产物目录和 PostgreSQL 审计表。新请求、命令、产物地址和子级提交使用当前字段形成确定性摘要。根据本轮要求撤掉旧作用域解码、旧摘要编码和审计迁移逻辑。[ADR 0054](../../adr/0054-session-run-step-journal.md)

改动前确认 LongDS 正式 Web 归档的 34 个 Turn 中，79 个已接纳 Bash 请求用旧作用域键表示实际 Session 和 Turn。候选验收复用 DynaRev 的原始输入，在新 Journal 经 Conversation 入口提交、重复提交和恢复，观察原身份及 Hook，再在新 PostgreSQL 表执行工具和策略审计过滤。用正式链路产生的新记录验证摘要一致、归属拒绝及可恢复读取。隔离验证使用固定模型响应或模型入口截点，外部模型调用预算为零。出现身份变化、错绑或丢失已提交结果即停止切换。[LongDS 原始报告](../../../.tmp/longds-openblas-one-20261125/personal/report.json)

离线结果覆盖 DynaRev 的两次正式应用入口装配和归档中的 54 个修订。重复提交和恢复复用原 Turn，首个模型请求摘要与归档相同，9 个 Step 按序发出，已交付答复可原样读取。LongDS 的首轮用 13 条已归档命令验证新绑定、SQLite 冷读、跨 Session 和跨主体拒绝及产物重试。新 PostgreSQL 表通过两个审计入口分别查询轮次与独立运行，错配 Session 返回空结果。外部模型调用为零。[轮次回放结果](../../../.tmp/scope-identity-20261127/conversation-report.json) · [工具绑定结果](../../../.tmp/scope-identity-20261127/bindings-report.json) · [审计验证命令](../../../.tmp/scope-identity-20261127/postgres_audit.py)

### 存储启用与验收

运行时在 `conversation_journal` 下初始化 SQLite。既有 `interaction_runs` 保留为原始归档。新库从新会话开始，旧会话不会由新入口接续。LongDS 的真实归档只用作隔离验收输入。

| 验收 | 实际用例及通过条件 |
| --- | --- |
| L-12 | 对 LongDS 第 17、18 轮原档，旧契约和新契约各回放一次。在新进程只提交第 18 轮输入，在主模型适配器派发边界截获拟发请求，第 17 轮的可见原话、答复、授权工具回执及原生配对应和旧正确分支一致。两个对照固定模型和适配器配置。未知 Session 或另一主体的 Session 零披露、零写入。随后用现有 LongDS 自然请求沿正式 Web 入口验证跨进程继续，只发新输入，交付须满足前轮口径和本轮结果判据。SSE 同一用例核对首事件身份，断连后读回同一 Turn。 |
| L-13 | 用首轮 REST、工作区批准及拒绝的真实归档回放。覆盖相同键重复、同键改正文、两个不同键争同一 Session，以及已接纳无回执、已支付响应的恢复。CLI 和飞书各回放首轮和一条重复输入。单次接续只有一个新 Turn，首轮未结束时并发请求未创建新轮次，原 Step 和回执仍归原 Turn，未知副作用时新增派发为零。 |
| L-14 | 复用 task2 第四轮第 7 至 11 次实际请求及 Toolathlon 压缩检查点。四份同号反馈仍归属原 Turn 和 Step，已保存响应落回原 Step，下一主决策取得后继序号。 |
| L-15 | 回放 Canvas 8 条、LongDS 2 条正式轨迹的 Bash 命令，分别验证同 Turn 只创建一个容器、命令进程独立、输出和可写位置保持。用两个 Toolathlon 用例执行身份验证 Session 及卷相互隔离，含一次确认恢复和同 Session 后续新 Turn 的边界对照。接入后由现有 Canvas 官方评分与普通附件哈希复验用户结果。 |

首段 Web 验收用真实模型从附件计算正确的 SHA-256。记录 4 个主决策 Step，2 条 Bash 命令共用一个容器。登记前的并发提交返回 409，登记后未结束的重复提交返回同一 Turn 的 202；完成后的重复提交及显式恢复返回同一结果，用量和 Journal 版本保持一致。修改输入返回 409，跨主体访问返回 404。SSE 的结束事件交付正确回答，REST 可以按事件中的 `turn_id` 读取对应 Step。[REST](../../../.tmp/turn-v1/rest-final/report.json) · [SSE](../../../.tmp/turn-v1/sse/report.json)

Toolathlon Time 读取和工作区批准、拒绝三例通过，使用各自的 Session。待批准及已批准或拒绝的重复提交读回原 Turn，拒绝后新的自然输入建立同一 Session 的新 Turn。Canvas 真归档的 6 项 Step 局部回放覆盖派发前登记、重试、保存响应恢复、后继编号与压缩位置。task2 的 4 组历史核验回执保持原轮次归属。该组证据对应 Turn 和 Step 首次切换。[Time 读取](../../../.tmp/turn-v1/time/report.json) · [工作区批准](../../../.tmp/turn-v1/workspace-keyed/report.json) · [工作区拒绝](../../../.tmp/turn-v1/workspace-reject/report.json)

切换后的 Canvas 原题提交正式答复和工作簿，官方评分匹配 9/9 门课程。Journal 保存 47 个连续 Step。19 条 Bash 命令使用 19 个不同 Exec，均在同一容器中完成。评分器从任务网关导出共享工作簿，Turn 结束后 Docker 已回收 Bash 容器。[正式用例](../../../.tmp/tv1canvas/canvas-arrange-exam/personal/report.json) · [官方评分](../../../.tmp/tv1canvas/canvas-arrange-exam/personal/grader.log) · [容器与 Step 检查](../../../.tmp/turn-v1/canvas-report.json)

历史隔离 Journal 已复建 LongDS 第 1 至 18 轮并在重开数据库后逐条恢复第 18 轮历史。另用 29 个旧 Run 复建历史，58 份目标输入摘要与原记录一致。已付费响应按原 Step 恢复，原请求和响应逐字节一致。这些归档记录原隔离 Journal 的局部机制。[历史回放](../../../.tmp/session-run-step-20261114/after-simplification.json) · [隔离 Journal 结果](../../../.tmp/session-run-step-20261115/candidate-report.json)

本次 SQLite 回放从真实 LongDS 归档重建 17 轮，逐字节核对 84 次模型调用的原件，并由现行 Conversation 用例从本次输入还原第 18 轮的消息列表和选定前驱。重开库后以已提交修订定位历史，跨主体查询无可见轮次。[回放记录](../../../.tmp/session-journal-20261119/replay-report.json)

正式 Web 入口用真实模型通过 1 个两轮会话，停止服务后只提交原会话 ID 和第二轮问题，返回首轮约定的代号。SSE 首事件与最终答复指向同一 Turn，同键重试读回原轮次，改写已登记原话返回 409，换主体返回 404。浏览器另用回环传输验证了同键重试、刷新后恢复轮次身份及显式恢复。[Web 实跑](../../../.tmp/session-journal-20261119/product-report.json)

LongDS 第 18 轮沿正式 Web 入口在隔离服务续跑。提交原会话 ID、当轮原话和原附件引用，真实模型交付的六个目标名称与原归档一致。首个主请求的 40 条稳定消息与 11 组原生交换逐项相同，变化位于动态预算消息。该轮产生 8 次模型调用，771,699 tokens。审批和拒绝的两个真实阶段回放均保留原回执，等待确认时新输入指回原 Turn。LongDS 完整数据集官方评分和飞书真实投递尚未执行。[LongDS 定向实跑](../../../.tmp/session-journal-20261119/longds-target-report.json) · [回放记录](../../../.tmp/session-journal-20261119/replay-report.json)

### 长会话历史读取与回执匹配

LongDS NYC Task 2 在最后 7 轮的相邻模型请求间隔中位数为 45.4 秒。第 33 轮最后一次请求的只读回放耗时 27.8 秒，其中反复重建已提交前驱与逐条比较历史回执是两项独立开销。分别去掉重复读取和全列表匹配后，局部回放降至 16.9 秒和 12.5 秒，两项一起降至 2.3 秒。[真实运行](../../problems/longds/nyc-restaurants.md#task-2-与-task-3-对照评测) · [隔离诊断](../../../.tmp/nyc23-20261119/t2/local_gap_counterfactual.log)

DeepSeek Harness `2e39e70496aa02986ca6a820c5d497e816b69d7e` 冷启动先从持久日志装载 Session。`SurfaceManager` 记录最近处理的事件序号，将新事件折入已有视图。`Agent.buildRequest` 从该视图派生本步输入。正式 Task 2 通过 SDK、Session 和 agent loop 装配走这条路径。本工程采用复用已装载历史与按身份查找这两个原则。SQLite 继续提交完整修订，现有前驱绑定、视图筛选和恢复规则继续拥有业务语义。[DeepSeek 会话恢复](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/core/agent-loop/src/index.ts#L793-L818) · [增量视图](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/core/session/src/surface.ts#L618-L704) · [请求消费](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/core/agent-loop/src/agent.ts#L732-L749)

| 需求 | 实施与验收 |
| --- | --- |
| L-16 复用不可变前驱 | SQLite Journal 在 `exclusive_session` 内按数据库选出的身份及修订复用已解码的前驱。正式 `respond` 和工作区确认续接沿已有组合根消费。验证覆盖固定前驱与最新修订的读取差异、主体和会话锁作用域，以及重开 Journal 后从存储重建。当前轮的复用由下文增量修订扩展。 |
| L-17 加速回执匹配 | 历史投影按观察类型和动作或资源身份缩小候选集，再执行原对象相等比较。保留原消息顺序和运行反馈，身份相同而内容不同的回执仍须遵守原配对规则。替换全列表成员查找，变更局限于现有 Journal 与历史投影。 |

验证固定为同一 Task 2 的既有实际请求状态。用早期未压缩、后期已压缩和含失败回执的归档，在同一解释器回放现行及候选。固定计时预算字段，比较原生历史、消息、动作定义、投影摘要和拟发 HTTP 正文。第 33 轮局部请求构造至少减半。请求或修订读取出现差异即撤回对应改动。此项只验收确定性路径与局部耗时，整题耗时和评分按另一次完整运行记账。

实现与验证已完成。六份拟发请求正文一致，最新修订及被冻结前驱按原选择重建。第 33 轮回放达到局部耗时判据。[耗时与回放证据](../../problems/longds/nyc-restaurants.md#task-2-长会话优化回放)

### 轮内增量修订

Netflix Task 3 的前 31 轮有 187 次主模型请求。模型返回到工具网关启动累计 156 秒，工具网关完成到下次容量检查累计 148 秒。这些间隔包括多个 Runtime 阶段。可独立复现的存储开销是每次 Journal 查询重读修订正文，以及每次提交序列化全文。第 32 轮的 SQLite 中有 182 个修订，`facts` 合计 301.09 MiB。现有缓存只节省旧轮次的解码，当前轮及已缓存前驱的正文仍会从数据库取得。[采集记录](../../problems/longds/nyc-restaurants.md#netflix-task-3-双方对照2026-11-22) · [运行日志](../../../.tmp/netflix-task3-20261122/personal/server.log)

DeepSeek Harness `2e39e704` 在内存保留由事件序号推进的历史视图，持久层只追加新事件。采用其增量原则。SQLite Journal 继续拥有会话和已提交修订，保留每个提交点的事务和旧修订的精确读取。使用现有 `revision.facts` 保存首个修订和首次终态的完整快照，其间提交写入有基础修订号的字段增量，长序列只保存从首个变化位置起的后缀。曾经保存的完整修订直接作为快照读取。恢复从最近快照按序应用增量，经原 `InteractionTrace` 校验后交付。`exclusive_session` 内以数据库选出的修订身份复用内存对象，提交成功后才更新已解码视图，退出锁作用域释放视图。模型请求、权限判断、工具派发前登记、补充指令的事务和撤回边界沿用现行契约。[DeepSeek 增量消息视图](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/core/session/src/index.ts#L1079) · [DeepSeek 持久化](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/session/session-persistence-jsonl/src/storage.ts#L278) · [ADR 0054](../../adr/0054-session-run-step-journal.md)

仅缓存读取仍会写入所有旧工具状态。仅压缩全文仍会重复构造、编码和解码全文。改为异步事件写入会改变工具派发与已提交执行事实的顺序，超出本次范围。字段增量和读取缓存都放在原 SQLite 适配器，其余消费者继续读取完整的 `InteractionTrace`。删除热路径上的全文重读和重复写入，新增修订编解码与锁内缓存。

实现前固定为真实 Netflix Task 3 第 1、31、32 轮的全部已提交修订。以同一现行工作树中的全文存储版本为基线，在临时 SQLite 中经正式 Journal `put`、`get`、分支读取重放。对照每个修订的完整事实、原承接消息、终态和冻结前驱。检查轮内从新实例恢复、存量全文库继续追加、重复提交、过时后继写入拒绝和失败事务后的读取。既定判据为后两轮合计修订正文至少减少一半，三轮相同操作的回放耗时下降，结束相同，恢复与可见性断言全部通过。回放只证明存储机制，不计整题耗时与评分变化。发现语义或恢复差异即撤回候选。[固定运行](../../../.tmp/netflix-task3-20261122/personal/report.json)

回放已通过。三轮共 379 个修订，读回事实、会话消息、冻结前驱和终态一致。第 31、32 轮的修订正文合计由 318.73 MiB 降至 20.61 MiB，减少 93.53%。三轮 Journal 热路径计时合计由 265.95 秒降至 36.44 秒。基线计时期间与一次诊断回放短时重叠，耗时是本机单次观察。另以 DynaRev 的 54 个真实修订核对补充指令去重和事务内消费。没有重跑整题。[对照报告](../../../.tmp/netflix-journal-20261123/comparison.json) · [Netflix 回放入口](../../../.tmp/netflix-journal-20261123/replay.py) · [DynaRev 回放入口](../../../.tmp/netflix-journal-20261123/replay_steering.py)

### 拆分 Conversation Journal 的职责

**问题与实施范围。** 拆分前，同一个 Journal 既提交轮次修订，又推导任务资源的可见范围，还实现 Bash 和检索实验的执行记录接口。复跑 Big Data Derby 时，同一脚本重新加载生成了新引用，文件视图替换了旧引用，下一条 Bash 随后被持久工作区拒绝。现行脚本引用复用已处理该缺陷。本次拆分解决资源投影、执行协议及模型调用落在会话存储上的职责耦合。四项职责已迁移；检索实验的原始检查点仍待回放。 [轮次提交](../../../src/personal_agent/application/conversation/journal.py) · [实际装配](../../../src/personal_agent/orchestration/runtime.py#L354) · [原始第 7 轮](../../../.tmp/longds-sandbox-retry-20261128/t22/personal-volume/personal/turn-07.trace.json) · [脚本引用决定](../../adr/0058-skill-script-resources.md#同任务重读复用脚本引用)

| 需求 | 触发与预期结果 |
| --- | --- |
| J-1 轮次事实提交 | Web、CLI、飞书续聊和恢复通过原主体、Session、Turn 与修订读写。冻结前驱、提交冲突、补充指令与终答竞争采用原有事务语义。 |
| J-2 当前任务资源投影 | 读取文件、加载技能以及准备或接纳 Bash 调用时，从同一修订及其冻结前驱推导可读资源。相同脚本、作用域及内容得到相同可用引用。任务切换、真实资源撤回和过时修订仍按原规则处理。 |
| J-3 工具准入与执行记录 | `write_artifact`、`retrieval_experiment` 和 `bash` 继续在派发前提交已接纳记录。Bash 在准入时冻结工作区清单，有核验回执时比对回执绑定。实验在准入时绑定参数，沿用当前轮资源视图校验，在原 Command 边界冻结实际输入。普通 MCP 写入在派发前继续登记 `MCPWriteDispatch`，恢复时将缺少原结果的已登记写入标为未知。只读调用继续直接执行。 |
| J-4 模型调用记录 | 每个逻辑调用在首次派发前登记 `invocation_id` 和请求原件。技术重试沿用原 Step，物理发送继续应用已有预算检查。已有完整响应时，恢复用原调用身份校验并消费原件，同一 `attempt_id` 只累计一次用量。 |

#### 架构分析与采用决定

DeepSeek Harness 的 `dsh-session` 拥有带顺序的会话事件，JSONL Provider 负责字节持久化。Agent Loop 产生模型和工具事件，领域组件定义各自的只读投影，`session-checkpoint-policy` 在模型或顶层工具派发前确保记录落盘。Agent Loop 的冷恢复会闭合中断轮次。本工程采用事实存储、投影规则和执行检查点分离的做法。J-1、J-3、J-4 需要承接原 Turn、精确前驱、原模型响应和冻结命令，所以继续使用现有 SQLite 修订以及已验证的同轮恢复契约。 [Harness 会话](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/docs/subsystems/session.zh.md) · [领域投影](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/docs/subsystems/session-projection.zh.md) · [执行检查点](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/session/session-checkpoint-policy/src/index.ts#L52-L82) · [冷恢复](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/core/agent-loop/src/index.ts#L793-L815)

Harness 的 LongDS 启动器在容器启动前固定每题文件和技能目录。本工程的正式入口支持按轮提交附件和按任务加载技能，因此 J-2 从已提交事实计算当前输入集合，继续由 Bash 后端挂载这批文件。[Harness 评测挂载](../../../evals/longDS/run_longds_harness.py#L69) · [本工程的输入物化](../../../src/personal_agent/infra/bash_execution/inputs.py)

按文件移动现有方法可以缩短单文件，但 Bash 和检索实验仍会接收同一个宽 Journal。全量迁到 Harness 式事件存储需要转换存量修订及恢复契约，现有证据只要求收窄组件职责。候选采用显式调用的应用组件，共用唯一修订提交路径。新增成本是少量构造与传参，取回的边界是存储适配器无需了解资源选择、Bash 执行协议或模型尝试的处理规则。投影即时计算，沿用 SQLite 的锁内解码复用。

#### 组件与契约

| 组件与落点 | 职责、输入与消费者 |
| --- | --- |
| **Conversation Journal**，现有 `journal.py` 和 `SqliteInteractionJournal` | 持有 Session、Turn、修订提交及前驱读取。提供 `get`、按指定 Turn 修订读取冻结前驱、按会话读取已提交轮次，以及以 `ExecutionScope` 绑定的 `update`。继续负责身份、修订冲突、提交顺序及补充队列的原子消费。SQLite 适配器拥有事务和编解码。业务组件提交 typed 事实，Goal、Plan、执行回执与原件的业务所有者沿各自入口写入。 |
| **任务历史与资源投影**，扩展 `analysis_tasks.py`，新增 `resource_projection.py` | 现有任务历史模块从 `InteractionTrace` 与冻结前驱选择本任务适用的轮次。资源投影根据这份轮次集合与当前修订，生成 `ResourceRef`、`BashWorkspaceFile` 和已加载脚本引用。Conversation 的读搜、技能加载、Bash 预审及准入使用同一套规则。Artifact 服务校验并保存字节，Bash 后端执行实际挂载。 |
| **工具准入与执行记录**，新增 `tool_admission.py` 与 `execution_records.py` | `ConversationToolAdmission` 接受当前 `ExecutionScope`、已验证的工具参数与适用的 Goal、Plan 和核验引用，在原 `update` 回调读取最新修订，冻结并提交 `AcceptedToolRequest`。`execution_records.py` 分别提供 `BashJournalPort` 与 `ExperimentJournalPort` 的实现，用原动作和请求摘要读写 Command、执行事实和 Receipt。MCP 写入登记由 Conversation 的 MCP 派发链调用其专用写入口。用量和执行额度推导迁入现有 `ConversationBudget`，按同一分析许可读取会话内已提交的消耗及未决预占。 |
| **模型调用记录**，新增 `model_invocations.py` | `ConversationModelInvocations` 把请求与响应绑定到当前 Step，登记解码与用量，并恢复未消费响应。文件适配器沿用现有路径，Journal 提交 typed 引用。主模型入口和原轮恢复消费同一个组件，模型 Port 负责实际发送和传输重试。 |

会话 Journal 提交轮次修订，资源投影从当前修订与冻结前驱中选择可见输入。Bash 和检索实验各自通过执行记录端口保存命令与回执。模型调用记录负责请求及响应原件。计划审阅与进度由各自的写入口处理。[会话事件事务](../completed/session-append.md) · [计划审阅和清单](../completed/plan-mode-and-todo.md)

```mermaid
flowchart LR
    A[Conversation 入口] --> M[模型调用记录]
    A --> P[任务历史与资源投影]
    A --> T[工具准入]
    T --> P
    T --> J[Conversation Journal]
    M --> J
    M --> F[按轮次与调用保存的模型原件]
    P --> J
    B[Bash 与实验用例] --> R[各自的执行记录接口]
    R --> J
    J --> S[SQLite 轮次修订]
```

以关闭 Goal 和 Verifier 的 t22 第 7 轮为例，技能加载先解析当前可见技能，资源投影从冻结任务前驱读取已授权脚本，Artifact 服务校验后复用原引用。下一条 Bash 的准入冻结同一投影得到的清单。启用且触发 Bash 预审的用例也消费该投影，准入在原修订提交内核对实际输入与预审绑定。提交后 Bash 读取冻结清单并继续原工作区校验。真实撤回一个附件时，工作区复用检查仍拒绝。重启后读取已绑定 Command，恢复沿其原清单核对执行事实。

#### 实施顺序与验收

第一阶段的 `read_frozen_history(trace)` 由现有 Journal 提供，正式 SQLite 按指定修订读取当前轮与冻结前驱。`analysis_tasks.py` 提供任务筛选和观察恢复，`resource_projection.py` 提供资源列表及脚本投影。Conversation 与历史压缩直接调用各自的组件。接纳事务仍由 Journal 提交，同一资源投影在 `update` 的最新修订上执行。

J-3 和 J-4 已确认实施。先封存迁移前源码。`tool_admission.py` 接管准入与动作绑定，`execution_records.py` 实现两个工具记录 Port。共享额度继续从既有事实推导。模型调用组件通过独立原件接口读写现有目录，所有引用及用量仍经原 `update` 提交。Goal 和动作不可变校验由各自规则实现，SQLite 的每次提交仍统一调用。按同一冻结样本对照迁移结果，再删除旧方法与装配。

1. **J-1 和 J-2。** 暴露等价的冻结前驱读取入口，迁移任务历史和资源投影的全部消费者，再删除 Journal 中被替换的投影方法。使用 Big Data Derby t22 第 7 轮和已封存的四个技能重载样本回放，核对有序路径、资源引用、准入清单、原工作区继续及附件撤回拒绝。启用预审时，仍由同一投影生成输入并按已有绑定比对。Netflix Task 3 的 11 月 22 日归档使用已退役的 Docker Bash 字段，两版均拒绝读入。冻结历史和失败事务改用同题 11 月 28 日的 t02 第 1、31、32 轮。DynaRev 归档的两处轮次身份字段名在回放时按现行名称读取，保留原值。 [技能回放](../../../.tmp/longds-skill-reload-20261129/target/report.json) · [旧轮内修订证据](#轮内增量修订)
2. **J-3。** 先抽出准入与预算规则，再沿正式装配替换 Bash、实验及 MCP 的执行记录写入口。基线可从组合根复核，Bash 与实验各有一处 `journal=conversation_journal`。验收要求两处直连归零，两个既有 Port 仍有实际消费者。使用 LongDS 已接纳的 Bash 命令和 Agent Durability Lab 的 `ambiguous-effect` 回放，比较原命令身份、重复接纳、绑定变更拒绝、未决额度和重复派发。检索实验保持原命令、事实及回执契约，对照迁移前后的规则与装配。原先选定的 DeepSeek E1 revision 75 恢复回放仍需检查点和原件，以核对冻结位置、结果和额度。 [Bash 记录 Port](../../../src/personal_agent/application/bash_execution/ports.py#L66) · [实验记录 Port](../../../src/personal_agent/application/retrieval_experiment/ports.py#L69) · [实验恢复记录](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/verify_results/research-experiment.md#本轮真实提交后的限定恢复回放) · [MCP 恢复回放](../../problems/Agent-Durability-Lab/ambiguous-effect.md#修复复验)
3. **J-4。** 迁移模型登记、响应记账及恢复消费者，再删除 Journal 的模型调用专用入口。固定 t22 第 7 轮首个 Step 的 SQLite 修订及配套原件。修订 2 已提交请求，`0.json` 响应原件尚未进入轮次记录。修订 3 已登记响应，修订 7 已标记消费。在独立副本重开修订 2，核对原响应恢复、原 Step 和调用身份、用量只记一次及零新增模型发送。再次重开修订 3 与 7 检查重复处理及已消费行为，保留原请求及工具 Schema 的对照。 [t22 原始轮次](../../../.tmp/longds-sandbox-retry-20261128/t22/personal-volume/personal/turn-07.trace.json) · [原件恢复契约](../../adr/0045-native-intent-loop-and-recorded-model-output.md#决定与责任)

第一阶段迁移了全部生产消费者，Journal 删除 9 个投影方法并减少 103 行。迁移前后的三组回放报告完全一致。5 份 LongDS 资源轨迹保持输入路径、引用顺序、工作区续用及附件撤回拒绝。t22 第 7 轮实际重放准入提交，9 项输入和请求摘要与原记录一致，重复接纳保持同一修订。Netflix 当前格式的 3 个轮次通过冻结历史、过时提交拒绝、失败事务和新实例重开检查。DynaRev 的 54 个修订保持补充指令的去重、消费及终态。另用 1 份启用 Goal 和核验的技能归档核对预审绑定，两版投影均得到原回执绑定的 2 项有序资源引用。这组材料覆盖预审输入投影，预审模型全链和完整任务成绩由各自正式运行验证。回放期间模型调用数为 0。 [对照汇总](../../../.tmp/conversation-journal-projections-20261129/comparison.json) · [现行会话架构](../../architecture/core-architecture-current-state.md#32-会话运行与主决策的现状)

第二阶段删除 Journal 的工具及模型调用专用方法，两个执行用例对完整 Journal 的直接注入从 2 处减为 0，`journal.py` 从 1,138 行缩至 204 行。迁移前后 8 个离线检查点结果一致。Big Data Derby 保持 9 项 Bash 准入输入、拒绝同一动作改绑、保留命令与回执并结清预留，Artifact 二次登记返回原结果。MCP 的旧格式与已登记检查点均阻止重复派发。模型恢复从修订 2 补记原响应，重复恢复修订 3 与 7 保持原记录和用量。离线回放新增模型请求为 0。 [对照汇总](../../../.tmp/conversation-journal-records-20261129/comparison.json)

检索实验的五段记录规则在去除接线差异后结构一致，正式装配已使用原有专用 Port。工作区和挂载工作树缺少 E1 revision 75 的原始检查点，保留该项真实阶段回放。后续回放若发现执行行为、权限或恢复差异，按实际影响撤回对应切片并重新分类。 [变更证据](../../devSpec/change-evidence.md#12-按实际影响选择证据)
