# DeepSeek Harness 怎样让测试在后台跑，完成后把结果交回会话？

用户要求“跑整套导入回归，同时帮我看下失败样本”。Agent 启动测试后可以先分析文件。如果十分钟后页面仍然没有测试结论，要先确认测试是否启动、日志由谁读取，再区分是进程还在运行，还是完成通知尚未被模型接收。此处的作业（Job）代表一次执行及其输出。需要追问调查过程时，另一种处理方式是使用[可继续的子 Agent](subagent.md)。

本文依据 DeepSeek Harness 提交 `841f76d3c51966375ebed9b25512ebce4ac02079`。以下采用随附的进程内后端 `jobs-local`、作业控制工具 `tool-jobs` 和 Bash 生产方。生产方负责真正运行或停止命令，注册表维护身份、归属、状态和输出，控制工具负责模型读写及结果通知。[作业契约](../../evals/agents/deepseek-harness/packages/jobs/jobs/src/index.ts) · [本地注册表](../../evals/agents/deepseek-harness/packages/jobs/jobs-local/src/index.ts) · [模型侧控制工具](../../evals/agents/deepseek-harness/packages/jobs/tool-jobs/src/index.ts)

## 1. 显式后台运行和“前台等久了”有什么区别？

| 用户意图与部署条件 | 怎样启动 | Agent 先拿到什么 |
| --- | --- | --- |
| 明知回归要十分钟，指定后台运行 | Bash 暴露并接到 `run_in_background: true` 时，通过已装配的注册表启动作业，通过准入后才启动生产方。 | 立即得到作业 ID，例如 `bash-…`。这份回执只说明后台工作已启动，可以继续读失败样本。 |
| 原以为是快速检查，前台等待超时 | 启用前台超时后转后台的行为时，命令从一开始就注册为作业，先等结果。超过前台等待期限，仍可凭作业 ID 收取后续输出。 | 很快结束时直接拿到命令结果。等待超时后可以把同一作业留在后台，无需再启动第二份测试。 |
| 显式后台运行，但当前会话没有控制器或已达到上限 | 注册表在调用生产方之前检查控制器、拥有者及容量。显式后台启动被拒后不会排队等待，也不会抢占其他作业。 | 工具返回错误，不能据此向用户报告“测试已开始”。前台调用尝试登记失败时，Bash 有自己的回退路径，可按前台超时终止策略运行。 |

本地后端默认每个拥有者最多 10 个运行中或正在停止的作业。已结算的历史记录不占该名额。用户说“把旧测试停掉，马上跑新的”，在旧测试真正结算前，新的后台提交仍可能收到 `JOB_LIMIT_REACHED`。[Bash 前后台分支](../../evals/agents/deepseek-harness/packages/shell/tool-bash/src/index.ts) · [准入与容量](../../evals/agents/deepseek-harness/packages/jobs/jobs-local/README.zh.md)

## 2. 用户、Agent 和另一个会话能看到同一份日志吗？

| 读取者想做什么 | 处理手段与结果 |
| --- | --- |
| 当前 Agent 看有哪些测试还在跑 | `job_list` 返回调用者有权查看的作业快照，含 ID、类型、标签和状态。列表用于盘点，没读走测试输出。 |
| 当前 Agent 要看“自上次以来又失败了哪些用例” | `job_output` 从模型侧游标收取尚未读过的标准输出、标准错误和可用终态结果。连续读同一 ID 通常得到增量，完整终态结果只交出一次。 |
| 用户在界面上滚动查看旧日志 | 观察者用 `readAt` 按字节偏移读仍保留的内容，独立于模型的消费游标。已经在页面展示的日志，稍后仍可以交给 Agent。 |
| 另一个会话猜到了作业 ID | 有所属 Session 的作业要核对调用者身份，读取或停止外部会话的作业会被拒绝。宿主程序还可显式创建无主作业，无主作业有单独的访问和容量规则。 |

本地注册表以有界缓冲保留输出，默认运行期上限为每个作业 262,144 字节。较早部分可能随着输出增长被挤出。界面支持按偏移读取，只表示可以读保留区间，不能据此承诺整个测试过程都有完整日志。[读取与控制契约](../../evals/agents/deepseek-harness/packages/jobs/jobs/src/types.ts) · [有界输出缓冲](../../evals/agents/deepseek-harness/packages/jobs/jobs-local/src/ring.ts) · [模型结果呈现](../../evals/agents/deepseek-harness/packages/jobs/tool-jobs/src/render.ts)

## 3. 等测试时，用户插话、等待超时和取消测试分别会怎样？

| 发生的事 | 本次等待 | 底层测试 |
| --- | --- | --- |
| `job_output(wait: true)` 到时还没拿到终态 | 结束这次等待并读取当前状态和可用输出。默认等 30 秒，模型传入的 `timeout_ms` 受配置上限约束。 | 可以继续运行。工具返回 `running` 不能算测试失败。 |
| 用户中途发“先只看导入模块” | 控制工具检测到下一步收件箱中来源为用户的输入，提前释放自己的等待。当前工具步骤结算后，模型能处理这条要求。仅排到下一轮的消息不会触发这个分支。 | 测试继续。若刚巧此时已经结算，当前读取与完成通知会协调，避免同一份终态输出发两遍。 |
| 用户明确让 Agent 停掉测试 | `job_kill` 按归属请求生产方取消，返回“已请求取消”或“已经结束”。 | 停止中可显示 `stopping`。直到生产方报告终态，才知道作业已经停止并释放名额。模型发起的 kill 不会再触发普通完成唤醒。 |

等待超时或中途让出等待只改变“Agent 现在等不等”。要判断测试是否通过，应查看终态、退出码及测试报告。取消后已经写出的文件也可能仍然存在。[等待与取消](../../evals/agents/deepseek-harness/packages/jobs/tool-jobs/src/index.ts) · [中途引导等待用例](../../evals/agents/deepseek-harness/packages/jobs/tool-jobs/tests/steer-wait.spec.ts) · [Bash 生产方](../../evals/agents/deepseek-harness/packages/shell/tool-bash/src/background.ts)

## 4. 完成时父会话没在等，谁把失败结果送回来？

作业生产方结算后，控制插件查找拥有它的 Agent。对于尚需投递的一次完成，归属和 Agent 当时的状态决定结果去哪里。

| 结算时的情况 | 插件怎么处理 | 业务结果 |
| --- | --- | --- |
| 所属 Agent 正在看失败样本 | 用 `inject()` 放入其下一步收件箱。 | 当前请求先结束，随后一个步骤可接收多项已完成测试的通知。 |
| 所属 Agent 已空闲，配置使用默认 `wakeup` | 用 `followup()` 开启后续轮。可配置连续唤醒上限，达到后改为只注入，领取新的用户输入可重置计数。 | 用户无需再问一遍“跑完了吗”。配置 `quiet` 时结果等待下次唤醒，适合希望由用户控制何时继续的部署。 |
| 已有等待方在结算时接走结果，或模型先用 `job_output` 收走了待投递结果 | 对正在被等待的结算跳过普通通知。若通知已排队但尚未被接收，主动读取可撤回该通知。 | 模型不会因同一终态反复作答。若一次等待早已超时，之后才完成，则仍可正常通知。 |
| 输出很短，或者测试吐出了很长的日志 | 短通知内联未读输出和可用终态结果。完整通知须符合 `inlineOutputBytes`（默认 2,048 字节）以及生产方的输出限制。太长时通知指向 `job_output`。 | 少量失败信息可直接用于回复。大输出由模型按 ID 领取，避免完成消息占满上下文。待处理通知若未进入模型可见历史，控制插件保留可供主动领取的输出。 |

控制插件按照作业所属会话路由。这和子 Agent 向直接父级回传调查结论有不同的寻址和内容规则。作业何时被当前轮消费，可对照[循环篇](agent-loop.md)与[作业投递实现](../../evals/agents/deepseek-harness/packages/jobs/tool-jobs/src/index.ts)。

## 5. 页面刷新或宿主重启，昨天的测试还在跑吗？

只刷新页面且宿主和拥有者仍然活跃时，客户端可重新查看本地注册表中的作业。拥有任务的 Agent 被释放时，本地后端会取消并等待它的作业，再清理相应记录。释放单个生产工具插件与释放拥有任务的 Agent 是不同的生命周期。[本地后端生命周期](../../evals/agents/deepseek-harness/packages/jobs/jobs-local/README.zh.md)

有明确归属的作业会尝试向所属 Session 记录 `job/registered` 和 `job/settled`。如果已经持久化，宿主重启后仍可审阅这些事件。进程内执行句柄、输出缓冲和未送达的通知无法靠它们恢复。只有注册而没有结算时，历史能证明当时登记过作业。要判断测试最终完成到哪里，还需查测试报告、外部执行器或其他已保存产物。[生命周期记录](../../evals/agents/deepseek-harness/packages/jobs/jobs-local/src/index.ts) · [会话恢复](session.md)

## 6. 从两个作业样例看，怎样判定处理正确？

- **上限真的阻止了第二条命令。** 上游人工编写的准入样例把名额设为 1。第一项占住名额，第二项原本会创建 `second-task-ran.txt`，却得到 `JOB_LIMIT_REACHED`。停止第一项后，样例还执行了 `test ! -e second-task-ran.txt`。文件确实未被创建，才是“拒绝发生在启动之前”的业务判据。[准入样例](../../evals/agents/deepseek-harness/snapshots/session/background-job-admission/session.v4.jsonl)
- **完成结果真的进入后续步骤。** 另一份人工编写的样例先启动等待信号的后台命令，第二步在前台放行。后台作业输出 `NOTICE_OUTPUT`，第三步出现来源为 `tool-jobs` 的用户角色消息，包含该输出和退出码 0。由此可以区分注册、结算和模型收到结果三个时刻。[完成通知样例](../../evals/agents/deepseek-harness/snapshots/session/background-job-notice/session.v4.jsonl)

personalAgent 如何在已有原轮等待的基础上支持原轮结束后的自动回报，见[后台作业执行、等待与跨轮回报设计](../optimization/to_verify/background-jobs.md)。
