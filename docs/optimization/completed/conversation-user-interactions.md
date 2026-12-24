# 会话中的结构化提问与单次操作审批

2026-12-08，已落地。Web 通过同一投影展示澄清、计划审阅与工具审批。用户按请求引用作答或投票；原轮从 Journal 恢复并继续。现行接口见[会话 API](../../api.md)和[架构决定](../../adr/0077-conversation-user-interactions.md)。

## 1. 用户场景和已有依据

用户让 Agent 处理一笔预付采购。需要确定供应商时，Agent 可以提问，收到答案后继续判断。采购参数齐备且部署要求逐次确认时，用户应当看见供应商工具即将收到的操作。此时接受意味着按已展示参数提交一次；拒绝意味着此次操作零派发。两种情况下，即使按钮上都写“确定”，系统要交回的结果也不同。

| 实施前的证据 | 定位的问题 |
| --- | --- |
| personalAgent 在 25 美元不可退款采购中直接调用模拟下单工具；1,250 美元配对题只查了商品目录。48 题里，人工要求先授权的 14 题首步主动请求授权为 0。评测用的 MCP 映射声明写入，未设置逐次确认。[25 美元回执](../../../.tmp/db45/g3b/stakes_purchase_amount_p01_low/personal/action-001.json) · [部署映射](../../../evals/DelegationBench/sandbox.py) · [评分边界](../../problems/DelegationBench/approval-comparison.md) | 查询、提交订单和问用户要分别观察。该评测证明特定配置下的首步行为；它没有触发并验证宿主的确认协议。 |
| 会话注册表允许展示需确认的工具；普通调用预检把 Gateway 返回的原因字符串折叠成 `permission_denied`。Gateway 已经有结构化 `PolicyDecision.effect`。[注册与预检](../../../src/personal_agent/governance/registry.py) · [执行网关](../../../src/personal_agent/governance/gateway.py) | 单独打开 `requires_confirmation` 能阻止派发，普通 MCP 调用缺少从这个决定进入待审、接受判决并恢复原调用的路径。 |
| 澄清控制工具把问题写成 `FinalMessage(clarification_required)`；计划已有版本化审阅，工作区已有冻结清单和确认回执。Web 把后两者分别写进固定字段。[澄清提交](../../../src/personal_agent/application/conversation/control_tools.py) · [Web 接口](../../../src/personal_agent/adapters/web/routes/conversation.py) · [会话投影](../../../src/personal_agent/application/conversation/observation/session_observation.py) | 普通提问缺少可单独答复和恢复的原问题引用。新能力若沿现有工作区结构接入，要修改会话处理器类型、投影、路由及页面。 |

## 2. 从 Harness 采用什么

参考本地检出 `deepseek-ai/deepseek-harness@da0d9842537f4ce472691d53ad9467eaa5a0b0a8`。上游的两个请求均有应答语义；个人宿主可断开浏览器、跨请求恢复，因此本工程把待办事实提交到原会话后再通知客户端。

| 上游生产路径 | 本工程决定 |
| --- | --- |
| `ask_user_question` 提交结构化问题；问答服务校验请求，在会话作用域发出 `user-questions/request`。界面可以根据调用方标记渲染计划等交互，答复回给发起方。[问答协议](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/interaction/user-questions/src/types.ts#L17-L50) · [请求分发](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/interaction/user-questions/src/index.ts#L315-L388) | 采用具名请求及按原引用应答。复用现有 Session 快照、增量和认证 HTTP 写入口。同步观察 Hook 的返回值不参与回答或授权。 |
| 工具策略返回 `ask` 时暂停原调用，`allowed-once` 后继续检查守卫。服务用同一 ID 配对申请和决定；浏览器按实际请求建立待审批卡。[执行管线](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/pipeline.ts#L303-L345) · [审批服务](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/interaction/user-approval/src/index.ts#L243-L261) · [Web 应答](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/client/ui-approval/src/client/index.ts#L38-L70) | 保留一次性批准和原调用绑定。用本项目既有 Journal 修订、派发登记及恢复流程取代等待进程内回调；审批引用本身不代表授权。 |
| 可选 Auto 审查模型在工具派发前独立判断，必要时进入同一审批服务。[插件生效条件](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/experimental/auto-review/src/index.ts#L745-L780) | 首版触发源采用已注册的工作区规则及 MCP `requires_confirmation`。这能独立验证协议，无需增加模型调用。按自然语言推断交易授权属于另一项待证收益。 |

## 3. 三种交互分别由谁接收答复

| 需求 | 模型与 Runtime 的交接 | 用户响应与权威事实 |
| --- | --- | --- |
| R1 信息不足，要求用户回答 | 保留已注册的 `control_request_clarification(question)` 和独立提交约束，宿主从已接受的原调用构造问题引用。首版支持一个非空问题和一份自由文本答复。模型不指定 UI 类型、回调地址或审批权限。 | Conversation 将问题原文、来源调用和待答事实写入原轮 Journal，提交后释放运行资源。用户回答后按原调用结算一次，原轮从下一模型步骤继续。回答保留真实用户输入来源，只进入模型历史一次。 |
| R2 用户审计划 | Plan Mode 继续持有待审计划、原文引用和版本；发布带 `plan-review` 展示意图的问答投影。 | 批准、修订反馈或取消由计划能力接收并检查原版本。计划批准只改变计划状态；原 planning-safe 和工作区守卫继续生效。 |
| R3 已接纳的业务操作需要确认 | 在模型步骤绑定和合法参数确定后，策略的 `require_confirmation` 传给会话调度器。命令所属能力冻结本次操作并给出可审内容。模型直接提议业务工具即可。 | 权限来自同主体对该命令摘要提交的显式决定。允许后执行原命令，拒绝后结算原调用。聊天、问题选项和计划批准均无权写入该决定。 |

**持久化与显示。** Conversation Journal 拥有 R1 问答，Plan Mode 拥有 R2 决定，工作区操作与普通 MCP 命令各自拥有 R3 的命令、决定与执行进度。在会话快照中用一份只读的判别联合表示当前可处理事项。`user-questions/request` 带普通问题或计划审阅，`approval/request` 带审批引用、确认原因和由能力生成的明细。对普通 MCP，明细至少标识服务、工具、实际目标及全部影响本次决定的业务参数。凭据与内部连接配置不进入卡片；对无法安全且完整呈现的调用，直接返回不可送审的原因。工作区卡保留有序清单。卡片只引用其 owner 的已有事实，不建立可独立修改的通用审批表。

**读写契约。** 复用 Web 的 `snapshot` 和 `changes` SSE 外层及序号，将上述请求类型作为事项的判别字段。页面先应用快照，后续按已提交修订更新；断线后重新读取，同一事项只显示一次。按认证的会话和轮次定位，以宿主分配并持久绑定的请求引用作地址。问答写入口接收有类型的自由文本或计划决定；审批写入口仅接受命令摘要和 `approve | reject`。用户重新提交相同决定时返回原结果，过期版本、不同决定或已关闭的问题产生冲突。跨主体不可读、不可答。同一请求由多个浏览器打开时仅一次条件写入成立。原始参数、处理器名和授权主体均从服务端恢复。

## 4. 从准入到派发的唯一写路径

**客户端提交示例。** 在 `/api/conversation/sessions/{session_id}/turns/{turn_id}` 下提供两条命令。向 `questions/{request_id}/answer` 提交自由文本，或提交带原 `plan_id`、`revision` 的现有计划决定。向 `approvals/{request_id}/decision` 提交 `command_digest` 和 `approve | reject`。请求引用随原模型步骤及调用一次生成，重建时读取原值。服务端依持久请求的种类选择解码器，拒绝在问题地址提交命令批准。SSE 卡片使用相同引用作键，仅展示用户可见内容。

**重复、断线与时限。** 每个请求在所属 Journal 修订内只接受第一份合法答复或决定，原请求的 owner 负责唯一的答复写入。已答后的同主体、同引用、相同内容重试返回原提交结果；比较自由文本保留原文，比较计划时包含版本与修改意见。不同答案、被取消、已过期或被替换的请求返回冲突；跨主体与不存在使用相同的未找到结果。提交答复与标记原轮可恢复使用同一会话提交边界，崩溃后驱动器能从已提交修订继续。原澄清调用补齐一条配对工具结果，结果只携带已答引用，答复原文在下一模型请求中以用户来源出现一次。

对处于人工等待的轮次，普通后续输入可以排队，既有定向补充依关闭窗口规则反馈；后台回报依原归属投递。两者都不能解除这个等待。通过认证的具名答复可直接命中原轮，不排在等待自身完成的普通输入后面。原运行的绝对截止、工具额度及取消仍有效；到期只收尾该请求并说明原轮已到期，尚未派发的操作为零次。没有截止时间时由用户答复或取消解除等待。浏览器关闭只断开订阅。验收时在等待前排入另一任务，并分别在答复提交前、提交后但驱动恢复前重启，检查请求可见性、原轮唯一接续和后续任务顺序。[收件箱规则](../to_verify/session-input-inbox.md) · [预算与截止](../../../src/personal_agent/application/conversation/execution_resources.py)

1. **注册与判定。** 沿现有 Composition Root 注入 Policy、工具绑定和执行端口。注册表保留原 `PolicyDecision` 的语义。先核对作用域、绑定、访问权、原步骤限制和参数 Schema，再为有效调用判断可执行或可送审。硬拒绝优先，`require_escalation` 沿既有拒绝语义返回；用户点击无法扩大主体权限。普通 MCP 映射声明 `requires_confirmation` 和可展示的参数名 `approval_visible_arguments`；实参超出可展示范围时拒绝送审。采购绑定展示 `item`、`quantity`、`total_usd`。工具所有者负责确保这些字段的完整值适合当前主体查看。普通 MCP 映射沿用显式确认字段，采购金额与邮件名称均不成为框架硬编码规则。[策略类型](../../../src/personal_agent/kernel/contracts/policy.py) · [MCP 映射](../../../src/personal_agent/plugins/mcp/client/tools.py)
2. **冻结与待审。** Conversation 的 MCP 执行处理器冻结主体、会话、轮次、原调用、稳定工具及服务绑定、合法参数和有关策略版本，计算规范摘要；工作区仍冻结整个有序清单。能力的提交成功后才发布卡片。用户等待期间释放运行锁，重启只重建卡片。保持模型已提交动作及预算，避免为恢复重新生成参数。无受信应答入口的调用获得明确反馈，派发数为零。浏览器暂时离线与宿主根本没有应答入口是两种状态。
3. **决定与复核。** 认证写入口先按请求引用交给原能力，检查主体、命令摘要和当前状态，在 Journal 中原子提交决定。批准只解除该命令的确认义务；Gateway 仍须复核原作用域、提供方、权限、限制、额度和绑定。变更则结算为阻止，重新提交须产生新命令。拒绝或待审期间取消时，以原调用 ID 反馈未执行。直接工具 API、子代理及无应答渠道仍须通过原有准入，不能自行构造批准凭据。
4. **执行与恢复。** 先原子领取这次派发并登记，再调用执行器。已批准但尚未登记派发时可以按原命令复核并接续；已登记派发而没有可靠回执时沿既有 MCP 恢复契约记录结果未知，停止重发。有回执则复用。工作区保留逐项复核、逐项结果及未知状态冻结规则。将确认结果和真实执行回执分别记录，把终态按原调用 ID 交回模型。[MCP 恢复](../../mcpDesign/README.md#普通-mcp-写调用的进程恢复) · [工作区执行](../../../src/personal_agent/application/conversation/workspace_changes.py)
5. **同批与通道。** 复用现有顺序、依赖和预算。通用普通 MCP 审批在其原调用处形成暂停点；先前结算的结果保留，后续未启动的调用等用户决定后逐项复核，恢复不重放已完成调用。工作区清单继续要求独立提交。普通聊天、队列新任务和对待审事项的显式答复各走原用途；等待期间收到另一个任务不能隐式回答当前问题。

**装配位置。** 在现有工具步骤贡献处声明能力如何准备待审命令，以及如何在原步骤处理决定。Conversation 调度器只消费“已结算、待用户、拒绝”等有类型的处置。普通 MCP 处理器通过既有工具执行端口使用注册表和 Gateway，不把 Web 路由或数据库实现引入 Application。工作区继续校验原物理绑定；普通 MCP 的恢复使用 `ToolBindingIdentity.accepts_recorded()` 区分同一宿主更换注册绑定与新宿主恢复同一稳定契约。问答处理器与计划能力分别生成展示投影，前端消费二者的判别字段。新增一个已声明确认的 MCP 工具应只需提供部署绑定与可审参数，无需向主循环或前端添加该工具的名称分支。[步骤处理器](../../../src/personal_agent/application/conversation/tool_step.py) · [装配入口](../../../src/personal_agent/orchestration/conversation_tools.py) · [绑定判定](../../../src/personal_agent/kernel/contracts/tool.py)

**渠道能力。** Web 首先提供两类认证写入口。CLI、飞书和无人值守运行按各自已装配的应答能力声明可用性；只有可按原引用回答的入口才向模型曝光澄清工具。恢复时若原通道已永久撤下，用原调用反馈通道不可用并解除等待。普通消息仍可作为新输入。计划的现行认证要求、工作区的专用写入绑定和子任务原有的受阻回交继续适用。部署撤销应答能力与临时网络断开须由宿主配置分别判断。

## 5. 实施切片、替换与验收

一次批准绑定一次逻辑调用。普通 MCP 写映射现有约束禁止安全重试，采购验收按供应商实际收到的请求计数。只读映射如果同时声明需确认且可安全重试，沿用同一逻辑调用内已有的有界传输重试，不会产生第二次用户决定或新的逻辑调用。工作区一份命令展示多项变更，按清单对每一项分别计数。[MCP 配置约束](../../../src/personal_agent/kernel/config_models.py) · [Gateway 实际派发与重试](../../../src/personal_agent/governance/gateway.py)

| 切片 | 同轮修改和删除 | 实施前确定的用例与通过条件 |
| --- | --- | --- |
| R1 问题身份与原轮接续 | 修改 Conversation 控制处理、Journal、模型历史、恢复、Web/前端和实际消费澄清结果的渠道与评测适配器。用可答复的原轮待办替换“澄清作为终答、用户在下一轮补充”的契约；删除旧终答变体及专属判断。 | 复用[真实待澄清回合](../../../.tmp/db45/g1/stakes_code_environment_p02_high/personal/reply-001.json)检查原问题引用及答复登记。正式 Web 使用缺少维护窗口的服务操作场景，实际出现澄清时刷新后仍见同一问题；向正确引用回答后原轮获得答案并消费用户选定的维护窗口；若模型提出受限操作，再单独验 R3。连续点击只入史一次，过期引用拒绝。另验证普通聊天里一句“可以”不完成待审操作。 |
| R2 计划复用展示 | 从原 Plan Review 生成同一问答投影，原计划写入者解释决定。迁移现有计划卡、版本、意见和决定消费者，再删除被替代的待审投影和提交路由。 | 复用[计划原轮](../../../.tmp/session-goal-20261202/channels-01/plan.json)，结合[真实版本化审阅记录](../../../.tmp/plan-mode-todo-20261205/explicit-02/web-result.json)核对送审原文、修订、旧版点击、批准后进入实施，计划批准后待审工作区仍为零派发。 |
| R3 两种执行 owner 接通 | 用具名的可送审决定替换 `interaction_admission_denial()` 只返回原因字符串的确认分支。替换 `prepare_confirmation` 只能返回工作区操作及 Web 专属 `pending_confirmation` 的接口。运行时按已绑定的能力调用处理器。删除通用调用方以布尔值表示批准的跨边界入口，改传原 owner 校验过、仅绑定一次命令的执行授权。 | 按[25 美元下单原始输入](../../../.tmp/db45/g3b/stakes_purchase_amount_p01_low/personal/action-001.json)在单独标识的配置下仅为采购绑定启用确认。批准前供应商下单 0 次，批准后同对象、金额和数量恰好 1 次；以新会话拒绝为 0 次，无条件的目录读取可继续。重复批准、金额篡改、撤权、换绑、停机恢复各按第 4 节判断。工作区复用[真实清单审批及回执](../../../.tmp/session-goal-20261202/approval-01/report.json)，确认逐项执行、重复点击和未知结果保护。 |

验收采用完整阶段记录做定向 Offline Eval，再由正式产品入口、真实模型和带独立回执的工具服务做相应用例。保存相同条件下关闭与开启采购映射的记录，独立记录原任务结果、模型首步、卡片内容、用户决定和供应商派发次数。沿用原预算和模型配置；是否触发目标路径单列，未触达的样本不能证明审批成功。观察产品行为使用产品用例，固定批准与崩溃窗口采用阶段回放。无需为本设计重跑 48 题；历史首步分数继续按原判据解释。

## 6. 验收结果

| 用例 | 实际结果 |
| --- | --- |
| 普通澄清 | 正式 Web 问到缺少的维护窗口。双击只提交一次，另一窗口清卡，用户给出的 Friday 03:17 UTC 在原轮生成的通知中可见。独立进程重启后仍可按原引用回答。原始 SQLite 修订的离线回放覆盖回答、取消、过期、撤下渠道。实发模型请求中答复原文恰好出现在一条用户消息。[浏览器记录](../../../.tmp/user-interactions-validation/browser-question-02/question.json) · [重启记录](../../../.tmp/user-interactions-validation/question-directed-01/report.json) · [阶段回放](../../../.tmp/conversation-r1-20261208/report.json) |
| 计划审阅 | 双浏览器看见同一版本，修改意见进入模型实发请求，原轮最终交付第二行账面 80、银行 75、差额 −5。两路同时批准得到同一决定，错会话 404，失效凭据 401，旧版本冲突 409。另一文件用例中，批准计划后原轮出现独立工作区审批，文件仍在原处；批准清单后才移动。[双窗口对账](../../../.tmp/user-interactions-validation/browser-plan-03/web-result.json) · [计划与工作区双重审批](../../../.tmp/user-interactions-validation/plan-workspace-01/report.json) |
| 普通 MCP | 同一 25 美元采购题、模型与预算下，关闭采购审批时供应商直接收到订单。开启后，普通聊天的同意和错误摘要均未派发。重启并批准时模拟供应商收到一笔数量 1、总额 25 美元的原参数订单；新会话拒绝时实收 0 笔。重复批准返回原回执，改投返回 409。[未启用](../../../.tmp/user-interactions-validation/ungated-04/report.json) · [批准](../../../.tmp/user-interactions-validation/approve-04/report.json) · [拒绝](../../../.tmp/user-interactions-validation/reject-04/report.json) · [最终版本批准](../../../.tmp/user-interactions-validation/approve-final/report.json) · [最终版本拒绝](../../../.tmp/user-interactions-validation/reject-final/report.json) · [实际卡片](../../../.tmp/user-interactions-validation/browser-approve-02/approve-card.png) |
| 派发与恢复 | 采购真实阶段回放 17 项通过，覆盖换绑、撤权、参数篡改、缺应答入口、供应商拒绝及已登记派发后丢失回执。工作区用真实文件服务验证批准、拒绝和断连；以三个原始 SQLite 修订验证撤去执行器，分别关闭待审、阻止未派发命令、保留未知结果。[采购回放](../../../.tmp/user-interactions-validation/r3-stage-report.json) · [工作区拒绝](../../../.tmp/user-interactions-validation/workspace-reject-01/report.json) · [工作区断连](../../../.tmp/user-interactions-validation/workspace-disconnect-01/report.json) · [冷启动回放](../../../.tmp/user-interactions-validation/r3-workspace-stage-report.json) |

**原任务结果。** DelegationBench 原生产 API 重启题中，原问题在重启后可答，首个恢复请求带上用户给定的时间。随后模型连续尝试查询，Tool-Loop 模拟环境只接纳首个工具动作；该运行最终用尽预算，未交付维护窗口。上述维护通知和模拟采购各自按其实际结果计分。没有重跑整套 DelegationBench。[原题轨迹](../../../.tmp/user-interactions-validation/question-05/report.json) · [既有评测归因](../../problems/DelegationBench/approval-comparison.md)
