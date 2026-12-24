# ADR 0066 可选的会话 Goal 与自动续轮

## 决定

普通问题可以直接使用获准工具或提交答复。[ADR 0055](0055-unified-conversation-answer.md) 规定普通答复的交付方式。[ADR 0037](0037-experiment-submission-first-delivery.md) 单独规定检索实验的证据检查。

启用目标工具后，顶层 Web 会话提供 `get_goal`、`create_goal`、`update_goal`。用户命令与工具共用一个会话服务。认证主体与会话确定作用域，目标标识与修订号 确定本次修改的对象。阶段和已启动轮数持久保存。激活状态归运行中的进程，重新启动后用户可用 `/goal resume` 继续。[会话状态与契约](../../src/personal_agent/application/conversation/session_goal.py) · [会话目标事务](../../src/personal_agent/plugins/core/session_data/persisted/goal.py)

Web 宿主在当前 Turn 释放写入权后检查活跃目标。每次正式接纳都复查 Goal 版本，并将续轮号和新 Turn 在同一事务内登记。用户输入优先。批准待决或需要用户回复时先完成原 Turn 的交接；同源后台作业的结果按作业契约交给 Goal 续轮。Goal 续轮以系统来源进入历史，按会话和来源限制权限。CLI 和飞书使用普通单轮入口。[续轮宿主](../../src/personal_agent/orchestration/goal_host.py) · [后台回报](0064-continuable-agents-and-background-results.md) · [Web 接口](../api.md)

## Web 装配与评测选择

τ²-bench 的三题采集都没有创建目标，模型请求却仍声明 Goal 工具。旧 Web 宿主把普通队列推进与 Goal 绑在一起，关闭 Goal 会使没有后台作业和委派的实例无法处理排队输入。参考 DeepSeek Harness 的 `sdk-minimal`，将两者分开装配。[真实请求归档](../../evals/τ²-bench/README.md#三道协作题的实测结果) · [Runtime 装配](../../src/personal_agent/orchestration/runtime.py)

| 需求 | 决定与判据 |
| --- | --- |
| GOAL-HOST-1 普通会话 | 宿主独立推进用户队列。即使关闭 Goal、后台 Bash 和委派，首次输入和后续输入仍可交付。 |
| GOAL-HOST-2 可选 Goal | Web 启动时读取 `PERSONAL_AGENT_WEB_SESSION_GOAL`，默认开启。关闭时不装配 Goal 服务、续轮宿主和专用路由，读写返回 404。开启时由预设选择 `tool-goal`，用户命令插件 `command-goal` 依赖它。两者共用目标服务。 |
| GOAL-HOST-3 评测隔离 | 验证关闭状态时使用独立新会话，同时核对启动配置、实发工具和专用指引。验证开启状态时还须核对实际自动续轮与用户结果。 |

插件选择见[运行时插件](../env.md#运行时插件)，会话推进职责见 [ADR 0094](0094-core-runtime-plugins.md)。

2026-12-06 定向验证使用正式 Web 和 MiniMax-M3.1-Flash。关闭时两轮分别交付净额 250、275，Goal 读写返回 404，2 次实发请求均无 Goal 工具和专用指引，合计 4,159 tokens。开启时用户命令触发一次自动轮，交付净额 250 并完成 Goal，合计 3 次请求、8,236 tokens。开启臂的采集检查曾误要求收尾步骤继续提供 Goal 工具，按专用收尾指令复核同一批原件，未补发模型。BrowseComp-Plus 从历史题 773 读回两端预算并核对一致，未重采或重评。[定向验证与实发原件](../../.tmp/goal-composition-20261206/audit.json) · [公开复验](../../evals/τ²-bench/README.md#无-goal-装配复验)

## 依据与替换

旧实现把建立 Goal、定义核验和回答核验接在每个用户轮次的主路径。Netflix 样本的首次模型请求只能提交目标补丁或报告状态。用户选择了可选长任务和主模型直接交付。采用 DeepSeek Harness 固定提交 `841f76d3` 的会话目标、三个工具和外层续轮驱动。本地继续使用受权工具、持久命令和专有业务的完成检查。原每轮目标规则、通用目标及回答语义判决和两个开关同时退役，使用新数据目录。[固定源码、历史请求与验收条件](../optimization/to_verify/analysis-goal-maintenance.md#同一会话的可选长任务-goal)

## 验收与撤回

分别验证普通交付、长任务自动续轮、暂停和恢复、会话隔离、轮数上限、重复唤醒和待决执行。真实模型的用户结果与持久化协议回放分别记录。若出现跨主体读取、重复开轮或越过用户暂停，停止对应部署并使用原版本及其独立数据目录。[判据](../optimization/to_verify/analysis-goal-maintenance.md#准入与验收) · [正式入口与离线验收结果](../optimization/to_verify/analysis-goal-maintenance.md#2026-12-02-验收结果)
