# 代码地图与依赖

> 本页按工作树中的调用方和装配点定位修改范围。系统信息流见[当前核心架构](core-architecture-current-state.md)，架构约束见 [ARC](../devSpec/architecture-ownership.md)。

## 1. 逻辑角色与实际包

架构角色按事实与责任划分，Python 包按当前代码布局解释。一个角色可能由多个包协作实现，目录名称不证明已经满足全部分层规则。

下表路径均相对 [`src/personal_agent/`](../../src/personal_agent/)。

| 包 | 当前实现与阅读入口 | 修改时的边界 |
| --- | --- | --- |
| `adapters` | [CLI](../../src/personal_agent/adapters/cli/main.py)、[Web](../../src/personal_agent/adapters/web/api.py)、[飞书](../../src/personal_agent/adapters/feishu/service.py) | 传输、认证、输入转换；业务动作复用 Application 入口 |
| `orchestration` | [AgentService](../../src/personal_agent/orchestration/service.py)、[AgentRuntime](../../src/personal_agent/orchestration/runtime.py) | 外观、依赖装配和现有协调逻辑；新增独立业务规则归业务模块 |
| `application` | [Conversation](../../src/personal_agent/application/conversation/service.py)、[Artifact](../../src/personal_agent/application/artifacts/service.py) 等 | 用例、领域语义与结果契约；详细功能定位见下表 |
| `domain` | [`__init__.py`](../../src/personal_agent/domain/__init__.py) 仅含包声明 | 目前没有独立领域实现；不能为补齐图形新增空壳模型或复制业务事实 |
| `capabilities` | [运行时能力清单](../../src/personal_agent/capabilities/inventory.py)、[模型准入](../../src/personal_agent/capabilities/model_resolution.py)、[contracts](../../src/personal_agent/capabilities/contracts/) | 跨业务协议、模型调用准入与只读能力清单投影；业务能力语义归 Application |
| `execution` | [journal](../../src/personal_agent/execution/contracts/journal.py) | 只剩执行日志契约，当前没有调用方；不是一个独立通用执行引擎 |
| `runtime` | [运行管理原语](../../src/personal_agent/runtime/run_manager.py) | 运行与租约技术协议 |
| `governance` | [`ToolExecutor`](../../src/personal_agent/governance/registry.py)、[`ToolGateway`](../../src/personal_agent/governance/gateway.py)、[PolicyEngine](../../src/personal_agent/governance/policy/engine.py) | 工具执行准入、授权决定消费、限流与审计 |
| `tools` | [业务工具工厂及外部工具](../../src/personal_agent/tools/) | 工具定义和执行适配，复用业务用例及受治理网关 |
| `agents` | [AgentGateway](../../src/personal_agent/agents/gateway.py)、[GPT Researcher Adapter](../../src/personal_agent/agents/gpt_researcher_a2a.py) | 委派、submission、子运行状态及服务方协议；父级仍拥有目标验收 |
| `infra` | [模型工厂](../../src/personal_agent/infra/structured_model.py)、[响应解析](../../src/personal_agent/infra/model_response.py)、[存储实现](../../src/personal_agent/infra/storage/) | SDK、网络、数据库和外部协议适配；通过现行 Port 交回结果 |
| `kernel` | [contracts](../../src/personal_agent/kernel/contracts/)、[共享模型](../../src/personal_agent/kernel/models.py)、[Prompt 注册](../../src/personal_agent/kernel/prompt_registry.py)、[配置](../../src/personal_agent/kernel/config.py) | 现有共享契约与基础设施辅助；禁止因底层可被导入就堆入新的业务规则 |

领域事实由其业务入口维护。会话状态归 Conversation，文件原件归 Artifact。已有事实在其现行入口修改；需要迁移位置时迁移全部消费者并删除原定义，遵守 [ARC 唯一契约](../devSpec/architecture-ownership.md#11-同一职责采用唯一契约)。

## 2. 从功能进入代码

本地子会话的[工具预设](../adr/0079-agent-tool-presets.md)由 [DeferredWorkConfig](../../src/personal_agent/kernel/config_models.py) 选择。[委派服务](../../src/personal_agent/application/delegation.py)在首次受理时写入会话绑定，续发和领取时核对。[控制装配](../../src/personal_agent/orchestration/conversation_controls.py)按绑定装配 [SessionTools](../../src/personal_agent/application/conversation/session_tools.py)，统一生成本步能力、声明和指引，检查派发范围。[执行授权](../../src/personal_agent/orchestration/deferred_tool_access.py)独立核对会话身份、租约与资源范围。

团队协作从[任务板、成员查询与等待](../../src/personal_agent/application/conversation/team_tools.py)和[委派工具](../../src/personal_agent/application/conversation/deferred_controls.py)进入。[团队消息](../../src/personal_agent/application/conversation/team_messaging.py)按父任务限定收件人，运行中交给[会话收件箱](../../src/personal_agent/infra/storage/sqlite_context_inbox.py)，空闲时由委派服务受理新激活。[会话日志](../../src/personal_agent/infra/storage/sqlite_conversation_journal.py)订阅提交信号，并按下一步可领取的消息、完成回执和用户补充判断是否唤醒。[任务板](../../src/personal_agent/application/team_board.py)拥有依赖、认领和修订规则，[SQLite 账本](../../src/personal_agent/infra/storage/sqlite_team_tasks.py)以事务提交任务修订。成员身份和派发许可在[本地子会话授权](../../src/personal_agent/orchestration/deferred_tool_access.py)绑定。

| 修改目标 | 主要入口与直接协作者 | 详细契约 |
| --- | --- | --- |
| 对话决策、执行与交付 | [入口](../../src/personal_agent/application/conversation/service.py)、[主循环](../../src/personal_agent/application/conversation/turn_loop.py)、[模型决策](../../src/personal_agent/application/conversation/model_decision.py)、[工具批次](../../src/personal_agent/application/conversation/tool_batch.py)、[步骤提交](../../src/personal_agent/application/conversation/step_settlement.py)、[交付](../../src/personal_agent/application/conversation/final_delivery.py) | [职责与依赖](core-architecture-current-state.md#31-会话主循环的职责) · [运行链](../topics/runtime.md) |
| Capability 事件 | [调用与状态](../../src/personal_agent/capabilities/events.py)、[执行策略](../../src/personal_agent/governance/tool_pipeline.py)、[网关](../../src/personal_agent/governance/gateway.py)、[模型](../../src/personal_agent/application/conversation/model_calls.py)、[文件](../../src/personal_agent/application/workspace/files.py) | [即时通知](hooks.md#agent-与-capability-的即时通知) |
| Session 事件与顺序 | [事件模型和投影](../../src/personal_agent/application/conversation/session_events.py)、[有效步骤](../../src/personal_agent/application/conversation/models.py)、[工具配对](../../src/personal_agent/application/conversation/model_history.py)、[终态判定](../../src/personal_agent/application/conversation/observation/activity.py) | [事件契约](hooks.md#轮次事件的当前归属) |
| 已提交事件的独立读取 | [`LifecycleSource` 和 `LifecycleReader`](../../src/personal_agent/application/conversation/observation/lifecycle_reader.py)、[SQLite 实现](../../src/personal_agent/infra/storage/sqlite_session_observation.py)、[Runtime 装配](../../src/personal_agent/orchestration/runtime.py)、[评测轮询](../../evals/session_observers.py) | [读取与恢复](hooks.md#观察读取与恢复) |
| Agent 事件、同步扩展与模型反馈 | [扩展绑定](../../src/personal_agent/application/conversation/agent_events.py)、[决策准备](../../src/personal_agent/application/conversation/turn_loop.py)、[历史投影](../../src/personal_agent/application/conversation/model_history.py)、[交付前检查](../../src/personal_agent/application/conversation/final_delivery.py) | [同步调用时机](hooks.md#决策准备与终答前检查) |
| 评测扩展装配 | [三域时间线](../../evals/event_timeline.py)、[订阅管理](../../src/personal_agent/kernel/subscriptions.py)、[启动器](../../evals/conversation_http.py)、[独立采集](../../evals/data_analysis_verifier.py)、[闭环反馈](../../evals/data_analysis_loop_hook.py)、[终答前补发](../../evals/DynaRev/browser.py) | [工厂和归档](hooks.md#评测-hook-接入) |
| 对话历史、Turn 与 Step | [ConversationService.respond](../../src/personal_agent/application/conversation/service.py)、[InteractionTrace 与 ModelDecisionRecord](../../src/personal_agent/application/conversation/models.py)、[SqliteInteractionJournal](../../src/personal_agent/infra/storage/sqlite_conversation_journal.py)、[原生历史](../../src/personal_agent/application/conversation/model_history.py) | `ConversationProvider` 注入 Journal。`exclusive_session()` 和 `last_turn()` 接收认证主体与 `session_id`。`InteractionTrace` 保存 `turn_id`，轮次引用冻结前驱修订。原生历史按 Step 关联决策和结果。身份和恢复边界见[生命周期 Spec](../optimization/to_verify/conversation-loop-boundaries.md#320-sessionturn-与-step-生命周期) |
| 会话输入与收件箱 | [Web 路由](../../src/personal_agent/adapters/web/routes/conversation.py)、[输入契约](../../src/personal_agent/application/conversation/session_inbox.py)、[SQLite 收件箱](../../src/personal_agent/infra/storage/sqlite_session_inbox.py)、[宿主仲裁](../../src/personal_agent/orchestration/session_drive.py) | 同轮补充绑定目标轮次，领取时登记所接续的步骤。后续任务排队开启新轮。[ADR 0067](../adr/0067-web-session-input-inbox.md) |
| Web 会话观察与 SSE | [读取用例](../../src/personal_agent/application/conversation/observation/session_observation.py)、[共享消息投影](../../src/personal_agent/application/conversation/observation/visible_messages.py)、[SQLite 会话索引](../../src/personal_agent/infra/storage/sqlite_session_observation.py)、[Web 路由](../../src/personal_agent/adapters/web/routes/conversation.py) | 按签名游标读取 `snapshot` 和 `changes`。[SSE 协议](../api.md#sse-响应)。会话空闲等待在同一读事务检查输入、负责人和成员结果。消息保留首次可见位置。[会话等待](../adr/0068-web-session-observation.md#会话空闲等待) · [ADR 0070](../adr/0070-observation-read-model.md) |
| 会话变更追加 | [SQLite 事务与批次](../../src/personal_agent/infra/storage/sqlite_session_observation.py)、[Turn Journal](../../src/personal_agent/infra/storage/sqlite_conversation_journal.py)、[Goal Store](../../src/personal_agent/infra/storage/sqlite_session_goal.py) | 业务入口追加有序引用。统一事务原子写入同一会话的批次和索引，提交后释放终态轮次的决策位置并唤醒会话订阅者。[ADR 0074](../adr/0074-session-append-transaction.md) |
| 运行中的会话活动 | [活动投影](../../src/personal_agent/application/conversation/observation/activity.py)、[会话变更选择](../../src/personal_agent/application/conversation/observation/turn_updates.py)、[模型调用登记](../../src/personal_agent/application/conversation/model_invocations.py) | 从既有尝试和已接手工具生成活动。SQLite 原事务发布来源修订，恢复由业务记录和专门的派发保护决定。[ADR 0071](../adr/0071-session-activity.md) |
| 会话选择主模型 | [会话用例](../../src/personal_agent/application/conversation/session_model.py)、[路由目录](../../src/personal_agent/infra/session_model_catalog.py)、[Web 路由](../../src/personal_agent/adapters/web/routes/session_models.py) | 选择在 SQLite 提交，Step 在首次测算前锁定。每次物理派发从不可变注册版本获取设置并检查实际目的地。[ADR 0072](../adr/0072-session-model-selection.md) |
| 原任务交付查询 | [任务读取用例](../../src/personal_agent/application/conversation/observation/task_outcome.py)、[SQLite 派生索引](../../src/personal_agent/infra/storage/sqlite_task_outcome.py) | 从原任务绑定读取固定水位的补充、作业回执与轮次交付，复用会话消息条目。[ADR 0069](../adr/0069-task-outcome-evidence.md) |
| 冻结调用历史 | [历史折叠](../../src/personal_agent/application/conversation/history_fold.py)、[调用登记](../../src/personal_agent/application/conversation/model_invocations.py)、[请求区块来源](../../src/personal_agent/application/conversation/observation/frozen_request.py)、[历史诊断](../../src/personal_agent/application/conversation/observation/invocation_history.py) | 以 Journal 的显式替换折叠主模型历史。步骤查询和授权下钻复用冻结请求的区块解释。[ADR 0070](../adr/0070-observation-read-model.md) |
| 对话预算治理 | [ConversationBudget](../../src/personal_agent/application/conversation/budget.py)，由 CoreProvider 装配 | 根据轮次记录汇总用量和未决预留，判断新动作能否继续并分配批次额度 |
| 子会话与后台回送 | [子会话](../../src/personal_agent/application/delegation.py)、[延迟工作授权](../../src/personal_agent/application/conversation/deferred_authorization.py)、[子会话额度](../../src/personal_agent/application/conversation/child_budget.py)、[Bash 作业](../../src/personal_agent/application/bash_execution/background.py)、[结果收件和领取](../../src/personal_agent/application/conversation/deferred_journal.py)、[会话仲裁](../../src/personal_agent/orchestration/session_drive.py) | 授权与额度从已提交轮次事实和入口策略决定父轮是否开放、谁能操作作业，以及子会话的预留与结算。源库保存回执。Journal 结算预留，在原账本登记原轮、同源 Goal 或独立结果轮的实际领取。[ADR 0064](../adr/0064-continuable-agents-and-background-results.md) |
| 答复候选与交付 | [回答内容](../../src/personal_agent/application/conversation/answer_results.py)、[交付检查](../../src/personal_agent/application/conversation/final_delivery.py)、[提交守卫](../../src/personal_agent/application/conversation/journal.py) | 普通正文形成 `FinalMessage` 候选。新补充可以阻止终答提交。[主循环](core-architecture-current-state.md#31-会话主循环的职责) |
| 原生消息及动作模型接口 | [model_actions.py](../../src/personal_agent/application/conversation/model_actions.py)、[answer_results.py](../../src/personal_agent/application/conversation/answer_results.py)、[ModelActionDefinition](../../src/personal_agent/capabilities/contracts/model.py) | 工具调用优先于同一响应中的正文。无效调用不能改作正文交付。见 [ADR 0045](../adr/0045-native-intent-loop-and-recorded-model-output.md) |
| 会话控制工具 | [步骤绑定](../../src/personal_agent/application/conversation/tool_step.py)、[本地控制](../../src/personal_agent/application/conversation/control_tools.py)、[Plan Mode](../../src/personal_agent/application/conversation/plan_mode.py)、[Todo](../../src/personal_agent/application/conversation/todo.py)、[控制装配](../../src/personal_agent/orchestration/conversation_controls.py) | Plan 保存原文及审批状态，Todo 保存任务进度。[问题记录](../../src/personal_agent/application/conversation/user_questions.py)保存原调用与答复，[用户交互投影](../../src/personal_agent/application/conversation/interaction_views.py)向 Web 暴露具名请求。主循环落实逐调用准入和批后交还。[审阅与进度协议](../adr/0075-plan-mode-and-todo.md) |
| 原生工具历史续接 | [model_history.py](../../src/personal_agent/application/conversation/model_history.py)、[回执投影](../../src/personal_agent/application/conversation/interaction_projection.py)、[模型调用记录](../../src/personal_agent/application/conversation/model_invocations.py) | 模型调用记录提供原响应，结果从可见事实派生。独立分析按原问答匹配历史运行，由请求位置在原轮次恢复完整交换，当前轮仍末尾续接。[ADR 0042](../adr/0042-native-model-tool-continuation.md) |
| 可选会话 Goal | [会话服务](../../src/personal_agent/application/conversation/session_goal.py)、[三个原生工具](../../src/personal_agent/application/conversation/session_goal_tools.py)、[SQLite](../../src/personal_agent/infra/storage/sqlite_session_goal.py)、[常驻宿主](../../src/personal_agent/orchestration/goal_host.py) | 用户命令与模型工具共用服务，外层宿主领取新 Turn。见 [ADR 0066](../adr/0066-session-goal.md)。 |
| Context 与来源读取 | Conversation 内的 [决策请求构造](../../src/personal_agent/application/conversation/decision_request.py)、[Context 物化](../../src/personal_agent/application/conversation/context_materialization.py)、[来源读取](../../src/personal_agent/application/conversation/source_reading.py)、[回执投影](../../src/personal_agent/application/conversation/interaction_projection.py) | 决策请求构造从已提交轮次事实生成模型请求、动作声明、Prompt 与上下文组成。[Context Engineering](../topics/context-engineering.md) |
| 会话历史及授权 | [任务历史](../../src/personal_agent/application/conversation/analysis_tasks.py)、[资源投影](../../src/personal_agent/application/conversation/resource_projection.py) | 工具从首步按权限开放。任务盘沿已冻结前驱、会话及当前输入授权恢复。 |
| 模型请求 Hook 与历史读取 | [请求 Hook](../../src/personal_agent/application/conversation/request_hooks.py)、[历史读取](../../src/personal_agent/application/conversation/model_history.py)，由 [ConversationProvider](../../src/personal_agent/orchestration/providers.py) 装配[压缩插件](../../src/personal_agent/application/conversation/history_compaction.py) | Agent 按序分发准备和窗口恢复请求。Journal 保留事实、检查点与用量，Artifact 保留原件。[接入边界](hooks.md#模型请求准备与历史压缩) · [历史压力证据](../adr/0038-history-compaction-before-natural-pressure.md#2026-10-25-longds补充证据) |
| 网页搜索和正文读取 | [供应商选择](../../src/personal_agent/orchestration/web.py)、[搜索与读取端口](../../src/personal_agent/application/capture/ports.py)、[网络实现](../../src/personal_agent/infra/web/)、[CaptureService](../../src/personal_agent/application/capture/service.py) | 组合根按部署注入搜索及正文提供方。网页工具返回实际提取正文。长结果由会话文件流程保存并供按权续读。[网页来源正文保留与重读](../topics/context-engineering.md#网页来源正文保留与重读) |
| 工具与委派接入 | [ToolExecutor](../../src/personal_agent/governance/registry.py)、[ToolGateway](../../src/personal_agent/governance/gateway.py)、[AgentGateway](../../src/personal_agent/agents/gateway.py)、[Conversation Port](../../src/personal_agent/application/conversation/ports.py) | [工具专题](../topics/tools.md)、[A2A 链路](../workflow/gpt-researcher-a2a-workflow.md) |
| MCP 发现、映射与关闭 | [MCP 来源](../../src/personal_agent/orchestration/mcp_bindings.py)、[单工具转换](../../src/personal_agent/tools/mcp.py)、[客户端](../../src/personal_agent/infra/mcp.py)、[按需加载](../../src/personal_agent/application/conversation/mcp_loading.py) | [步骤绑定和目录生命周期 ADR](../adr/0060-tool-binding-and-mcp-source.md) |
| 技能发现与加载 | [技能包读取](../../src/personal_agent/infra/skill_files.py)、[作用域选择](../../src/personal_agent/application/conversation/skills.py)、[按名加载](../../src/personal_agent/tools/load_skill.py) | 文件适配器在装配时确定技能来源和包路径。请求构造的能力筛选与 Step Context 共用目录投影；治理工具在受信作用域按名选包，获准脚本按选中来源准备。Journal 记录带身份的加载结果，Artifact 保存确切字节，Bash 从当前任务的成功回执冻结只读输入。[技能契约](../context/skill.md) |
| 单次工具审批与续跑 | [普通 MCP 命令](../../src/personal_agent/application/conversation/mcp_approvals.py)、[Conversation 工作区用例](../../src/personal_agent/application/conversation/workspace_changes.py)、[部署装配](../../src/personal_agent/orchestration/workspace_changes.py) | [工作区授权 ADR](../adr/0053-workspace-change-approval.md) |
| 工具准入与轮次执行记录 | [步骤组装](../../src/personal_agent/application/conversation/tool_step.py)、[文件来源](../../src/personal_agent/application/conversation/file_tools.py)、[持久策略索引](../../src/personal_agent/application/conversation/durable_tools.py)、[各工具策略](../../src/personal_agent/application/conversation/tools/)、[工具准入](../../src/personal_agent/application/conversation/tool_admission.py)、[结果预算](../../src/personal_agent/application/conversation/tool_results.py) | [装配入口](../../src/personal_agent/orchestration/conversation_tools.py)一起登记定义和专属行为。准入检验冻结绑定和当前约束，各策略在同一事务冻结所需输入。[装配决定](../adr/0083-tool-contributions.md)规定父子会话共用的边界。[持久请求](../../src/personal_agent/application/conversation/records/)按操作保存命令、执行和回执。[Artifact](../../src/personal_agent/application/conversation/artifact_records.py)、[Bash](../../src/personal_agent/application/conversation/bash_records.py)、[工作区](../../src/personal_agent/application/conversation/workspace_records.py)、[实验](../../src/personal_agent/application/conversation/experiment_records.py)及 [MCP 派发](../../src/personal_agent/application/conversation/mcp_records.py)沿各自写入口提交到同一轮次。[会话职责决定](../adr/0054-session-run-step-journal.md#存储启用与验收) |
| 检索实验与候选程序执行 | [实验用例](../../src/personal_agent/application/retrieval_experiment/service.py)、[外层 Docker](../../src/personal_agent/infra/retrieval_experiment/backend.py)、[唯一引擎](../../src/personal_agent/infra/retrieval_experiment/controller.py) | Runtime 按显式许可部署注册一个受治理工具，并注入检索实验执行记录接口。模型选择实验及程序，代码拥有评分、冻结及终态。[研究 Spec](../optimization/to_verify/knowledge-decision-delivery.md) |
| 会话沙箱与任务盘 | [策略及端口](../../src/personal_agent/application/workspace/sandbox.py)、[会话存储](../../src/personal_agent/infra/storage/sqlite_session_sandbox.py)、[部署与执行锁](../../src/personal_agent/orchestration/workspace_sandbox.py)、[物理目录](../../src/personal_agent/infra/workspace/directories.py) | 会话保存选择和修订，工作区根据受信绑定解析目录权限。实际派发与模式变更共用执行锁。任务盘正常重启后保留，明确关闭时释放。[会话沙箱 ADR](../adr/0076-session-workspace-sandbox.md) |
| 工作区文件读写 | [文件服务](../../src/personal_agent/application/workspace/files.py)、[Conversation 文件分支](../../src/personal_agent/application/conversation/workspace_file_tools.py)、[本地适配器](../../src/personal_agent/infra/workspace/files.py) | 直接读片段和记录观察版本。精确编辑在执行锁内复核授权和版本，按持久工具写入口保存回执。文件操作独立于 Bash。 |
| Bash 命令执行 | [装配与后台作业](../../src/personal_agent/orchestration/bash_execution.py)、[会话释放](../../src/personal_agent/application/bash_execution/lifecycle.py)、[输入投影](../../src/personal_agent/application/conversation/resource_projection.py)、[执行协调](../../src/personal_agent/application/bash_execution/service.py)、[只读输入物化](../../src/personal_agent/infra/bash_execution/inputs.py)、[命令执行与恢复](../../src/personal_agent/infra/bash_execution/backend.py) | 准入冻结输入和策略，[执行端口](../../src/personal_agent/application/bash_execution/ports.py)只收取冻结命令派生的执行规格。Linux `bwrap` 后端挂载已授权目录、保存退出码及双流。获准的任务可以复用 `/tmp` 和活跃的 Bash 内核。在工作区锁内确认没有未结清进程再停止旧内核。[原生执行](../adr/0056-bash-workspace.md) |
| 后台作业 | [作业工具](../../src/personal_agent/tools/jobs.py)、[回执呈现](../../src/personal_agent/application/conversation/tools/jobs.py)、[工作者与控制](../../src/personal_agent/application/bash_execution/background.py)、[持久化](../../src/personal_agent/infra/bash_execution/jobs.py) | 组合根把提交端口交给 Bash，把控制端口交给作业工具。工作者核对原命令、执行或对账并投递版本。主动取回的版本随观察提交。[ADR 0086](../adr/0086-capability-records.md) |
| 共享程序产物及用户文件 | [ArtifactService](../../src/personal_agent/application/artifacts/service.py)、[文本坐标](../../src/personal_agent/application/artifacts/text_coordinates.py)、[认证内容路由](../../src/personal_agent/adapters/web/routes/artifacts.py) | Artifact 保存原始字节、producer 和不可变引用。Conversation 文件工具用 `file_path` 从当前获准集合解析唯一引用。草稿修改、实验执行和下载分别检查权限。上传经过认证路由 |
| 研究实验完成与恢复 | [领域交付](../../src/personal_agent/application/conversation/research_delivery.py)、[实验校验](../../src/personal_agent/application/retrieval_experiment/delivery.py) | 结合 `SubmittedFinal`、实际执行和原件引用检查交付。[离线复现](../../src/personal_agent/infra/retrieval_experiment/reproduction.py)独立读取实验记录。 |
| 模型 transport、provider 扩展、重试与观测 | [模型工厂](../../src/personal_agent/infra/structured_model.py)、[Provider 策略与错误解释](../../src/personal_agent/infra/model_providers/)、[物理派发执行器](../../src/personal_agent/infra/model_retry.py)、[模型失败契约](../../src/personal_agent/capabilities/contracts/model_failure.py)、[请求内 HTTP 诊断](../../src/personal_agent/infra/model_transport.py) | Provider 解释失败，执行器决定普通重试。Conversation 记录等待与终态，只有该层可以在窗口失败后重建同一步请求。[横切机制](cross-cutting.md) |
| 模型与工具的运行指标 | [诊断用例](../../src/personal_agent/application/conversation/observation/diagnostics.py)、[指标查询](../../src/personal_agent/application/conversation/observation/runtime_metrics.py)、[指标定义](../../src/personal_agent/application/conversation/observation/metric_definitions.py)、[归档 CLI](../../scripts/read_conversation_metrics.py) | 组合根注入 [SQLite 指定修订读取](../../src/personal_agent/infra/storage/sqlite_conversation_journal.py)。诊断按主体复核固定 Turn 修订，按权限封存网关样本，步骤查询与聚合共享关联。Web 和评测共用计算。[ADR 0070](../adr/0070-observation-read-model.md) |
| 模型响应登记与恢复 | [调用协调](../../src/personal_agent/application/conversation/model_calls.py)、[模型调用记录](../../src/personal_agent/application/conversation/model_invocations.py)、[文件原件](../../src/personal_agent/infra/storage/model_invocation_originals.py) | 原件适配器保存请求与响应，调用记录组件凭已提交引用恢复并登记用量。[ADR 0045](../adr/0045-native-intent-loop-and-recorded-model-output.md) |
| 策略审计归属 | [PolicyDecisionRecorder](../../src/personal_agent/kernel/observability.py)、[策略事件](../../src/personal_agent/kernel/contracts/policy.py)、[PostgreSQL 写入口](../../src/personal_agent/infra/storage/postgres_tool_governance_store.py)；由 Runtime 按实例注入 | [观测与治理](../topics/observability-governance.md)、[ADR 0034](../adr/0034-runtime-policy-audit-isolation.md)；可选 sink 不承担授权或完成判断 |

一次局部修改从对应入口、typed 契约和直接协作者开始阅读。跨越业务写入、权限或恢复边界时再沿实际调用链扩展，模块组织遵守 [COD](../devSpec/code-structure.md#32-功能模块化与开发上下文)。

## 3. 正式入口与装配

[Web 应用工厂](../../src/personal_agent/adapters/web/api.py)装配认证和运行资源。下图展示装配和调用关系。虚线表示实现注入或宿主按需绑定。包之间的静态依赖另由分层检查核对。

```mermaid
flowchart TD
    CLI["CLI"] --> Facade["AgentService 统一外观"]
    Auth["Web 来源、Cookie 或 Key → 固定 owner"] --> Web["build_web_app_context"]
    Web --> Facade
    Web --> Feishu["飞书监听"]
    Facade --> Root["AgentRuntime 宿主"]
    Root --> Drive["SessionDrive 仲裁 Web 会话"]
    Drive --> Conversation["ConversationService"]
    Root --> DI["Dishka 部署容器"]
    DI --> Conversation
    DI --> Plugins["插件声明与工具封存"]
    Plugins --> Conversation
    Conversation --> Extensions["AgentEvents 与 Pluggy"]
    DI --> Calls["CapabilityEvents"]
    Calls -.-> Mechanism
    Calls -.-> Conversation
    Root --> Views["SessionObservation 页面视图"]
    Root --> Reader["按需创建 LifecycleReader"]
    Host["评测宿主"] -.-> Root
    Root --> Business["Artifact 与工作区变更用例"]
    Root --> Mechanism["模型、ToolExecutor、AgentGateway、存储实现"]
    Conversation --> Ports["模型、工具、Agent 与 Artifact Port"]
    Mechanism -.-> Ports
    Store["SQLite 会话提交索引"] -.-> Views
    Store -.-> Reader
    Feishu --> Facade
```

CLI 入口由 [`pyproject.toml`](../../pyproject.toml) 指向 `personal_agent.main:app`。Web 从 [`create_app()`](../../src/personal_agent/adapters/web/api.py) 和 [`build_web_app_context()`](../../src/personal_agent/adapters/web/context.py) 装配。直接业务 API 与会话工具复用业务用例及其写入契约。[各渠道的推进时机](core-architecture-current-state.md#3-正式入口与对话主链)

### 受信任模块装配

[AgentService](../../src/personal_agent/orchestration/service.py) 把部署配置交给 [AgentRuntime](../../src/personal_agent/orchestration/runtime.py)。[Pydantic 配置](../env.md#运行时插件)确定可选模块和受信任的 Python 入口。[Dishka 装配](../../src/personal_agent/orchestration/providers.py)校验依赖图，按参数类型解析工厂依赖。工具声明按登记顺序收集，和资源实际构造的先后分开。[架构决定](../adr/0087-plugin-runtime.md)

- **部署。** 每个 Runtime 有一个 APP 容器。`CoreProvider` 提供共享服务和 Port 实现。`ConversationProvider` 在启动时构造主会话，绑定[同步扩展](hooks.md#决策准备与终答前检查)。本地子激活各自开一个 REQUEST 作用域，传入本次激活、检查点和预算，退出即释放。主会话的同步扩展不会自动传给子会话。
- **声明。** [内容和文件](../../src/personal_agent/orchestration/content_tools.py)、[实验](../../src/personal_agent/orchestration/experiment.py)、[Bash](../../src/personal_agent/orchestration/bash_execution.py)、[Skill](../../src/personal_agent/orchestration/skills.py) 和[委派](../../src/personal_agent/orchestration/delegation.py) 返回 `PluginContribution`，通过 `ToolGroup` 关联定义和步骤行为。[Goal](../../src/personal_agent/orchestration/goal_host.py) 与[工作区确认](../../src/personal_agent/orchestration/workspace_changes.py) 声明顶层会话操作，[会话控制](../../src/personal_agent/orchestration/conversation_controls.py) 提供控制工厂，[MCP](../../src/personal_agent/orchestration/mcp_bindings.py) 贡献动态目录。
- **准入。** [SessionContributions.assemble](../../src/personal_agent/orchestration/conversation_tools.py) 将定义和来源注册到执行器，核对本地操作并封存入口。本地工具通过 `child_grant` 提供子激活授权条件。[委派访问](../../src/personal_agent/orchestration/deferred_tool_access.py)核对预设、父轮限制与激活租约。结果轮仅开放登记为 `result_reader` 的只读操作。[SessionTools](../../src/personal_agent/application/conversation/session_tools.py) 每步重新投影权限和动态目录，执行仍核对原绑定。
- **退出。** 正常关闭和构造失败共用清理顺序。宿主先停驱动，再停止委派、后台作业和执行器，最后关闭容器。插件用生成器的 `finally` 回收资源。Dishka 按实际创建的逆序解绑主会话扩展、释放插件和底层连接。

## 4. 依赖检查的权威来源与覆盖

[`scripts/check_layers.py`](../../scripts/check_layers.py) 的 `ALLOWED_DEPENDENCIES` 是包间**允许直接依赖**的唯一机器定义。本页不复制允许矩阵；允许的边不代表已发生的边，传递可达也不授权新增直接 import。

该脚本扫描包内静态 `import` / `from`，检查未知包、缺失包、包间循环及禁止依赖；当前 CI 在 [architecture.yml](../../.github/workflows/architecture.yml) 执行。它不检查第三方依赖、包内职责混装、动态导入、事实 owner 或运行可达性，不能据此宣布架构已完全纯化。

当前物理布局与逻辑分层存在上述差异。新增或调整生产代码时先核对相关调用方与契约；实质改变包依赖或责任边界时按 [ARC 演进规则](../devSpec/architecture-ownership.md#8-架构基线与持续演进)说明必要性、同步架构与检查规则。禁止为消除报错直接扩大允许集合，或通过动态导入、`kernel` 中转和运行时查找绕过依赖门禁。
