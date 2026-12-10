# DeepSeek Harness 有哪几种多 Agent 协作方式？

按谁分配工作、谁决定下一步，可以把 DeepSeek Harness 的常用协作方式分为 **3 种：Subagent 直接委派、Agent Teams 共享任务板、Workflow 脚本编排**。此外还有一个可选的实验工具 Ralph，它在 Workflow 引擎上实现了固定的多轮接力。以下依据本地源码提交 `da0d9842537f4ce472691d53ad9467eaa5a0b0a8`。基础配置装配了前三种方式所需的插件，Team 任务板默认关闭。[基础配置](../../evals/agents/deepseek-harness/packages/bundle/base/cordis.patch.yml) · [Team 模式设置](../../evals/agents/deepseek-harness/packages/team/agent-team/README.zh.md)

假设用户要查清“为什么月底账单少了一天”。同一个问题，分工方式取决于调查怎样推进。

| 调查需要 | 选择 | 谁接过下一步 |
| --- | --- | --- |
| 先请一位调查者查时区，看完证据再决定追问什么 | Subagent | 父 Agent 收到具名子 Agent 的回报，决定追问、追加委派或回答用户。 |
| 几个人同时复现、查代码、验证修复，需要知道谁在做哪项、哪项还在等 | Agent Teams | 成员查看同一块任务板，按负责人和依赖认领工作，通过消息交接证据。 |
| 对 30 份账单执行相同检查，把异常项送去复核，最后汇总 | Workflow | 脚本接收每个子结果，决定哪些项目进入复核，再把汇总值交给父 Agent。 |
| 用户明确要求每轮换一个全新 Agent，接着前一轮留下的材料查 | Ralph（实验插件） | 固定循环把同一目标和上一份交接报告交给新 Agent，新 Agent 从共享工作区核实进度。 |

要观察产品在真实多轮任务里会选哪种协作方式，可以用同一份 ClawArena-Team 原题运行 personalAgent 和 DeepSeek Harness。原版检查器给每轮交付打分；是否调用过 Workflow、是否创建或续谈子会话，分别查对应的原生工具和会话记录。[公开数据集接入与证据口径](../../evals/ClawArena-Team/README.md)

## Subagent 怎样接着问同一个调查者？

父 Agent 调用 `subagent` 把时区问题交给 `reviewer`，先拿到名称，便可继续检查导入代码。等到 `reviewer` 报告“可能与 UTC 跨日有关”，父 Agent 再用 `send_message` 把一条失败样本发给它。本地可继续的子会话保留自己的调查历史。父 Agent 可以根据这次验证的结果决定下一步。[委派工具](../../evals/agents/deepseek-harness/packages/subagent/tool-subagent/src/index.ts)

`spawn` 和 `fork` 决定子 Agent **从什么上下文开始**。基础配置把 `subagent` 绑定到 `spawn`，从新会话开始；`subagent_fork` 则继承父会话已经结束的轮次。父级在当前轮刚读到的样本，需要随任务交给子级。Codex、Claude Code、ACP 等外部后端也能接受直接委派，但只执行一次。名称寻址、冷恢复、结果通知和一对父子会话的实录见[直接委派与追问](subagent.md)。

## Agent Teams 怎样协调有依赖的工作？

personalAgent 的 Conversation 可以让本地子会话在同一块板上认领、交接和复核。部署时开启 `deferred_work.local_agents`；显式配置工具组时同时选 `conversation_control`、`delegation` 和 `agent_teams`。在同一根会话追问，仍可查看成员写下的结果。成员执行授权和续谈绑定到创建它的父任务。成员用 `list_agents` 确认自己的地址、负责人和同伴。成员用 `wait_agent` 等待团队消息、完成通知或用户补充。前一位完成后，负责人会收到回执，同级成员之间用 `send_to_agent` 通知下一位。负责人用 `await_results` 收集实际完成结果。产品契约见[本地 Agent Team](../adr/0078-agent-teams.md)。

开启根会话的 Team 模式后，同一棵 Subagent 树上的成员使用原有名称和消息工具，共享一块持久化任务板。以账单调查为例，负责人可以用 `team_task_create` 建立“复现漏账”“定位时区转换”“验证修复”三项任务，把前两项设为第三项的依赖。成员通过 `team_task_list` 或 `team_task_get` 读取状态，再用 `team_task_update` 携带读到的修订号认领或完成任务。如果依赖未完成，认领会被拒绝。如果另一成员已更新同一项，旧修订也会被拒绝。[任务工具](../../evals/agents/deepseek-harness/packages/team/tool-agent-team/src/index.ts) · [归属、依赖与修订检查](../../evals/agents/deepseek-harness/packages/team/agent-team/src/task-board.ts)

这里有两个不同的交接时刻。前两项完成时，“验证修复”变为可认领，任务板记录了这次变化。要让空闲的验证者立即开工，成员还要用 `send_message` 发去样本位置和修复说明。单独改任务状态不会唤醒验证者。根 Agent 可以改派任务，最后由它收齐验证证据并回答用户。[Team 消息、等待与任务板](../../evals/agents/deepseek-harness/packages/team/agent-team/README.zh.md)

## Workflow 怎样收齐一批子结果？

用户明确要求工作流或大规模多 Agent 编排时，父模型可向 `workflow` 提交 JavaScript 脚本。比如脚本用 `parallel()` 并行检查 30 份账单，每份调用一次 `agent()`，然后挑出异常项交给另一批子 Agent 复核。如果希望每份账单查完就进入自己的复核阶段，可以用 `pipeline()`，各项独立推进。[Workflow 工具约定](../../evals/agents/deepseek-harness/packages/workflow/tool-workflow/README.zh.md) · [并行和流水线实现](../../evals/agents/deepseek-harness/packages/workflow/workflow-ptc/src/runtime.ts)

脚本启动子 Agent 时指定 `delivery: 'caller'`，所以子结果直接返回给脚本。普通子任务失败时，`agent()` 可以返回 `null`。在这个例子里，脚本应单列“未取得结果”的账单，否则汇总时可能把它算作“已检查且正常”。前台调用把脚本最终返回的 JSON 交给父模型；启用后台执行时，父模型先拿到作业标识，再取得最终结果。[结果回收](../../evals/agents/deepseek-harness/packages/workflow/workflow-ptc/src/host.ts) · [前台与后台返回值](../../evals/agents/deepseek-harness/packages/workflow/tool-workflow/README.zh.md)

上游有一次标为 `live` 的单子任务录制。脚本等待子 Agent 回复 `WF_CHILD_OK`，再执行 `return { reply }`。父会话的 `workflow` 工具结果里出现了 `{"reply":"WF_CHILD_OK"}`，父模型在下一步才答复用户 `WORKFLOW_DONE`。这段记录展示了一个子结果怎样经过脚本返回；上面的 30 份账单是分工示例。[录制说明](../../evals/agents/deepseek-harness/snapshots/session/workflow-run/snapshot.yml) · [父会话记录](../../evals/agents/deepseek-harness/snapshots/session/workflow-run/session.v4.jsonl)

## Ralph 每轮换人，调查怎样接得上？

用户明确要求 Ralph 式接力、且部署已安装实验插件时，父模型向 `ralph` 提交固定目标，还可以指定轮数上限。插件自带循环脚本，每轮启动一个全新子 Agent。比如第一轮在工作区保存跨日样本，并在结构化报告中列出文件位置和待验证条件。第二轮从同一工作区核对样本，能读到上一轮报告，父级和上一轮子级的对话历史都不会复制过来。[固定循环与轮次输入](../../evals/agents/deepseek-harness/packages/experimental/tool-ralph/src/index.ts)

当子 Agent 报告完成或给出具体阻塞时，循环返回该报告。达到轮数上限仍有待办时，返回 `budget-limited`。其中“完成”的判断来自最后一轮子 Agent，调用方可以按报告里的证据核查结论。Ralph 因此可以作为第 4 种**使用方式**单列；按编排实现，它是 Workflow 引擎的一个专用调用方。[Ralph 返回契约](../../evals/agents/deepseek-harness/packages/experimental/tool-ralph/README.zh.md)
