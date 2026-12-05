# DeepSeek Harness 怎样记住长任务、审阅计划和跟踪待办？

用户要求“修复账单导入失败，补回归测试，输出修复报告。先把方案给我看”。假设 Agent 改完代码就宣布结束，可以沿三处记录定位遗漏。**Goal** 保存跨轮要完成的目标，**Plan Mode** 让用户先看方案再决定是否进入实施，**Todo** 记录模型报告的任务进度。漏掉报告，可能是最初没有把它写进目标，也可能是执行中把它从待办清单里删掉了。

本文依据本仓库 DeepSeek Harness 提交 `841f76d3c51966375ebed9b25512ebce4ac02079`。Goal 状态服务、自动续行驱动器、面向用户的命令、面向模型的工具、计划模式与待办工具分别装配。下文账单是业务示例，第 6 节给出固定版本的用例和快照。

## 1. 收到一项多步骤任务，三种机制分别留下什么？

| 用户想得到什么 | 谁负责，记录在哪里 | 下一次谁会读它 |
| --- | --- | --- |
| 修复、测试、报告三项交付要求能跨轮保留 | Goal 服务在当前 Session 维护至多一个当前目标，`goal/change` 保存目标、阶段、修订和轮数上限等事实。用户可以用 `/goal`，模型也可以依据根 Agent 当前轮的人类直接请求调用 `create_goal`。 | `get_goal` 能读当前状态。自动续行时驱动器把目标原文和轮号放进下一轮消息。单独修改目标不会把原文自动注入每个 Step。 |
| 用户先审方案，再决定是否允许 Agent 离开规划阶段 | `/plan` 进入计划模式。`plan/mode` 保存该 Agent 的模式，启用时每个模型请求带部署提供的规划指引。送审时，模型另行提交完整 Markdown 计划。 | 模型读取指引，用户审阅实际提交的计划文本。恢复会话或从历史分支继续时，可以从日志重建模式。 |
| 做到哪了，下一件事是什么 | 模型用 `todo_write` 提交一张完整清单，每项含内容和 `pending`、`in_progress` 或 `completed`。每次写入追加一条 `todo/write`。 | 界面投影显示当前清单，工具返回各状态计数。模型可以把“修复”标为完成，把“跑回归”改为进行中，把“写报告”留在待办里。 |

用户审过计划，Goal 中的目标不会因此自动完成。模型把 Todo 全部勾完，也不会自动产生测试结果、报告文件或 Goal 的完成决定。三项机制可以针对同一任务配合。[Goal 服务](../../evals/agents/deepseek-harness/packages/goal/goal/src/index.ts) · [计划模式](../../evals/agents/deepseek-harness/packages/plan/plan-mode/src/index.ts) · [Todo 写入及投影](../../evals/agents/deepseek-harness/packages/todo/tool-todo/src/index.ts)

## 2. 模型这一轮已经回答完，谁发现目标还需要继续？

假设第一轮只定位了导入异常，Agent 已经空闲。装配 `goal-round-driver` 后，一次自动续行（Goal Round）按下面的条件启动。

1. 驱动器检查目标仍为 `active`，本进程的自动续行仍为 `armed`，并优先让已排队的普通工作得到处理。装配子 Agent 服务时，还会等仍在推进的后代工作，避免父 Agent 新开一轮只为等待。
2. 驱动器复核保存状态和轮数，预留下一轮，通过 `followup()` 把目标、轮号及上限放回**同一个会话**。例如第二轮可以读到第一轮已经找到的堆栈和文件位置。
3. 轮次被领取时再次核对目标身份、修订和轮号。只有来源匹配、实际进入历史的 Goal Round 才计数。用户插入一条普通要求、过期预留被撤回，都不会白用一次额度。
4. 本轮若未完成，驱动器到下一次空闲时再判断。达到上限且目标仍需推进时，将其置为 `blocked` 并记录 `round-limit`。用户的普通会话仍可使用。

例如，将上限显式设为 2，就最多接纳两次自动续行。默认上限是 256，可在部署或目标上指定。耗尽后想继续该目标，要先提高上限再恢复。一次续行自身可有多个模型步骤和工具调用。它与单次模型的输出 token 上限、上下文窗口分别计量。[续行条件与计数](../../evals/agents/deepseek-harness/packages/goal/goal-round-driver/src/index.ts) · [续行提示](../../evals/agents/deepseek-harness/packages/goal/goal-round-driver/src/prompt.ts) · [Turn 与 Step](agent-loop.md)

## 3. 用户改目标、暂停，或者关掉应用后再打开，会发生什么？

| 现场 | 实际处理 | 对“修复、测试、报告”的影响 |
| --- | --- | --- |
| 自动轮即将启动，用户改为“报告中也要给出失败样本” | 目标变更绑定精确的 `id` 和 `revision`。旧写入因修订过期而失败，驱动器在接纳预留轮前复核修订。 | 新的自动轮读更新后的目标。旧轮的完成声明不能覆盖用户刚改过的要求。 |
| 用户主动暂停，稍后打开同一会话 | `paused` 是持久阶段。用户控制入口可显式恢复，模型的 `update_goal resume` 对已经持久暂停的 Goal 有单独限制。 | 打开页面可以查看未完成目标。用户仍可决定什么时候重启自动工作。 |
| 宿主重启或会话分叉时目标仍为 `active` | 目标、修订和已用轮数随历史保留。自动续行的 `armed` 授权属于当前进程，恢复或分叉后为 `disarmed`。 | 状态可以显示“目标仍有效”，同时没有新轮自动启动。人类在当前会话要求继续，可重新授权尚有额度的目标。 |
| 模型声称完成，或者认为缺条件无法推进 | 工具按调用来源、开放轮次及目标修订核对权限。与当前目标匹配的自主轮可报告完成。自主报告阻塞还要给出原因并满足轮数门槛，默认至少 3 轮。模型负责判断同一障碍是否持续。 | 运行时能拦过期或过早的声明。报告是否真的生成、回归是否覆盖原缺陷，仍要核对产物和测试结果。 |

源码入口见[Goal 状态契约](../../evals/agents/deepseek-harness/packages/goal/goal/src/domain.ts)、[模型工具权限](../../evals/agents/deepseek-harness/packages/goal/tool-goal/src/authority.ts)、[阻塞与完成处理](../../evals/agents/deepseek-harness/packages/goal/tool-goal/src/index.ts)和[用户控制入口](../../evals/agents/deepseek-harness/packages/goal/command-goal/src/index.ts)。

## 4. 用户要求“先给我看计划”，到底约束了什么？

模型通过 `exit_plan_mode` 提交以标题开头的完整 Markdown 计划，用户直接审阅这份内容。选择 **Approve** 后，退出意图在后续被接纳的步骤生效，同一批工具剩余部分仍沿用规划状态。选择 **Keep planning** 时，工具以 `PLAN_REVISION_REQUESTED` 把反馈交回模型，模式保持，模型可以修订重提。若用户关闭审阅准备自己发言，工具请求本轮收尾，下一条用户消息接着谈。没有交互服务或无人能接审阅时，送审无法取得批准，用户仍可直接用 `/plan off` 切换模式。[审阅与生效时点](../../evals/agents/deepseek-harness/packages/plan/plan-mode/src/index.ts)

规划指引本身通过提示词影响模型。即使用户要求“批准前不要改文件”，Plan Mode 也不会单凭模式隐藏全部写入工具，或拦截一批同时包含送审和写入的调用。需要强制禁止写入时，实际约束来自部署的沙箱、工具策略和审批。用户批准这份方案，也只决定退出规划阶段，具体操作的权限仍在执行时判断。[计划模式契约](../../evals/agents/deepseek-harness/docs/subsystems/plan.zh.md) · [工具批次与计划审阅](tool.md) · [用户交互](interaction.md)

## 5. Todo 能防止遗漏回归和报告吗？

| 现场 | Todo 的行为 | 容易漏看的细节 |
| --- | --- | --- |
| 模型想把“补测试”改为进行中 | 每次调用提交**完整替换列表**。内容要非空且唯一，允许几个进行中项目由 `allowParallelInProgress` 配置。 | 这次只传“补测试”，未包含的“写报告”就从最新列表消失。服务不会根据 Goal 自动补回漏项。 |
| 这一轮结束，用户还在看进度，然后开启新一轮 | 界面所用的 `todos` 投影在 `turn/end` 后保留清单，到下一次 `turn/start` 清空。历史 `todo/write` 仍可回看。 | 下一轮看到空清单，不表示上轮已全部完成。跨轮交付要求仍可从 Goal 和历史中找回。 |
| 模型连续很多步只调工具，长期没更新待办 | 可选提醒默认关闭。开启后，提醒插件另存一份由历史推导的未完成列表。默认从上一次写清单或提醒开始累计 64 条 `assistant/message`，在工具仍可见、步骤被接纳时附带提醒。 | 提醒的计数可跨轮，和界面清单的清空时机不同。提醒让模型对照真实进展更新整表，不会代填完成状态，也不会单独唤醒空闲 Agent。 |

当“修复”被标成完成而测试还没跑时，可先查 Goal 是否保留测试要求，再查最后一次写入是否保留测试项，最后核实是否真的留下运行结果。仅凭任何一处都不足以断言交付完成。[完整列表校验与清空](../../evals/agents/deepseek-harness/packages/todo/tool-todo/src/index.ts) · [未完成项与提醒计数](../../evals/agents/deepseek-harness/packages/todo/tool-todo/src/reminder.ts)

## 6. 哪些行为有可复查的例子？

- **轮数耗尽。** 上游驱动器测试把目标上限设为 2，提供两次普通文字回复。断言历史只接纳轮号 1 和 2，模型被请求两次，最后 Goal 为 `blocked`、原因为 `round-limit`。这能说明驱动器按轮计数，不能据此判断任务质量。[轮数上限用例](../../evals/agents/deepseek-harness/packages/goal/goal-round-driver/tests/goal-round-driver.spec.ts)
- **模型忘了更新待办。** 人工编写的会话样例先记录一项 `in_progress`，第二步运行 Bash 输出 `progress`，第三步出现来源为 `todo-reminder` 的消息。提醒到达时，原项目仍是进行中。样例使用缩短的提醒间隔。[样例配置](../../evals/agents/deepseek-harness/snapshots/session/todo-update-reminder/cordis.yml) · [会话记录](../../evals/agents/deepseek-harness/snapshots/session/todo-update-reminder/session.v4.jsonl)
