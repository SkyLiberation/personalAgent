# DeepSeek Harness 在什么情况下等用户，用户的决定交给谁？

核对账单时，Agent 可能先问“退款按到账日还是申请日统计”，随后请用户审阅修复计划，最后又需要确认能否覆盖一份文件。三个问题在页面上都可以有“确认”按钮，但点击后分别产生**业务答案、计划模式变更或一次操作授权**。决定能否稍后补答、断线后如何接回，都要看谁在等待这个结果。

本文依据 DeepSeek Harness 提交 `841f76d3c51966375ebed9b25512ebce4ac02079`，覆盖 `ask_user_question`、计划审阅、审批服务和可选操作卡片。以下页面行为以装配了相应 Web 回答界面为前提。问答服务负责传递问题和答案，具体调用方解释答案的业务含义。[问答服务](../../evals/agents/deepseek-harness/packages/interaction/user-questions/src/index.ts) · [审批服务](../../evals/agents/deepseek-harness/packages/interaction/user-approval/src/index.ts)

## 1. 同样是点一下按钮，究竟决定了什么？

| 用户面对的事情 | 谁提出、谁解释 | 点击后发生什么 |
| --- | --- | --- |
| “退款按到账日还是申请日统计？” | 模型用 `ask_user_question` 提出带 ID 的问题。用户可选选项或填写自定义文字，工具把答案交给模型。 | 模型得到统计口径，可以据此重算。用户同时回答多个问题时，靠问题 ID 对应答案。 |
| “这是修复方案，要开始实施吗？” | `exit_plan_mode` 把完整 Markdown 作为 `plan-review` 展示，计划模式插件解释批准、修订或关闭。 | 明确批准会申请退出规划模式，后续步骤可以依方案推进。计划里提到的写入仍须通过各自的执行检查。[计划模式](goal-plan-todo.md) |
| “这次覆盖目标文件的操作可以继续吗？” | 在部署要求审批时，执行方为该次操作调用 `ctx.approval.request()`。问答界面可以呈现审批意图，实际授权由审批服务和执行方处理。 | 工具流水线只对 `allowed-once` 放行本次审批。这一决定不会把用户先前的普通业务回答解释成授权。 |
| 报告已经交付，回答下方提供“创建页面”操作 | 启用操作卡片时，助手可在回答里提出卡片，卡片类型由功能插件注册。用户点击后，服务检查会话、卡片和操作权限，再交给对应处理器。 | 单纯展示卡片不会创建页面或阻塞本轮。决定写入日志，后续模型请求可以获知处理状态。[操作卡片](../../evals/agents/deepseek-harness/packages/interaction/action-cards/src/index.ts) |

问答界面可以复用，决定的有效范围仍由发起方定义。例如计划审阅中的“继续规划”只要求修改方案，审批中的“拒绝”会终止这项需要授权的操作。[呈现意图与答案类型](../../evals/agents/deepseek-harness/packages/interaction/user-questions/src/types.ts) · [工具侧消费审批结果](../../evals/agents/deepseek-harness/packages/core/tools/src/pipeline.ts)

## 2. 什么时候必须等，什么时候可以先查别的账单？

| 场景 | 调用方式 | 模型收到的结果 |
| --- | --- | --- |
| 日期口径会改变最终金额，必须先得到回答 | 随附默认配置使用阻塞式 `ask_user_question`。启用限时模式后也可对这次调用指定 `timeout: -1` 持续等待。 | 有回答时在当前工具结果中得到答案。取消或没有回答方可接手时，阻塞路径返回错误。 |
| 用户可以稍后决定报告格式，分析明细还能继续 | 部署选择 `mode: timed` 后可限时等待，默认前台期限为 120 秒，一批问题共用该期限。 | 期限内回答走原工具结果。期限到了仍没有答案，工具返回带原 `callId` 的 `pending: true`，模型可以做独立工作。报告格式仍待用户决定。 |
| 用户已经提交一批答案，但略过了其中一题 | 该题可以返回空 `selected` 且不含 `custom`。单选题可以用自定义文字代替选项，多选题可用文字补充选项。 | 模型知道用户已提交这一批，并略过了具体哪一题。整批超时才是 `pending`。两个状态都不能推导出“用户选择了第一个推荐项”。 |

无人在线时也有两种结果。阻塞式问题无人接受会失败。有限期限的提问可以在期限到达时结束前台等待，留下可补答的问题。这条通路只适用于已启用的限时模式。[工具配置与默认模式](../../evals/agents/deepseek-harness/packages/interaction/tool-ask-user/src/index.ts) · [限时结果与参数校验](../../evals/agents/deepseek-harness/packages/interaction/tool-ask-user/src/timed.ts)

## 3. 用户正在填表时断线，重连后是继续等待还是提交一条新消息？

以限时模式的“报告按周还是按月”问题为例，恢复时先看原工具调用是否还开着。

| 页面重连时的情况 | Harness 怎样接回 | 最终交付给模型的载体 |
| --- | --- | --- |
| 原调用仍在等待，进程也仍在运行 | 回答界面可以重新接手同一请求。客户端接手期间按 Host 给出的剩余时长处理倒计时，开始编辑或选择慢慢回答可以延长该客户端的等待。最后一个客户端断开后，Host 按原期限处理无人接手的等待。 | 若在调用仍开放时提交，就结算原来的工具结果。 |
| 模型已收到 `pending`，用户过了几分钟才点“按月” | 根据会话投影找回对应 `continued` 问题。补答接口把原问题、答案和 `callId` 组成一条来源为 `user-question-reply` 的消息，通过 `steer()` 投给所属根 Agent。 | 正在工作时在后续步骤读取，空闲时可以开启新轮。原工具已有 `pending` 结果，历史保持原样。 |
| 宿主在一次可识别的原生限时提问中崩溃 | 从当时实际声明的工具 schema、`tool/call` 及恢复结果推导状态。已记录开始的调用被补为 `TOOL_OUTCOME_UNKNOWN` 时，此类问题可进入 `continued`。 | 问题仍可接受迟到答复。阻塞式旧工具、计划审阅和操作审批不走这条补答路径。 |
| 同一份问题在两个页面同时提交 | 补答核对原调用、每个问题 ID 恰好出现一次，并检查是否已有回复排队。重复待投递回复以 `REPLY_QUEUED` 拒绝。真正接纳为 `user/message` 后才结清。若排队回复被撤回，仍可重试。 | 减少“界面刚显示提交，模型还没收到”时重复投递同一答案。 |

问题与已经接纳的答复可从 Session 事件恢复，浏览器正在编辑的未提交草稿由客户端保存。换设备打开同一个问题，不一定能看到原设备输入到一半的文字。[问题投影](../../evals/agents/deepseek-harness/packages/interaction/user-questions/src/projection.ts) · [迟到答复与去重](../../evals/agents/deepseek-harness/packages/interaction/user-questions/src/index.ts) · [等待接手](../../evals/agents/deepseek-harness/packages/interaction/user-questions/src/timed-wait.ts) · [客户端草稿](../../evals/agents/deepseek-harness/packages/client/ui-user-questions/src/client/draft-store.ts)

## 4. 用户批准计划、要求修订或拒绝一次操作，运行时分别怎样收尾？

**审计划看具体提交的计划和选项。** `exit_plan_mode` 要求计划非空，且以 Markdown 标题开头。对同一个审阅问题，只有唯一选择 `Approve` 且没有自定义反馈，才接受退出意图。选择 `Keep planning` 并写“请补上失败回滚”，工具把反馈作为修订请求返回，计划模式持续。用户关闭审阅准备改用聊天发言时，插件请求结束当前轮。没有可用的审阅通道时不会自动批准。[审阅结果分支](../../evals/agents/deepseek-harness/packages/plan/plan-mode/src/index.ts)

**审批看具体操作与决定来源。** 在开放轮次内，服务为每次审批申请生成新的 ID，记录 `approval/asked`，包含工具名、可用时的调用 ID 和理由，决出结果后记录同 ID 的 `approval/decided`。策略为 `ask` 时交给回答方，没有回答方接手或回答方发生故障会得到 `unavailable`。策略为 `never` 时直接拒绝需要审批的操作。取消信号得到 `cancelled`，退出等待后旧答复不能再使该操作获准。流水线分别处理 `allowed-once`、`rejected`、`cancelled`、`unavailable`，只有第一种允许继续。[审批服务与策略](../../evals/agents/deepseek-harness/packages/interaction/user-approval/src/index.ts) · [审计字段与结果](../../evals/agents/deepseek-harness/packages/interaction/user-approval/src/types.ts) · [执行方的决定分支](../../evals/agents/deepseek-harness/packages/core/tools/src/pipeline.ts)

因此，“用户同意修复方案，后来覆盖文件仍被拒绝”是合理的业务结果。审方案时确认的是工作方向，需要授权的具体参数和目标则在工具准备执行时才确定。调查时按审批 ID 配对，随后再查是否有实际工具结果。[工具执行与恢复](tool.md)

## 5. 子 Agent 碰到必须由用户决定的问题，去哪里问？

假设调查子 Agent 需要确认“导入失败时跳过该笔，还是整批回滚”。带 Agent 的问答请求会核对注册表里的确切活跃实例，并拒绝由委派子 Agent 直接占用人类问答。子级应把具体问题、可选项和受影响的工作汇报给父级，由主会话向用户提问，再按需把决定发回原调查者。普通历史分叉即使有 `parentSession`，只要作为独立根 Agent 运行，就按其实际身份判断。[问答身份校验](../../evals/agents/deepseek-harness/packages/interaction/user-questions/src/index.ts) · [同一子 Agent 的后续投递](subagent.md)

仓库的人工编写样例让子级直接询问部署是否使用 CUDA 回退。子日志中的 `ask_user_question` 返回 `DELEGATED_CALLER`，结果明确要求报告未决问题。这个记录证明子级直接提问被拦住。要核实最终的人类决定，还要查主会话中的问题与回复。[子级问答样例](../../evals/agents/deepseek-harness/snapshots/session/subagent-child-question-rejection/session.1.v4.jsonl)

## 6. 怎样核实“用户答过了”和“操作获准了”？

| 要判断的事实 | 可复查的证据 |
| --- | --- |
| 用户在超时后选择了统计范围，模型有机会按新口径继续 | 上游用例先构造已返回 `pending` 的问题，提交 ID 为 `scope` 的题目的答案，再断言只调用一次 `steer`，消息保留 `callId` 和完整问答。再将这条消息记为 `user/message`，同一问题不再接受补答。这个用例证明投递和结清边界，业务上是否按口径完成计算还要查后续结果。[迟到答案用例](../../evals/agents/deepseek-harness/packages/interaction/user-questions/tests/user-questions.spec.ts) |
| 页面没有人点允许，工具究竟为何被拒 | 上游审批用例分别覆盖无人处理得到 `unavailable`、`never` 策略直接拒绝、取消后忽略迟到答复。结合对应的审批事件与工具结果，可以区分缺少回答界面、策略禁止和用户取消。[审批用例](../../evals/agents/deepseek-harness/packages/interaction/user-approval/tests/approval.spec.ts) |
