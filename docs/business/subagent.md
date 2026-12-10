# DeepSeek Harness 怎样委派调查，再追问同一个子 Agent？

本篇讲直接委派。若要判断何时需要共享任务板、脚本编排或每轮换一个调查者，见[多 Agent 协作方式](multi-agent.md)。

父 Agent 把“查清账单为何少了一天”交给名为 `reviewer` 的子 Agent，自己继续检查导入代码。子 Agent 回报“可能与时区有关”，父 Agent 随即要求它“用 UTC 跨日样本验证”。要接着查，父 Agent 得能按名称找到原调查者，子 Agent 得能读到自己的调查历史，验证的证据还得回到父会话。

本文依据 DeepSeek Harness 提交 `841f76d3c51966375ebed9b25512ebce4ac02079`。委派工具发起任务，子 Agent 服务管理身份、运行和回传，具体后端决定能否继续。生命周期中的一次执行称为 activation。同一可继续子会话可以经历多次执行。[委派工具](../../evals/agents/deepseek-harness/packages/subagent/tool-subagent/src/index.ts) · [子 Agent 管理器](../../evals/agents/deepseek-harness/packages/subagent/subagent/src/manager.ts)

## 1. 父 Agent 委派“查时区”，子 Agent 一开始知道什么？

| 所选后端 | 启动时可以使用的上下文 | 父 Agent 应在这次任务里写清什么 |
| --- | --- | --- |
| 本地新建（spawn） | 新子会话使用自己的历史，从调用者当时的工作目录出发。调查者接到明确投递的任务。 | 当前故障、可复现输入、涉及的文件、要返回的证据。如果当前对话才刚提到“十一月最后一笔”，需要把这条线索交给它。 |
| 本地分叉（fork） | 创建时继承父会话截至最后一个已结束轮次的历史前缀。正在进行的父轮不在前缀里。子会话后续独立追加历史。 | 以前几轮已确认的字段语义可被继承。父轮刚读出的失败样本、刚修改的判断仍要随委派说明。以后追问时沿用子会话，不会再复制一份最新父历史。 |
| 一次性外部后端 | 运行时按该后端声明的能力启动一次执行，结算后交回结果。 | 把验收问题和所需返回材料一次交代清楚。这次执行结束后无法通过 `send_message` 让原目标继续调查。 |

模型侧委派工具调用 `startActivation()`，选择向父级投递，启动成功先返回子级名称。名称如 `reviewer`，嵌套子级可为 `reviewer/checker`，树根称为 `lead`。名称用于寻址，启动回执只说明委派已被接受。父级后续改工作目录或切换模型，也不会自动改掉已创建子级的目录和模型选择。[新建后端](../../evals/agents/deepseek-harness/packages/subagent/subagent-spawn-in-process/src/index.ts) · [分叉选取历史的位置](../../evals/agents/deepseek-harness/packages/subagent/subagent-fork-in-process/src/index.ts) · [子级身份与运行约定](../../evals/agents/deepseek-harness/packages/subagent/subagent/README.zh.md)

## 2. 父 Agent 怎样确认“UTC 跨日验证”交给了原来的调查者？

| 目标此时的状态 | `send_message` 如何投递 | 成功返回意味着什么 |
| --- | --- | --- |
| `reviewer` 仍在执行第一轮调查 | 服务先验证调用者和目标属于同一棵树，再将追加要求作为中途输入投递给目标。 | 返回的 `messageId` 表示目标收件箱已接收。正在运行的模型请求保持原输入，目标在下一步骤边界处理补充。 |
| 可继续的子 Agent 已经空闲，仍在内存 | 唤醒该目标，使用同一子 Session 开后续轮次，复用其已取得的调查材料。 | 父级收到的是投递回执。验证结论稍后经通信或结算通知到达。 |
| 本地子 Agent 已释放，只剩历史 | 树根在线，且持久化、会话查询、可继续的描述信息和后端均可用时，服务按原子会话恢复目标，再投递。只需恢复目标，离线的中间创建者可以保持离线。 | 子级能从自己的历史接着工作。恢复要重新通过容量等检查，描述信息损坏或无法续行时会返回错误。 |
| 名称指向一次性目标、无关会话或当前调用者自身 | 控制工具先解析名称，再由服务核对树关系、目标能力和调用资格。查到一段历史或知道 Session ID，并没有获得向它投递的权限。 | 调用失败。父 Agent 可依据已回传证据重新委派，不能把这当作原调查者已经接收。 |

同树中的可继续成员可以互相传话。中断权限更窄，`interrupt_agent` 要求调用者是目标的祖先。中断本地后代只停止其当前轮，后代的后代可继续工作，目标将来仍可接新任务。一次性外部执行被中断后不能续谈。中断回执表示已接受停止请求。[消息与中断入口](../../evals/agents/deepseek-harness/packages/subagent/tool-subagent-control/src/index.ts) · [持久化子级描述](../../evals/agents/deepseek-harness/packages/subagent/subagent/src/descriptor.ts) · [继续与冷恢复用例](../../evals/agents/deepseek-harness/packages/subagent/subagent/tests/continuation.spec.ts)

## 3. 子 Agent 结束后，父会话实际收到哪部分调查材料？

用“验证跨日样本”为例，子级最终写出“样本 A 的时间戳转换后从 11 月 30 日变为 12 月 1 日”。本地执行结算时，管理器收集停止原因和最终输出，按启动时确定的投递方式交付。

| 交付场景 | 接收方得到什么 |
| --- | --- |
| 工具发起委派，直接父级仍在线 | 清理后，管理器向同一棵树的直接父级投递来源为 `subagent-settled` 的消息。正常情况下，父级忙碌则投给下一步，空闲则唤醒新轮。通知可带子级最终非空文本、结构化结果或诊断。父级需要的样本、命令或结论应写入回报，子级全部工具输出和推理历史不会逐项转发。 |
| 子级刚用 `send_message` 将结果发给父级，随后直接结束 | 满足去重条件时，结算通知说明刚才已经发过消息，省略重复的收尾文本。如果子级后来又领取输入或调用工具，则需要重新判断其最终输出。 |
| 子级输出被截断、报错或被中断 | 结算消息区分停止原因，并可附已有的部分文本。父级能用部分发现继续调查，但不能把“执行已结束”换算成“假设已验证”。 |
| 直接父级已离线，或工作流选择自己等待 | 父级通知不会为了投递而冷启动离线父级。用 `delivery: 'caller'` 的工作流等待执行结果，自行消费，父会话不会额外收到完成消息。 |

因此，父 Agent 要汇总两份调查时，可先检查每条通知的来源、停止原因和实际证据，再判断还缺哪份材料。子 Agent 有问题要问用户时，则应把未决问题交回主会话，见[用户交互篇](interaction.md)。[结算投递](../../evals/agents/deepseek-harness/packages/subagent/subagent/src/manager.ts) · [通知内容与停止原因](../../evals/agents/deepseek-harness/packages/subagent/subagent/src/continuation-messages.ts)

## 4. 同时派两名调查者，怎样知道该等谁？

- **查成员用 `list_agents`。** 它从当前树的目录列出根和可达的可继续后代，读取历史目录也不必唤醒目标。一次性外部子级可以占用运行名额，却不作为可继续成员列出，所以不能通过数列表行来计算剩余并发量。[成员发现](../../evals/agents/deepseek-harness/packages/subagent/tool-subagent-control/src/list-agents.ts)
- **等新输入用 `wait_agent`。** 它等待的是调用者自己的下一步收件箱。子级完成通知、同树消息、用户中途补充都可能让它返回 `timedOut: false`。它不消费该消息，也不证明两个子级都已完成。超时只说明等待窗口结束，子级仍可继续运行。[等待语义](../../evals/agents/deepseek-harness/packages/subagent/tool-subagent-control/src/wait-agent.ts)
- **创建与冷恢复共用树级容量。** 默认一棵树最多 8 个占用名额的子级，根不占。启动中、驻留或停止中的执行都可能占名额，清理后才释放。容量满时拒绝新启动或冷恢复，向已驻留子级追问可复用既有名额。递归深度另行校验，决定子级还能否再委派一层。[容量与深度](../../evals/agents/deepseek-harness/packages/subagent/subagent/README.zh.md) · [容量边界用例](../../evals/agents/deepseek-harness/packages/subagent/subagent/tests/continuation.spec.ts)

## 5. 从一对父子会话记录能看出什么？

上游标为 `recording: live` 的进程内新建样例中，用户要求子级只回复 `CHILD_OK`，父级最终回复 `PARENT_DONE`。父日志先有委派工具结果 `started subagent agent-1`。父级随后已经输出了一次 `PARENT_DONE`。查看对应子日志，可以单独核实子级确实生成了 `CHILD_OK`。父日志的下一轮确实收到来源为 `subagent-settled`、包含 `CHILD_OK` 的通知，再次输出 `PARENT_DONE`。**同一段父级回答在通知到达前后都出现了。** 要验证父级是否真的拿到调查结论，应该查通知何时进入父会话。[录制说明](../../evals/agents/deepseek-harness/snapshots/session/subagent-spawn-in-process/snapshot.yml) · [父会话](../../evals/agents/deepseek-harness/snapshots/session/subagent-spawn-in-process/session.v4.jsonl) · [子会话](../../evals/agents/deepseek-harness/snapshots/session/subagent-spawn-in-process/session.1.v4.jsonl)

另一个人工编写的截断样例把 `partial one` 带回父会话，同时明确说明子级在完成前耗尽输出空间。它给出了“收到部分产出，仍需继续验证”的对照。[截断后的父会话记录](../../evals/agents/deepseek-harness/snapshots/session/subagent-max-tokens-partial/session.v4.jsonl)
