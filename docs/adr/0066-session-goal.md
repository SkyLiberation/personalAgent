# ADR 0066 可选的会话 Goal 与自动续轮

## 决定

普通问题从首步使用获准工具或直接返回 Markdown。主模型决定任务语义和完成时机。一次模型响应有工具调用时，循环处理调用并读取结果；没有调用且正文符合交付契约时，本 Turn 结束。检索实验继续验证已提交的执行证据、配置和产物。[正式交付入口](../../src/personal_agent/application/conversation/service.py) · [检索实验交付](../../src/personal_agent/application/conversation/research_delivery.py)

需要跨轮持续工作时，顶层 Web 会话提供 `get_goal`、`create_goal`、`update_goal`。用户命令与工具共用一个会话服务。认证主体与会话确定作用域，Goal ID 和 revision 确定本次修改的对象。阶段和已启动轮数持久保存。激活状态归运行中的进程，重新启动后用户可用 `/goal resume` 继续。[会话状态与契约](../../src/personal_agent/application/conversation/session_goal.py) · [SQLite 事务](../../src/personal_agent/infra/storage/sqlite_session_goal.py)

Web 宿主在当前 Turn 释放写入权后检查活跃目标。每次正式接纳都复查 Goal 版本，并将续轮号和新 Turn 在同一事务内登记。用户输入优先。批准待决或需要用户回复时先完成原 Turn 的交接；同源后台作业的结果按作业契约交给 Goal 续轮。Goal 续轮以系统来源进入历史，按会话和来源限制权限。CLI 和飞书使用普通单轮入口。[续轮宿主](../../src/personal_agent/orchestration/goal_host.py) · [后台回报](0064-continuable-agents-and-background-results.md) · [Web 接口](../api.md)

## Web 装配与评测选择

τ²-bench 的三题采集没有创建目标，但模型请求仍声明 Goal 工具。Web 固定开启 Goal，普通用户队列宿主也依赖这个开关启动。在没有后台 Bash 和子 Agent 的进程里，仅关闭现有参数会让普通输入停留在队列。DeepSeek Harness 的 `sdk-minimal` 保留主循环并省去 Goal 的整组装配，personalAgent 沿用同一原则。[真实请求归档](../../evals/τ²-bench/README.md#三道协作题的实测结果) · [Runtime 装配](../../src/personal_agent/orchestration/runtime.py)

| 需求 | 方案与验收 |
| --- | --- |
| GOAL-HOST-1 普通会话 | Web 入口负责启用会话宿主。普通用户排队、重试与计划接续由 `DeferredHost` 推进，与 Goal 装配解耦。禁用后台 Bash 和委派，在正式 HTTP 入口验证首次输入和同会话用户后续输入各自交付。 |
| GOAL-HOST-2 可选 Goal | Web 配置仅在启动时选择是否装配 Goal。开启时由同一 `SessionGoalService` 管理状态，工具和 HTTP 共用该服务，`GoalRoundHost` 继续通过既有会话写入仲裁入场。关闭时不构建 Goal 服务或续轮宿主，不注册工具、专用模型指引和 HTTP 路由。新会话的实发工具和系统消息证明关闭，读写 Goal 返回 404。 |
| GOAL-HOST-3 评测隔离 | 共用评测启动器默认关闭 Goal，验证 Goal 的评测显式开启。子进程归档实际装配值。τ²-bench 的实发工具检查拒绝 Goal 工具，原题和官方评分保持原契约。已有目标的数据不参与关闭臂验证。BrowseComp-Plus 的独立评分只从采集快照读取预算契约。 |

配置由 Web 设置拥有，生产 Web 默认开启。移除从 Web 入口传递的 `host_web_goals`，用 Web 会话宿主的实际入口和已解析的 Goal 配置分别装配两项职责。Goal HTTP 路由单独注册；通用请求保留现有能力投影及会话仲裁。局部改动不引入插件注册表或第二套循环。SQLite 仍负责 Goal 版本检查、轮数和 Turn 的原子提交。部署撤回使用原代码及独立数据目录。

先用已归档的 τ²-bench 实发请求复现多余工具。实现顺序为配置与 Web 宿主、可选路由、评测默认值与实发断言。验收复用现有金额核对 Goal 用例和两轮普通 Web 交付，两个独立新会话各一次。普通臂检查用户结果、无 Goal 工具和专用指引、无自动轮、Goal 读写 404。开启臂检查用户命令产生一次自动轮并交付净额 250、目标完成。每个 Turn 最多 6 个主模型步骤、100,000 tokens，每臂用户结果等待最多 120 秒。公开复验固定 τ²-bench 题 38 的 personalAgent 侧一次，沿用该数据集已登记额度和官方评分，单独核对无 Goal 装配。达到各自判据后停止，未覆盖的发布范围不纳入本次验证。

2026-12-06 定向验证使用正式 Web 和 MiniMax-M3.1-Flash。关闭时两轮分别交付净额 250、275，Goal 读写返回 404，2 次实发请求均无 Goal 工具和专用指引，合计 4,159 tokens。开启时用户命令触发一次自动轮，交付净额 250 并完成 Goal，合计 3 次请求、8,236 tokens。开启臂的采集检查曾误要求收尾步骤继续提供 Goal 工具，按专用收尾指令复核同一批原件，未补发模型。BrowseComp-Plus 从历史题 773 读回两端预算并核对一致，未重采或重评。[定向验证与实发原件](../../.tmp/goal-composition-20261206/audit.json) · [公开复验](../../evals/τ²-bench/README.md#无-goal-装配复验)

## 依据与替换

旧实现把建立 Goal、定义核验和回答核验接在每个用户轮次的主路径。Netflix 样本的首次模型请求只能提交目标补丁或报告状态。用户选择了可选长任务和主模型直接交付。采用 DeepSeek Harness 固定提交 `841f76d3` 的会话目标、三个工具和外层续轮驱动。本地继续使用受权工具、持久命令和专有业务的完成检查。原每轮目标规则、通用目标及回答语义判决和两个开关同时退役，使用新数据目录。[固定源码、历史请求与验收条件](../optimization/to_verify/analysis-goal-maintenance.md#同一会话的可选长任务-goal) · [被替换的目标决定](0048-conversation-goal-maintenance.md) · [原核验开关](0050-verification-feature-flags.md)

## 验收与撤回

分别验证普通交付、长任务自动续轮、暂停和恢复、会话隔离、轮数上限、重复唤醒和待决执行。真实模型的用户结果与持久化协议回放分别记录。若出现跨主体读取、重复开轮或越过用户暂停，停止对应部署并使用原版本及其独立数据目录。[判据](../optimization/to_verify/analysis-goal-maintenance.md#准入与验收) · [正式入口与离线验收结果](../optimization/to_verify/analysis-goal-maintenance.md#2026-12-02-验收结果)
