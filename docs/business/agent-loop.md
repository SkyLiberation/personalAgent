# DeepSeek Harness 什么时候继续当前任务，什么时候另起一轮？

用户让 Agent 核对两个月的账单。读文件时，用户又发来一句“只看十一月”，或者“这份做完再核对十二月”。前一句应当改变接下来的分析，后一句应当等这次工作收尾。**在默认循环中，生效时机由发送入口和消息被领取的时刻决定。** 运行时不会阅读这两句话再猜测投递方式。

本文依据本仓库 `evals/agents/deepseek-harness` 的 `841f76d3c51966375ebed9b25512ebce4ac02079`，讨论默认 `ReactLoopAgent`。账单用于说明源码行为，第 6 节给出 Marathon 运行记录。后台作业和模型重试的场景分别以启用对应插件为前提。[发送入口](../../evals/agents/deepseek-harness/packages/api/session-controller/src/commands.ts) · [默认循环](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/agent.ts)

## 1. 用户在工作中途又发了一句话，哪一次模型调用能看到？

一场会话（Session）可以持续多轮。一次轮次（Turn）从驱动器开始处理一批输入，到本轮记下结束原因。每个步骤（Step）让模型基于当时的历史回答一次或提出工具调用，并结算这批工具。模型请求出错后重试，可以在同一步里产生多次请求尝试。

| 到达时发生了什么 | 谁怎样投递 | 用户可见的结果 |
| --- | --- | --- |
| Agent 正在读账单，用户想改范围 | Web 命令按请求的 `steer` 模式调用 `agent.steer()`，写入 `next-step` 队列。 | 已发出的请求使用原来的范围。当前步骤结束后，下一个被接纳的步骤才能看到“只看十一月”。已经执行的读取仍然有效。 |
| 用户希望做完这份，再开始下一份 | `followup()` 把消息放入 `next-turn`。同一轮的后续工具步骤只领 `next-step`。 | 当前轮自然结束后，驱动器可以用同一 Session 开下一轮。连续排入两条后续任务，每次开轮至多领取其中一条。 |
| Agent 空闲时，用户通过中途引导入口发送第一条消息 | `steer()` 和 `followup()` 都会唤醒空闲驱动器。新轮先取全部 `next-step`，再取至多一条 `next-turn`。 | 空闲时单发一条 `steer` 也能开轮。有积压的背景信息时，同一次首步可以同时收到背景和用户任务。 |
| 插件只想留下背景信息，暂时不需要模型工作 | `inject()` 把消息放进 `next-step`，不主动唤醒。 | 忙碌时可以在下一步消费。空闲时即使信息已经入队，也可以一直等到其他输入唤醒 Agent。 |

领取是一次明确的截点。在一个步骤已经领完消息、仍在准备提示词时才到达的补充，会留给更晚的步骤。队列按消息 ID 支持编辑和撤回，作用范围是仍在排队的消息。[队列与领取顺序](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/inbox.ts) · [步骤准备期间新输入的测试用例](../../evals/agents/deepseek-harness/packages/core/agent-loop/tests/interception.spec.ts)

### 1.1 同样是给下一步补信息，什么时候用 steer，什么时候用 inject？

发送方要决定的是：如果 Agent 此刻已经空闲，这条消息本身是否值得启动一次处理？用户在 Web 选择中途引导，例如“只看十一月”，入口调用 `steer`。插件更新了可供下次核账使用的汇率，允许等到 Agent 下次工作时再读，可以调用 `inject`。两者通常都写入 `next-step`，所以正在读账单时，两条消息都可能在同一个后续 Step 出现。默认循环按调用入口决定是否唤醒，不分析消息措辞。[发送入口](../../evals/agents/deepseek-harness/packages/api/session-controller/src/commands.ts) · [投递与唤醒实现](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/agent.ts)

工具若正在 `job_output(wait: true)` 等某个作业，还会区分消息来源。用户的补充进入下一步队列后，工具可提前结束这次等待，作业继续运行。另一个作业送来的插件通知只排队，当前等待照常进行。该工具检查 `message.source.kind`，所以这是工具对用户输入的响应策略；`steer` 本身不会取消在途命令。后台作业完成后需要主动唤醒空闲 Agent 的情形见第 4 节。[等待实现](../../evals/agents/deepseek-harness/packages/jobs/tool-jobs/src/index.ts) · [等待期间的输入用例](../../evals/agents/deepseek-harness/packages/jobs/tool-jobs/tests/steer-wait.spec.ts)

personalAgent 已有同轮补充。Web 如何同时支持“排到下一轮”，以及确认等待、关页和重启后如何接回，见[会话输入候选设计](../optimization/to_verify/session-input-inbox.md)。

## 2. 消息从排队列表里消失，模型就已经读过了吗？

假设用户刚发出“先只读账单”，部署此时却无法准备模型路由。判断用户是否需要重发，要查输入走到了哪一步。

| 最后跨过的边界 | 循环做了什么 | 如何解释 |
| --- | --- | --- |
| 已领取，正在准备步骤 | 驱动器先记 `turn/start`，领取消息，取本步模型和工具，再组装提示词，执行 `agent/pre-step`。 | 领取只表示驱动器正在处理消息。步前策略明确返回 `reject` 时，本轮记为 `blocked`，不产生 `step/start`，该批已领消息也不会自动退回。 |
| 步前准备抛异常，尚无 `step/start` | 错误路径把尚未结算的领取批次放回 `next-turn` 队首，前提是队列没有被显式清空。 | 消息仍可在后续唤醒后处理。若用户点击停止并选择默认的清队列行为，驱动器尊重这次撤回。 |
| 已有 `step/start`，请求准备失败 | 步骤开始即结算领取。准备调用成功后才把此次接纳的用户消息记成 `user/message`，随后构造实际请求。 | 可能出现“步骤已开始、没有模型可见的用户消息、队列也已清空”。因此查某句话是否提交，要看对应消息和请求边界。 |

首步被接纳但消息列表为空时，循环也可以直接结束一个零步骤的轮次。例如，唤醒驱动器的消息在领取前已被移除，且没有其他输入需要处理。[领取结算用例](../../evals/agents/deepseek-harness/packages/core/agent-loop/tests/inbox-settlement.spec.ts) · [生命周期顺序](../../evals/agents/deepseek-harness/docs/agent-lifecycle.zh.md)

## 3. 工具返回以后，谁决定还要不要问一次模型？

| 上一步的结果 | 默认循环怎样处理 | 对账单任务意味着什么 |
| --- | --- | --- |
| 模型提出读取文件，工具批次正常返回且未要求收尾 | 先记录模型的工具请求，再执行整个批次。结果进入历史，批次附带的上下文进入下一步队列，本轮进入下一步。 | 用户只问了一次，模型可以先读明细，再基于真实返回值计算差额。 |
| 模型给出普通文字，或工具批次返回 `concluded` | 该步具备收尾条件。如果还有 `next-step` 输入，驱动器先处理它。队列为空时才触发串行的 `agent/turn-stopping`，随后再次检查队列。 | 回复刚写完，“只看十一月”已经排入当前轮，或收尾插件在这个时刻补入工作，本轮仍可继续。只有 `next-turn` 在等时，先结束本轮。 |
| 请求失败，错误处理插件决定重试 | 失败尝试留下 `assistant/attempt`。循环保持同一 Turn 和 Step，重新准备请求，沿用本步工具与已接纳的用户消息。 | UI 可能显示两次请求尝试，但用户任务只有一个步骤。重试细节见[模型调用篇](llm.md)。 |
| 模型本次输出触及 `max-tokens` | 循环在工具派发前返回该结束原因。若待处理的中途输入又推动本轮多走一步，后续普通成功也不会抹掉此次截断。 | 半截工具参数不会触发执行。这里限制的是一次生成的输出。此版本默认循环没有按整轮累计 token 强制停机的内置上限。 |

默认循环消费的是模型结束原因、工具批次结果、收件箱和收尾监听器。一次 `turn/end` 记为 `completed`，说明控制流程正常收尾。账单是否核对正确，还要看输出和业务证据。[继续与停止分支](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/agent.ts) · [截断输出的组装](../../evals/agents/deepseek-harness/packages/llm/llm/src/assembler.ts) · [工具批次结算](tool.md)

## 4. 后台测试结束了，父会话什么时候真正处理结果？

假设 Agent 启动后台测试后继续读代码，测试完成时还有一条结果尚未被 Agent 取走。安装作业控制插件后，**由作业插件决定这一条通知是否需要唤醒，由默认循环决定它在哪个步骤被消费**。

| 所属 Agent 的状态 | 作业插件的动作 | 下次推理发生在何时 |
| --- | --- | --- |
| 正在执行另一项工作 | 通过 `inject()` 放入当前轮的下一步队列。 | 已进行的模型请求或工具可以先结束。多个作业在下次领取前完成时，通知可以被同一个步骤一起消费。 |
| 已空闲，使用默认 `wakeup` 策略 | 通过 `followup()` 主动开新轮，让所属会话处理未取走的结果。 | 用户不必再发一句“检查完了吗”。若部署设置了连续唤醒上限，达到上限后改为仅注入。 |
| 已空闲，部署设置 `quiet` | 通过 `inject()` 留下通知。 | 下一次有人或其他机制唤醒时再处理。作业已完成、通知已入队、模型已读到是三个不同的时刻。 |

仓库的后台通知快照给出了忙碌分支的事件顺序。作业在第二步期间完成，队列收到通知，第二步的工具先返回，第三步才出现承载通知的 `user/message`。[作业结果投递](../../evals/agents/deepseek-harness/packages/jobs/tool-jobs/src/index.ts) · [后台通知事件样例](../../evals/agents/deepseek-harness/snapshots/session/background-job-notice/session.v4.jsonl)

## 5. 用户点了停止，已发生的工作怎么收尾？

默认 `cancel()` 会清空两个待处理队列，并向当前活动发取消信号。调用方显式传入 `keepInbox` 可以保留排队的工作。取消信号发出后，若用户又发送一条能唤醒 Agent 的消息，驱动器会把它排到新轮，等旧活动退出后再处理。[取消与重新唤醒](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/agent.ts) · [取消时序用例](../../evals/agents/deepseek-harness/packages/core/agent-loop/tests/cancel.spec.ts)

用户已经看到半段回答时，循环会尽可能保留可用的文字或推理前缀，在助手消息上标记 `interrupted`。没有可用前缀时，只结算请求尝试。若工具已经写入文件，停止不能撤回那次写入。宿主崩溃且未记录工具结果时，恢复端如何处理见[会话篇](session.md)。[流式前缀与工具执行边界](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/agent.ts)

## 6. 真实运行里，怎样数清一轮走了几步？

Marathon 第 143 轮只接收了一次用户任务。事件序号 2518 是 `turn/start`，2520、2526、2531、2536 分别开始四个步骤。前三步都记录了 `bash` 调用及结果，第四步给出文字总结，2539 才以 `completed` 结束这轮。由此可以从日志核实“四步属于同一任务”，也可以查出每次模型决策能用到哪些前一步结果。

对照空响应协议样例，只有一对 `step/start` 和 `step/end`，两者之间依次出现失败尝试、重试记录和成功的助手消息。**数步骤看步骤边界，数尝试看请求结算，数任务轮次看轮次边界。** Marathon 归档使用较早的 Harness 提交 `2e39e70496aa02986ca6a820c5d497e816b69d7e`。空响应是仓库的协议样例，两者各自说明相应路径。[第 143 轮原始轨迹](../../.tmp/marathon-20261123-run/deepseek/turn-143.json) · [Marathon 评测记录](../problems/marathon/marathon-0.md) · [空响应样例](../../evals/agents/deepseek-harness/snapshots/session/empty-response-retry-current/session.v4.jsonl)
