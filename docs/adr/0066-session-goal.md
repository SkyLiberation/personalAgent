# ADR 0066 可选的会话 Goal 与自动续轮

## 决定

普通问题从首步使用获准工具或直接返回 Markdown。主模型决定任务语义和完成时机。一次模型响应有工具调用时，循环处理调用并读取结果；没有调用且正文符合交付契约时，本 Turn 结束。检索实验继续验证已提交的执行证据、配置和产物。[正式交付入口](../../src/personal_agent/application/conversation/service.py) · [检索实验交付](../../src/personal_agent/application/conversation/research_delivery.py)

需要跨轮持续工作时，顶层 Web 会话提供 `get_goal`、`create_goal`、`update_goal`。用户命令与工具共用一个会话服务。认证主体与会话确定作用域，Goal ID 和 revision 确定本次修改的对象。阶段和已启动轮数持久保存。激活状态归运行中的进程，重新启动后用户可用 `/goal resume` 继续。[会话状态与契约](../../src/personal_agent/application/conversation/session_goal.py) · [SQLite 事务](../../src/personal_agent/infra/storage/sqlite_session_goal.py)

Web 宿主在当前 Turn 释放写入权后检查活跃目标。每次正式接纳都复查 Goal 版本，并将续轮号和新 Turn 在同一事务内登记。用户输入优先。批准待决或需要用户回复时先完成原 Turn 的交接；同源后台作业的结果按作业契约交给 Goal 续轮。Goal 续轮以系统来源进入历史，按会话和来源限制权限。CLI 和飞书使用普通单轮入口。[续轮宿主](../../src/personal_agent/orchestration/goal_host.py) · [后台回报](0064-continuable-agents-and-background-results.md) · [Web 接口](../api.md)

## 依据与替换

旧实现把建立 Goal、定义核验和回答核验接在每个用户轮次的主路径。Netflix 样本的首次模型请求只能提交目标补丁或报告状态。用户选择了可选长任务和主模型直接交付。采用 DeepSeek Harness 固定提交 `841f76d3` 的会话目标、三个工具和外层续轮驱动。本地继续使用受权工具、持久命令和专有业务的完成检查。原每轮目标规则、通用目标及回答语义判决和两个开关同时退役，使用新数据目录。[固定源码、历史请求与验收条件](../optimization/to_verify/analysis-goal-maintenance.md#同一会话的可选长任务-goal) · [被替换的目标决定](0048-conversation-goal-maintenance.md) · [原核验开关](0050-verification-feature-flags.md)

## 验收与撤回

分别验证普通交付、长任务自动续轮、暂停和恢复、会话隔离、轮数上限、重复唤醒和待决执行。真实模型的用户结果与持久化协议回放分别记录。若出现跨主体读取、重复开轮或越过用户暂停，停止对应部署并使用原版本及其独立数据目录。[判据](../optimization/to_verify/analysis-goal-maintenance.md#准入与验收) · [正式入口与离线验收结果](../optimization/to_verify/analysis-goal-maintenance.md#2026-12-02-验收结果)
