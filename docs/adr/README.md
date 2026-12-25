# 架构决策记录

这里记录各项决定的背景、取舍和验证范围。查现行职责请从[工程架构](../architecture/README.md)进入，查部署选项见[环境配置](../env.md)。编号沿用原记录。后续决定只替换注明的范围，历史样本和插件数量仍属于原工作树。

[插件装配与运行职责](#插件装配与运行职责) · [身份、授权与审计](#身份授权与审计) · [会话、输入与交付](#会话输入与交付) · [模型请求、历史与恢复](#模型请求历史与恢复) · [工具、工作区与执行记录](#工具工作区与执行记录) · [委派、后台作业与团队](#委派后台作业与团队) · [资料、技能与检索实验](#资料技能与检索实验) · [观测、事件与同步扩展](#观测事件与同步扩展) · [已撤回或退役的能力](#已撤回或退役的能力)

## 插件装配与运行职责

- [ADR 0085　受信任模块的装配与释放](0085-runtime-modules.md)。手工安装器由 0087 替换
- [ADR 0087　用 Dishka、Pluggy 和 Pydantic 装配插件](0087-plugin-runtime.md)
- [ADR 0088　按预设选择累计预算](0088-budget-plugin.md)
- [ADR 0090　本地 Agent 的注册与生命周期](0090-agent-plugin.md)。驱动工厂见 0091
- [ADR 0091　主会话和子会话共用执行循环](0091-agent-loop-plugin.md)。工具批次见 0093，会话推进见 0094
- [ADR 0093　按预设装配工具目录和执行批次](0093-tools-plugin.md)。注册表和策略见 0097
- [ADR 0094　分开装配模型、提示和会话服务](0094-core-runtime-plugins.md)。模型调用见 0095，失败处理见 0096
- [ADR 0095　准备模型调用并按实际派发检查容量](0095-llm-runtime.md)
- [ADR 0096　独立装配模型提供方与失败处理器](0096-llm-plugins.md)
- [ADR 0097　工具注册表、执行策略与作用域](0097-tool-runtime.md)
- [ADR 0098　按模型流的有效进展判断超时](0098-model-stream-idle.md)
- [ADR 0099　会话数据读写和活跃会话管理](0099-session-services.md)
- [ADR 0100　子会话按并发名额接纳，父子独立计量](0100-child-activation.md)
- [ADR 0101　主、子驱动按各自预设绑定历史压缩](0101-agent-context.md)
- [ADR 0102　按会话提交注册和重建投影](0102-session-projections.md)
- [ADR 0103　会话修订服务与存储后端分离](0103-session-data.md)
- [ADR 0104　活跃会话与循环调度分离](0104-session-store.md)
- [ADR 0105　系统提示插件独立装配](0105-system-prompt.md)
- [ADR 0106　Agent 工厂与激活生命周期](0106-agent-lifecycle.md)
- [ADR 0107　循环插件统一管理唤醒和步骤准备](0107-agent-loop.md)
- [ADR 0108　工具插件管理会话绑定和步骤声明](0108-tool-steps.md)
- [ADR 0109　模型目录、调用准备与驱动绑定](0109-llm-bindings.md)
- [ADR 0110　会话记录扩展和存储插件](0110-session-events.md)
- [ADR 0111　插件投影、变化订阅与增量恢复](0111-projection-recovery.md)
- [ADR 0112　活跃会话的发布、刷新和释放](0112-session-lifecycle.md)
- [ADR 0113　具名提示区块与步骤恢复](0113-prompt-assembly.md)
- [ADR 0114　按会话登记 Agent，按激活投递事件](0114-agent-identity.md)
- [ADR 0115　统一会话驱动与步骤准入](0115-loop-scheduling.md)
- [ADR 0116　工具预设、按名解析和派发绑定](0116-tool-dispatch.md)
- [ADR 0117　统一模型生成与单次传输](0117-llm-generation.md)
- [ADR 0118　会话提交格式与业务事务](0118-session-transactions.md)
- [ADR 0119　MCP 客户端插件与模型回执](0119-mcp-client.md)
- [ADR 0120　工具声明与系统指令分工](0120-tool-declarations.md)
- [ADR 0121　业务插件拥有会话投影](0121-projection-owners.md)
- [ADR 0122　子会话的身份、调度与控制](0122-subagent-runtime.md)
- [ADR 0123　会话的模型消息视图](0123-session-surface.md)
- [ADR 0124　会话入口与主会话身份](0124-session-controller.md)

## 身份、授权与审计

- [ADR 0003　认证主体与执行关联](0003-principal-ownership-and-execution-association.md)
- [ADR 0034　策略审计绑定所属 Runtime](0034-runtime-policy-audit-isolation.md)
- [ADR 0052　工具策略必须在派发前生效](0052-tool-policy-dispatch-gate.md)。单次操作审批见 0077
- [ADR 0059　Web 实例以固定所有者鉴权](0059-web-owner-identity.md)

## 会话、输入与交付

- [ADR 0014　自然语言入口调用既有领域能力](0014-goal-entry-application-capabilities.md)
- [ADR 0019　按模型决策步骤绑定反馈](0019-bind-feedback-to-decision-turn.md)
- [ADR 0054　会话拥有轮次历史](0054-session-run-step-journal.md)
- [ADR 0055　统一 Conversation 答复提交](0055-unified-conversation-answer.md)。澄清改为原轮交互，见 0077
- [ADR 0066　可选的会话 Goal 与自动续轮](0066-session-goal.md)
- [ADR 0067　Web 会话输入收件箱](0067-web-session-input-inbox.md)
- [ADR 0069　原任务交付与调用历史来源](0069-task-outcome-evidence.md)
- [ADR 0074　会话事件由 SQLite 写事务追加](0074-session-append-transaction.md)
- [ADR 0075　规划审阅与执行清单分别保存](0075-plan-mode-and-todo.md)
- [ADR 0077　会话问题、计划审阅与单次操作审批](0077-conversation-user-interactions.md)

## 模型请求、历史与恢复

- [ADR 0007　按部署能力选择结构化输出承载](0007-structured-output-transport-capability.md)
- [ADR 0038　按用户授权提前接入历史压缩](0038-history-compaction-before-natural-pressure.md)
- [ADR 0042　保留原生模型工具会话](0042-native-model-tool-continuation.md)
- [ADR 0043　模型工具直接声明业务参数](0043-direct-code-agent-tool-parameters.md)
- [ADR 0045　原生工具循环与模型响应恢复](0045-native-intent-loop-and-recorded-model-output.md)
- [ADR 0072　会话模型选择与步骤绑定](0072-session-model-selection.md)
- [ADR 0073　模型请求按物理尝试恢复](0073-model-request-recovery.md)。重试决策见 0096

## 工具、工作区与执行记录

- [ADR 0125　程序化工具调用与大结果保存](0125-ptc.md)
- [ADR 0126　工具审批插件](0126-user-approval.md)

- [ADR 0051　由组合根持有 MCP 客户端](0051-mcp-client-lifecycle.md)。目录刷新与断线恢复见 0060
- [ADR 0053　工作区变更由应用持有确认与回执](0053-workspace-change-approval.md)
- [ADR 0056　通过受控工作区执行 Bash](0056-bash-workspace.md)
- [ADR 0060　冻结步骤工具绑定并按服务发布 MCP 目录](0060-tool-binding-and-mcp-source.md)
- [ADR 0076　按会话解析工作区授权](0076-session-workspace-sandbox.md)
- [ADR 0083　工具装配与持久受理的职责](0083-tool-contributions.md)
- [ADR 0086　能力持久事实与执行边界](0086-capability-records.md)

## 委派、后台作业与团队

- [ADR 0004　持久化智能体提交与 Artifact 引用](0004-durable-agent-submission-and-artifact-reference.md)
- [ADR 0064　可继续的子会话与后台结果](0064-continuable-agents-and-background-results.md)
- [ADR 0078　本地 Agent Team 共享任务板](0078-agent-teams.md)
- [ADR 0079　本地子会话的工具预设](0079-agent-tool-presets.md)。动态角色见 0089，授权读取见 0092
- [ADR 0089　按任务限定子会话的角色与工具](0089-dynamic-role.md)
- [ADR 0092　按步骤捕获子会话工具范围](0092-child-tool-access.md)

## 资料、技能与检索实验

- [ADR 0013　单次 Observation 的体积边界与原件重读](0013-bounded-observation-and-offloaded-read.md)。原文保存条件见 0097
- [ADR 0024　按正文行坐标搜索和读取](0024-plain-source-tools-and-inline-citations.md)
- [ADR 0026　查询执行事实与来源证据分离](0026-separate-query-facts-from-cited-evidence.md)
- [ADR 0035　检索实验复用受治理执行与原始产物](0035-research-experiment-artifact-delivery.md)。交付范围见 0037
- [ADR 0037　实验研究提交与完成](0037-experiment-submission-first-delivery.md)
- [ADR 0044　模型以已公开的 Artifact ID 选择资源](0044-model-artifact-id-selection.md)
- [ADR 0057　Conversation 技能作用域](0057-conversation-skill-scope.md)
- [ADR 0058　从 Skill 回执定位并执行随包脚本](0058-skill-script-resources.md)

## 观测、事件与同步扩展

- [ADR 0063　按模型步骤查询工具调用](0063-conversation-step-tool-observability.md)
- [ADR 0065　模型与工具运行指标](0065-conversation-runtime-metrics.md)
- [ADR 0068　Web 会话观察](0068-web-session-observation.md)
- [ADR 0070　会话观察读模型与证据来源](0070-observation-read-model.md)
- [ADR 0071　会话活动与调用恢复边界](0071-session-activity.md)
- [ADR 0080　会话生命周期投影与执行边界](0080-conversation-lifecycle.md)
- [ADR 0081　会话事件读取和扩展组合](0081-session-events.md)
- [ADR 0082　按生产者划分事件域](0082-event-domains.md)
- [ADR 0084　受约束的运行策略与会话投影](0084-event-runtime.md)

## 已撤回或退役的能力

- [ADR 0015　撤回独立调查项目 Investigation Project](0015-withdraw-investigation-project.md)
- [ADR 0061　删除应用内知识管理](0061-remove-local-knowledge-management.md)
- [ADR 0062　退役应用内 Research](0062-remove-research-tools.md)

内置企业知识检索的[退役决定](0087-plugin-runtime.md#2026-12-15-退役内置企业知识检索)记录在插件装配历程中。
