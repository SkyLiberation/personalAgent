# 架构决策记录

按主题查找决策、适用边界和验证依据。编号沿用原记录。现行架构从[工程架构入口](../architecture/README.md)阅读。

## 会话、交付与用户交互

- [ADR 0014　自然语言入口调用既有领域能力](0014-goal-entry-application-capabilities.md)
- [ADR 0015　撤回无需求 baseline 的 Investigation Project](0015-withdraw-investigation-project.md)
- [ADR 0019　按模型决策步骤绑定反馈](0019-bind-feedback-to-decision-turn.md)
- [ADR 0042　保留原生模型工具会话](0042-native-model-tool-continuation.md)
- [ADR 0045　原生工具循环与模型响应恢复](0045-native-intent-loop-and-recorded-model-output.md)
- [ADR 0054　会话拥有轮次历史](0054-session-run-step-journal.md)
- [ADR 0055　统一 Conversation 答复提交](0055-unified-conversation-answer.md)
- [ADR 0064　可继续的子会话与后台结果](0064-continuable-agents-and-background-results.md)
- [ADR 0078　本地 Agent Team 共享任务板](0078-agent-teams.md)
- [ADR 0079　本地子会话的工具预设](0079-agent-tool-presets.md)
- [ADR 0066　可选的会话 Goal 与自动续轮](0066-session-goal.md)
- [ADR 0067　Web 会话输入收件箱](0067-web-session-input-inbox.md)
- [ADR 0069　原任务交付与调用历史来源](0069-task-outcome-evidence.md)
- [ADR 0071　会话活动与调用恢复边界](0071-session-activity.md)
- [ADR 0073　模型请求按物理尝试恢复](0073-model-request-recovery.md)
- [ADR 0085　受信任模块的装配与释放](0085-runtime-modules.md)
- [ADR 0086　能力持久事实与执行边界](0086-capability-records.md)
- [ADR 0087　用 Dishka、Pluggy 和 Pydantic 装配插件](0087-plugin-runtime.md)
- [ADR 0084　受约束的运行策略与会话投影](0084-event-runtime.md)
- [ADR 0082　按生产者划分事件域](0082-event-domains.md)
- [ADR 0081　会话事件读取和扩展组合](0081-session-events.md)
- [ADR 0080　会话生命周期投影与执行边界](0080-conversation-lifecycle.md)
- [ADR 0074　会话事件由 SQLite 写事务追加](0074-session-append-transaction.md)
- [ADR 0075　规划审阅与执行清单分别保存](0075-plan-mode-and-todo.md)
- [ADR 0077　会话问题、计划审阅与单次操作审批](0077-conversation-user-interactions.md)

## 身份、执行与工具

- [ADR 0083　工具装配与持久受理的职责](0083-tool-contributions.md)
- [ADR 0003　认证主体与执行关联](0003-principal-ownership-and-execution-association.md)
- [ADR 0004　持久化智能体提交与 Artifact 引用](0004-durable-agent-submission-and-artifact-reference.md)
- [ADR 0007　按部署能力选择结构化输出承载](0007-structured-output-transport-capability.md)
- [ADR 0034　策略审计绑定所属 Runtime](0034-runtime-policy-audit-isolation.md)
- [ADR 0043　模型工具直接声明业务参数](0043-direct-code-agent-tool-parameters.md)
- [ADR 0051　由组合根持有 MCP 客户端](0051-mcp-client-lifecycle.md)
- [ADR 0052　工具策略必须在派发前生效](0052-tool-policy-dispatch-gate.md)
- [ADR 0053　工作区变更由应用持有确认与回执](0053-workspace-change-approval.md)
- [ADR 0056　通过受控工作区执行 Bash](0056-bash-workspace.md)
- [ADR 0059　Web 实例以固定所有者鉴权](0059-web-owner-identity.md)
- [ADR 0060　冻结步骤工具绑定并按服务发布 MCP 目录](0060-tool-binding-and-mcp-source.md)
- [ADR 0072　会话模型选择与步骤绑定](0072-session-model-selection.md)
- [ADR 0076　按会话解析工作区授权](0076-session-workspace-sandbox.md)

## 资料、上下文与技能

- [ADR 0013　单次 Observation 的体积边界与原件重读](0013-bounded-observation-and-offloaded-read.md)
- [ADR 0024　按正文行坐标搜索和读取](0024-plain-source-tools-and-inline-citations.md)
- [ADR 0026　查询执行事实与来源证据分离](0026-separate-query-facts-from-cited-evidence.md)
- [ADR 0035　检索实验复用受治理执行与原始产物](0035-research-experiment-artifact-delivery.md)
- [ADR 0037　实验研究提交与完成](0037-experiment-submission-first-delivery.md)
- [ADR 0038　按用户授权提前接入历史压缩](0038-history-compaction-before-natural-pressure.md)
- [ADR 0044　模型以已公开的 Artifact ID 选择资源](0044-model-artifact-id-selection.md)
- [ADR 0057　Conversation 技能作用域](0057-conversation-skill-scope.md)
- [ADR 0058　从 Skill 回执定位并执行随包脚本](0058-skill-script-resources.md)
- [ADR 0061　删除应用内知识管理](0061-remove-local-knowledge-management.md)
- [ADR 0062　退役应用内 Research](0062-remove-research-tools.md)

## 观测与指标

- [ADR 0063　按模型步骤查询工具调用](0063-conversation-step-tool-observability.md)
- [ADR 0065　模型与工具运行指标](0065-conversation-runtime-metrics.md)
- [ADR 0068　Web 会话观察](0068-web-session-observation.md)
- [ADR 0070　会话观察读模型与证据来源](0070-observation-read-model.md)
