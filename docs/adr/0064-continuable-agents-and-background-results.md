# ADR 0064 可继续的子会话与后台结果

子会话身份、跨轮续发和停止语义已由 [ADR 0122](0122-subagent-runtime.md) 更新。

## 背景

同步委派把父 Conversation 锁在远端轮询里。MS-Eval 的正式入口也缺少能独立写入两份成果的本地子会话。后台 Bash 还需要在原 HTTP 响应返回后交回结果。[基线、范围与验收](../optimization/to_verify/continuable-agents-and-background-results.md)

## 决定

本地子会话、每次激活和 Bash 作业各持有自己的执行状态。子激活在 PostgreSQL 领取与结算。后台 Bash 在独立 SQLite 保存冻结命令、派发、取消和版本化结果，由有限执行池推进。源库结算同时登记待投递版本，独立转发器向 Conversation Journal 重试交接。Journal 按作业、原任务和版本去重，在接收时结算 Bash 预留；自动通知随模型步骤登记领取，成功的 `job_output` 可在工具回执事务主动领取同一版本。

启用成员通信时，[运行中的协作消息](0078-agent-teams.md#运行中的协作消息)随目标轮次的下一步请求领取。空闲续派和新增输入授权进入子激活流程。

子激活先在 PostgreSQL 提交待接纳意图，再以原激活 ID 在 Journal [登记并发名额](0100-child-activation.md)。两步之间中断时，驱动器从已登记意图补齐接纳。只有接纳提交后才能领取执行。

已接纳的激活是子会话的委托输入。Conversation 在轮次上绑定其父任务和激活 ID，沿用父平台执行授权；只有 Web 用户输入需要绑定 Web 收件记录。每次重新领取相同激活均按原子会话及激活 ID 恢复轮次。

子级只读取明确授予的原件。部署登记可核实目标的写工具，Gateway 按子会话、当前激活及规范化文件路径检查唯一写者。后台 Bash 仅用于独立、可停止的原生 Linux 沙箱。两者均受根任务截止时间和已冻结的共享限制约束。累计额度取决于[预设资源策略](0088-budget-plugin.md)。父级交付仍由原 Conversation 的核验和完成路径决定。

## 取舍与撤回

本地子会话的前台 Bash 从原父任务取得已授权的沙箱，工作目录与父级共享，执行记录归实际调用的子轮。模型提出任务和命令；Runtime 核对父任务、当前激活、截止、额度、工具配置及沙箱策略。父级只读限制和逐文件唯一写者约束均不得通过通用 Shell 放宽。服务端 MCP 资源继续由对应服务执行。[Harness 子会话组合与权限继承](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/subagent/src/child-agent.ts)

验收用例取自 SwarmBench 子会话看不到 Bash 的历史实发请求。独立 Web 委托中，父会话准备沙箱文件，子会话用前台 Bash 处理并回传，核对父级所见文件及子级执行回执。另查父级未获 Bash 或限制执行时的拒绝。公开下载题现已按[子会话工具预设](0079-agent-tool-presets.md)隔离权限，主子会话均不开启 Bash。

普通 MCP 激活沿用父级身份、平台和当前执行限制，按获准的成员预设取得目录，子会话自行发现、调用和接收工具结果。文件唯一写者只适用于配置了共享工作区的部署。显式的子级只读名单可以进一步收紧范围。工具投影和 Gateway 派发共同消费同一激活授权，父级的资源引用与审批仍只对原作用域有效。[采用依据与验收](../optimization/to_verify/continuable-agents-and-background-results.md#5-安全上下文与成本)

原轮可借 `await_results` 让出执行权，随后在同一轮等待结束、收到结果或处理用户补充。普通 Web 用户轮也可以正常终答并让作业继续。Goal 与 Job 可同轮登记，同源 Goal 按可信定义轮取得作业的读取与回执领取权限。会话驱动依照可恢复的当前轮、队首用户请求、就绪结果和其他 Goal 的顺序推进。就绪结果优先交给可推进的同源 Goal，或按原任务授权、剩余额度和唤醒策略登记独立结果轮。领取事实始终写入原账本。来源任务已经撤回或超出当前权限时保留可核实回执。外部 A2A 提交不明时按原键查证，Bash 派发不明时按冻结命令对账。[作业设计与验收](../optimization/to_verify/background-jobs.md) · [子会话与原轮回送](../optimization/to_verify/continuable-agents-and-background-results.md)

版本使用新数据目录与数据库。撤回时恢复旧版本及其独立存储。
