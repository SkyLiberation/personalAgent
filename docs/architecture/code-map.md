# 代码地图与依赖

> 本页按工作树中的调用方和装配点定位修改范围。系统信息流见[当前核心架构](core-architecture-current-state.md)，架构约束见 [ARC](../devSpec/architecture-ownership.md)。

## 1. 逻辑角色与实际包

下表按 [`src/personal_agent/`](../../src/personal_agent/) 中的实际包定位职责。一个业务用例可能跨多个包，关键是找到作决定和写入事实的代码。

| 包 | 当前实现与阅读入口 | 实际职责 |
| --- | --- | --- |
| `adapters` | [CLI](../../src/personal_agent/adapters/cli/main.py)、[Web](../../src/personal_agent/adapters/web/api.py)、[飞书](../../src/personal_agent/adapters/feishu/service.py) | 处理传输、认证与输入转换，调用应用层用例 |
| `orchestration` | [`AgentService`](../../src/personal_agent/orchestration/service.py)、[`AgentRuntime`](../../src/personal_agent/orchestration/runtime.py) | 提供服务外观，装配依赖，协调会话与后台工作 |
| `application` | [Conversation](../../src/personal_agent/application/conversation/service.py)、[Artifact](../../src/personal_agent/application/artifacts/service.py) 等 | 维护业务用例、领域规则与结果契约 |
| `domain` | [`__init__.py`](../../src/personal_agent/domain/__init__.py) 仅含包声明 | 本包没有独立的领域实现。具体规则见对应业务模块 |
| `capabilities` | [运行时能力清单](../../src/personal_agent/capabilities/inventory.py)、[模型准入](../../src/personal_agent/capabilities/model_resolution.py)、[contracts](../../src/personal_agent/capabilities/contracts/) | 定义跨业务协议，执行模型调用准入，提供只读的能力清单 |
| `execution` | [journal](../../src/personal_agent/execution/contracts/journal.py) | 仅定义执行日志契约，生产代码中未找到引用。会话日志见[会话推进](#会话推进与用户交互) |
| `runtime` | [运行管理原语](../../src/personal_agent/runtime/run_manager.py) | 运行与租约技术协议 |
| `governance` | [`ToolRegistry`](../../src/personal_agent/governance/tool_registry.py)、[`ToolExecutor`](../../src/personal_agent/governance/registry.py)、[`ToolGateway`](../../src/personal_agent/governance/gateway.py)、[`PolicyEngine`](../../src/personal_agent/governance/policy/engine.py) | 工具执行准入、授权决定消费、限流与审计 |
| `tools` | [业务工具工厂及外部工具](../../src/personal_agent/tools/) | 工具定义和执行适配，复用业务用例及受治理网关 |
| `agents` | [`AgentGateway`](../../src/personal_agent/agents/gateway.py)、[GPT Researcher Adapter](../../src/personal_agent/agents/gpt_researcher_a2a.py) | 处理外部委派提交、子运行状态与提供方协议。父任务负责验收 |
| `infra` | [协议适配器](../../src/personal_agent/infra/structured_model.py)、[响应解析](../../src/personal_agent/infra/model_response.py)、[存储实现](../../src/personal_agent/infra/storage/) | 适配 SDK、网络、数据库和外部协议，通过 Port 交回结果 |
| `kernel` | [contracts](../../src/personal_agent/kernel/contracts/)、[共享模型](../../src/personal_agent/kernel/models.py)、[Prompt 注册](../../src/personal_agent/kernel/prompt_registry.py)、[配置](../../src/personal_agent/kernel/config.py) | 维护共享契约、配置和提示模板注册 |

## 2. 从功能进入代码

先查修改目标所在的用例和直接协作者。涉及共享服务、预设或资源释放时，再查[装配关系](#3-正式入口与装配)。

[会话推进](#会话推进与用户交互) · [模型与上下文](#模型与上下文) · [工具与委派](#工具与委派) · [工作区与作业](#工作区与作业) · [观察与诊断](#观察与诊断) · [事件与扩展](#事件与扩展)

### 会话推进与用户交互

| 修改目标 | 主要入口与直接协作者 | 详细契约 |
| --- | --- | --- |
| 会话输入与收件箱 | [Web 路由](../../src/personal_agent/adapters/web/routes/conversation.py)、[输入契约](../../src/personal_agent/application/conversation/session_inbox.py)、[SQLite 收件箱](../../src/personal_agent/infra/storage/sqlite_session_inbox.py)、[循环收件箱](../../src/personal_agent/orchestration/loop_inbox.py)、[宿主仲裁](../../src/personal_agent/orchestration/session_drive.py) | 同轮补充绑定目标轮次，领取时登记所接续的步骤。后续任务排队开启新轮。[ADR 0067](../adr/0067-web-session-input-inbox.md) |
| 对话历史、Turn 与 Step | [`ConversationService.respond`](../../src/personal_agent/application/conversation/service.py)、[`InteractionTrace` 与 `ModelDecisionRecord`](../../src/personal_agent/application/conversation/models.py)、[`SqliteInteractionJournal`](../../src/personal_agent/infra/storage/sqlite_conversation_journal.py)、[原生历史](../../src/personal_agent/application/conversation/model_history.py) | 按主体与会话加锁，按轮次与修订读取。[会话坐标](core-architecture-current-state.md#32-会话运行与主决策的现状) |
| 对话决策、执行与交付 | [入口](../../src/personal_agent/application/conversation/service.py)、[主循环](../../src/personal_agent/application/conversation/turn_loop.py)、[模型决策](../../src/personal_agent/application/conversation/model_decision.py)、[工具批次](../../src/personal_agent/application/conversation/tool_batch.py)、[步骤提交](../../src/personal_agent/application/conversation/step_settlement.py)、[交付](../../src/personal_agent/application/conversation/final_delivery.py) | [职责与依赖](core-architecture-current-state.md#31-会话主循环的职责) · [运行链](../topics/runtime.md) |
| 对话预算治理 | [资源策略契约](../../src/personal_agent/application/conversation/resource_policy.py)、[运行约束](../../src/personal_agent/application/conversation/execution_resources.py)、[可选预算插件](../../src/personal_agent/application/conversation/budget_plugin.py)、[装配工厂](../../src/personal_agent/orchestration/plugins.py) | 每个预设可选一个策略插件。步骤、模型请求、工具执行与共享任务消费同步决定。[ADR 0088](../adr/0088-budget-plugin.md) |
| 会话控制工具 | [步骤绑定](../../src/personal_agent/application/conversation/tool_step.py)、[本地控制](../../src/personal_agent/application/conversation/control_tools.py)、[Plan Mode](../../src/personal_agent/application/conversation/plan_mode.py)、[Todo](../../src/personal_agent/application/conversation/todo.py)、[插件装配](../../src/personal_agent/orchestration/conversation_tools.py) | Plan 保存审阅状态，Todo 保存进度。[审阅与进度协议](../adr/0075-plan-mode-and-todo.md) |
| 用户交互 | [问题记录](../../src/personal_agent/application/conversation/user_questions.py)、[交互投影](../../src/personal_agent/application/conversation/interaction_views.py)、[Web 路由](../../src/personal_agent/adapters/web/routes/conversation.py) | 按请求绑定原轮和答复。[ADR 0077](../adr/0077-conversation-user-interactions.md) |
| 单次工具审批与续跑 | [普通 MCP 命令](../../src/personal_agent/application/conversation/mcp_approvals.py)、[Conversation 工作区用例](../../src/personal_agent/application/conversation/workspace_changes.py)、[部署装配](../../src/personal_agent/orchestration/workspace_changes.py) | [用户交互](../adr/0077-conversation-user-interactions.md) · [工作区授权](../adr/0076-session-workspace-sandbox.md) |
| 答复候选与交付 | [回答内容](../../src/personal_agent/application/conversation/answer_results.py)、[交付检查](../../src/personal_agent/application/conversation/final_delivery.py)、[提交守卫](../../src/personal_agent/application/conversation/journal.py) | 普通正文形成 `FinalMessage` 候选。新补充可以阻止终答提交。[主循环](core-architecture-current-state.md#31-会话主循环的职责) |
| 可选会话 Goal | [会话服务](../../src/personal_agent/application/conversation/session_goal.py)、[三个原生工具](../../src/personal_agent/application/conversation/session_goal_tools.py)、[SQLite](../../src/personal_agent/infra/storage/sqlite_session_goal.py)、[常驻宿主](../../src/personal_agent/orchestration/goal_host.py) | `command-goal` 与 `tool-goal` 共用服务，外层宿主领取新 Turn。见 [ADR 0066](../adr/0066-session-goal.md)。 |

### 模型与上下文

| 修改目标 | 主要入口与直接协作者 | 详细契约 |
| --- | --- | --- |
| 会话选择主模型 | [llm 插件](../../src/personal_agent/orchestration/llm_plugin.py)、[会话用例](../../src/personal_agent/application/conversation/session_model.py)、[路由目录](../../src/personal_agent/infra/session_model_catalog.py)、[Web 路由](../../src/personal_agent/adapters/web/routes/session_models.py) | 步骤在首次测算前固定选择，[一次性句柄](../../src/personal_agent/infra/prepared_model_call.py)共用测量与首次发送的适配器。[ADR 0072](../adr/0072-session-model-selection.md) |
| 系统指令与步骤信息 | [插件输入与输出](../../src/personal_agent/application/conversation/prompt_sections.py)、[同步扩展](../../src/personal_agent/application/conversation/agent_events.py)、[系统提示组装器](../../src/personal_agent/application/conversation/system_prompt.py) | `SessionTools` 捕获动作，`SystemPrompt` 收集具名区块，按历史可见性补充恢复信息。[组合顺序和来源](../context/systemPrompt.md) |
| Context 与来源读取 | Conversation 内的 [决策请求构造](../../src/personal_agent/application/conversation/decision_request.py)、[Context 物化](../../src/personal_agent/application/conversation/context_materialization.py)、[来源读取](../../src/personal_agent/application/conversation/source_reading.py)、[回执投影](../../src/personal_agent/application/conversation/interaction_projection.py) | 决策请求构造器将指令、历史、反馈和本步声明组合为模型请求，登记来源和计量。[Context Engineering](../topics/context-engineering.md) |
| 会话历史及授权 | [任务历史](../../src/personal_agent/application/conversation/analysis_tasks.py)、[资源投影](../../src/personal_agent/application/conversation/resource_projection.py) | 按冻结前驱、会话与当前输入确定可读资源和 Bash 输入路径。 |
| 模型请求 Hook 与历史读取 | [请求 Hook](../../src/personal_agent/application/conversation/request_hooks.py)、[历史读取](../../src/personal_agent/application/conversation/model_history.py)、[插件声明](../../src/personal_agent/orchestration/plugins.py)、[压缩工厂](../../src/personal_agent/application/conversation/history_compaction.py) | 主预设选用 `history` 时装配压缩工厂，按需注入回执裁剪策略。[准备与恢复](hooks.md#模型请求准备与历史压缩) · [历史压力证据](../adr/0038-history-compaction-before-natural-pressure.md#2026-10-25-longds补充证据) |
| 原生消息及动作模型接口 | [`model_actions.py`](../../src/personal_agent/application/conversation/model_actions.py)、[`answer_results.py`](../../src/personal_agent/application/conversation/answer_results.py)、[`ModelActionDefinition`](../../src/personal_agent/capabilities/contracts/model.py) | 工具调用优先于同一响应中的正文。无效调用不能改作正文交付。见 [ADR 0045](../adr/0045-native-intent-loop-and-recorded-model-output.md) |
| 原生工具历史续接 | [`model_history.py`](../../src/personal_agent/application/conversation/model_history.py)、[回执投影](../../src/personal_agent/application/conversation/interaction_projection.py)、[模型调用记录](../../src/personal_agent/application/conversation/model_invocations.py) | 按原请求位置恢复可见的调用和回执。[ADR 0042](../adr/0042-native-model-tool-continuation.md) |
| 模型协议、提供方与重试 | [协议适配器](../../src/personal_agent/infra/structured_model.py)、[Provider 策略与错误解释](../../src/personal_agent/infra/model_providers/)、[重试插件](../../src/personal_agent/infra/model_retry.py)、[物理派发执行器](../../src/personal_agent/infra/model_dispatch.py)、[模型失败契约](../../src/personal_agent/capabilities/contracts/model_failure.py)、[请求内 HTTP 诊断](../../src/personal_agent/infra/model_transport.py) | [调用顺序与恢复](cross-cutting.md#2-模型调用的实际组合) |
| 模型响应登记与恢复 | [调用协调](../../src/personal_agent/application/conversation/model_calls.py)、[模型调用记录](../../src/personal_agent/application/conversation/model_invocations.py)、[文件原件](../../src/personal_agent/infra/storage/model_invocation_originals.py) | 原件适配器保存请求与响应，调用记录组件凭已提交引用恢复并登记用量。[ADR 0045](../adr/0045-native-intent-loop-and-recorded-model-output.md) |

### 工具与委派

| 修改目标 | 主要入口与直接协作者 | 详细契约 |
| --- | --- | --- |
| 工具范围与成员授权 | [会话工具](../../src/personal_agent/application/conversation/session_tools.py)、[委派工具](../../src/personal_agent/application/conversation/deferred_controls.py)、[授权检查](../../src/personal_agent/orchestration/deferred_tool_access.py)、[预设角色](../../src/personal_agent/orchestration/agent_roles.py) | [服务绑定与准入](#受信任模块装配) · [子会话授权](../adr/0092-child-tool-access.md) |
| 工具与委派接入 | [`ToolExecutor`](../../src/personal_agent/governance/registry.py)、[`ToolGateway`](../../src/personal_agent/governance/gateway.py)、[`AgentGateway`](../../src/personal_agent/agents/gateway.py)、[Conversation Port](../../src/personal_agent/application/conversation/ports.py) | [工具专题](../topics/tools.md)、[A2A 链路](../workflow/gpt-researcher-a2a-workflow.md) |
| 工具准入与轮次执行记录 | [步骤组装](../../src/personal_agent/application/conversation/tool_step.py)、[文件来源](../../src/personal_agent/application/conversation/file_tools.py)、[持久策略索引](../../src/personal_agent/application/conversation/durable_tools.py)、[各工具策略](../../src/personal_agent/application/conversation/tools/)、[工具准入](../../src/personal_agent/application/conversation/tool_admission.py)、[结果预算](../../src/personal_agent/application/conversation/tool_results.py)、[派发与恢复](../../src/personal_agent/application/conversation/tool_execution.py) | 准入核对原绑定和本轮约束。各策略在受理时冻结所需输入。[装配决定](../adr/0083-tool-contributions.md) |
| 持久工具回执 | [Artifact](../../src/personal_agent/application/conversation/artifact_records.py)、[Bash](../../src/personal_agent/application/conversation/bash_records.py)、[工作区](../../src/personal_agent/application/conversation/workspace_records.py)、[实验](../../src/personal_agent/application/conversation/experiment_records.py)、[MCP](../../src/personal_agent/application/conversation/mcp_records.py) | [持久请求](../../src/personal_agent/application/conversation/records/)按操作保存命令、派发与回执。[会话职责决定](../adr/0054-session-run-step-journal.md#存储启用与验收) |
| MCP 发现、映射与关闭 | [MCP 来源](../../src/personal_agent/orchestration/mcp_bindings.py)、[单工具转换](../../src/personal_agent/tools/mcp.py)、[客户端](../../src/personal_agent/infra/mcp.py)、[按需加载](../../src/personal_agent/application/conversation/mcp_loading.py) | [步骤绑定和目录生命周期 ADR](../adr/0060-tool-binding-and-mcp-source.md) |
| 技能发现与加载 | [技能包读取](../../src/personal_agent/infra/skill_files.py)、[作用域选择](../../src/personal_agent/application/conversation/skills.py)、[按名加载](../../src/personal_agent/tools/load_skill.py)、[技能装配](../../src/personal_agent/orchestration/skills.py) | 按作用域选包，Journal 记录加载结果，Artifact 保留字节。Bash 从成功回执冻结只读输入。[技能契约](../context/skill.md) |
| 网页搜索和正文读取 | [供应商选择](../../src/personal_agent/orchestration/web.py)、[搜索与读取端口](../../src/personal_agent/application/capture/ports.py)、[网络实现](../../src/personal_agent/infra/web/)、[`CaptureService`](../../src/personal_agent/application/capture/service.py) | 按部署注入搜索与正文提供方。长结果保存为文件，续读时检查权限。[网页来源正文保留与重读](../topics/context-engineering.md#网页来源正文保留与重读) |
| 子会话与后台回送 | [子会话](../../src/personal_agent/application/delegation.py)、[延迟工作授权](../../src/personal_agent/application/conversation/deferred_authorization.py)、[子会话额度](../../src/personal_agent/application/conversation/deferred_runtime.py)、[Bash 作业](../../src/personal_agent/application/bash_execution/background.py)、[结果收件和领取](../../src/personal_agent/application/conversation/deferred_journal.py)、[会话仲裁](../../src/personal_agent/orchestration/session_drive.py) | 按父轮授权预留和结算额度，记录原轮、同源目标轮或独立结果轮的领取。[ADR 0064](../adr/0064-continuable-agents-and-background-results.md) |
| 成员通信 | [通信装配](../../src/personal_agent/orchestration/agent_communication.py)、[成员工具](../../src/personal_agent/application/conversation/member_tools.py)、[成员消息](../../src/personal_agent/application/conversation/team_messaging.py)、[收件箱](../../src/personal_agent/infra/storage/sqlite_context_inbox.py) | 通信插件提供成员发现、等待和同伴消息通道。运行中的成员从收件箱领取消息，空闲成员由委派服务受理新激活。 |
| 团队任务板 | [插件装配](../../src/personal_agent/orchestration/agent_team.py)、[四个任务工具](../../src/personal_agent/application/conversation/team_tools.py)、[任务板服务](../../src/personal_agent/application/agent_team.py)、[状态转换](../../src/personal_agent/application/team_board.py)、[任务修订](../../src/personal_agent/infra/storage/sqlite_team_tasks.py) | 服务按[成员身份](../../src/personal_agent/application/team_members.py)定位共享板，校验改派与租约。SQLite 在同一事务保存任务版本和回执。[ADR 0078](../adr/0078-agent-teams.md) |

### 工作区与作业

| 修改目标 | 主要入口与直接协作者 | 详细契约 |
| --- | --- | --- |
| 会话沙箱与任务盘 | [策略及端口](../../src/personal_agent/application/workspace/sandbox.py)、[会话存储](../../src/personal_agent/infra/storage/sqlite_session_sandbox.py)、[部署与执行锁](../../src/personal_agent/orchestration/workspace_sandbox.py)、[物理目录](../../src/personal_agent/infra/workspace/directories.py) | 会话保存选择和修订，工作区根据受信绑定解析目录权限。实际派发与模式变更共用执行锁。任务盘正常重启后保留，明确关闭时释放。[会话沙箱 ADR](../adr/0076-session-workspace-sandbox.md) |
| 工作区文件读写 | [文件服务](../../src/personal_agent/application/workspace/files.py)、[Conversation 文件分支](../../src/personal_agent/application/conversation/workspace_file_tools.py)、[本地适配器](../../src/personal_agent/infra/workspace/files.py) | 直接读片段和记录观察版本。精确编辑在执行锁内复核授权和版本，按持久工具写入口保存回执。文件操作独立于 Bash。 |
| 共享程序产物及用户文件 | [`ArtifactService`](../../src/personal_agent/application/artifacts/service.py)、[文本坐标](../../src/personal_agent/application/artifacts/text_coordinates.py)、[认证内容路由](../../src/personal_agent/adapters/web/routes/artifacts.py) | 产物服务保存字节和不可变引用。文件工具从获准集合解析 `file_path`，下载时复核权限。 |
| Bash 命令执行 | [装配与后台作业](../../src/personal_agent/orchestration/bash_execution.py)、[会话释放](../../src/personal_agent/application/bash_execution/lifecycle.py)、[输入投影](../../src/personal_agent/application/conversation/resource_projection.py)、[执行协调](../../src/personal_agent/application/bash_execution/service.py)、[只读输入物化](../../src/personal_agent/infra/bash_execution/inputs.py)、[命令执行与恢复](../../src/personal_agent/infra/bash_execution/backend.py) | [执行端口](../../src/personal_agent/application/bash_execution/ports.py)接收冻结命令派生的执行规格。Linux `bwrap` 后端挂载获准目录并保存退出码及输出。[原生执行](../adr/0056-bash-workspace.md) |
| 后台作业 | [作业工具](../../src/personal_agent/tools/jobs.py)、[回执呈现](../../src/personal_agent/application/conversation/tools/jobs.py)、[工作者与控制](../../src/personal_agent/application/bash_execution/background.py)、[持久化](../../src/personal_agent/infra/bash_execution/jobs.py) | 组合根把提交端口交给 Bash，把控制端口交给作业工具。工作者核对原命令、执行或对账并投递版本。主动取回的版本随观察提交。[ADR 0086](../adr/0086-capability-records.md) |
| 检索实验与候选程序执行 | [实验用例](../../src/personal_agent/application/retrieval_experiment/service.py)、[外层 Docker](../../src/personal_agent/infra/retrieval_experiment/backend.py)、[唯一引擎](../../src/personal_agent/infra/retrieval_experiment/controller.py)、[插件装配](../../src/personal_agent/orchestration/experiment.py) | 预设选择实验工具与交付检查。实验服务负责评分、冻结和终态。[研究 Spec](../optimization/to_verify/knowledge-decision-delivery.md) |
| 研究实验完成与恢复 | [领域交付](../../src/personal_agent/application/conversation/research_delivery.py)、[实验校验](../../src/personal_agent/application/retrieval_experiment/delivery.py) | 结合 `SubmittedFinal`、实际执行和原件引用检查交付。[离线复现](../../src/personal_agent/infra/retrieval_experiment/reproduction.py)独立读取实验记录。 |

### 观察与诊断

| 修改目标 | 主要入口与直接协作者 | 详细契约 |
| --- | --- | --- |
| 会话变更追加 | [SQLite 事务与批次](../../src/personal_agent/infra/storage/sqlite_session_observation.py)、[Turn Journal](../../src/personal_agent/infra/storage/sqlite_conversation_journal.py)、[Goal Store](../../src/personal_agent/infra/storage/sqlite_session_goal.py) | 同一事务提交变更与索引，提交后唤醒订阅者。[ADR 0074](../adr/0074-session-append-transaction.md) |
| Web 会话观察与 SSE | [读取用例](../../src/personal_agent/application/conversation/observation/session_observation.py)、[共享消息投影](../../src/personal_agent/application/conversation/observation/visible_messages.py)、[SQLite 会话索引](../../src/personal_agent/infra/storage/sqlite_session_observation.py)、[Web 路由](../../src/personal_agent/adapters/web/routes/conversation.py) | 按签名游标读取快照和增量。[SSE 协议](../api.md#sse-响应) · [会话等待](../adr/0068-web-session-observation.md#会话空闲等待) |
| 运行中的会话活动 | [活动投影](../../src/personal_agent/application/conversation/observation/activity.py)、[会话变更选择](../../src/personal_agent/application/conversation/observation/turn_updates.py)、[模型调用登记](../../src/personal_agent/application/conversation/model_invocations.py) | 从既有尝试和已接手工具生成活动。SQLite 原事务发布来源修订，恢复由业务记录和专门的派发保护决定。[ADR 0071](../adr/0071-session-activity.md) |
| 原任务交付查询 | [任务读取用例](../../src/personal_agent/application/conversation/observation/task_outcome.py)、[SQLite 派生索引](../../src/personal_agent/infra/storage/sqlite_task_outcome.py) | 从原任务绑定读取固定水位的补充、作业回执与轮次交付，复用会话消息条目。[ADR 0069](../adr/0069-task-outcome-evidence.md) |
| 冻结调用历史 | [历史折叠](../../src/personal_agent/application/conversation/history_fold.py)、[调用登记](../../src/personal_agent/application/conversation/model_invocations.py)、[请求区块来源](../../src/personal_agent/application/conversation/observation/frozen_request.py)、[历史诊断](../../src/personal_agent/application/conversation/observation/invocation_history.py) | 以 Journal 的显式替换折叠主模型历史。步骤查询和授权下钻复用冻结请求的区块解释。[ADR 0070](../adr/0070-observation-read-model.md) |
| 模型与工具的运行指标 | [诊断用例](../../src/personal_agent/application/conversation/observation/diagnostics.py)、[指标查询](../../src/personal_agent/application/conversation/observation/runtime_metrics.py)、[指标定义](../../src/personal_agent/application/conversation/observation/metric_definitions.py)、[归档 CLI](../../scripts/read_conversation_metrics.py) | 按主体与指定修订关联模型、工具和网关样本。Web 与评测共用计算。[ADR 0070](../adr/0070-observation-read-model.md) |
| 策略审计归属 | [`PolicyDecisionRecorder`](../../src/personal_agent/kernel/observability.py)、[策略事件](../../src/personal_agent/kernel/contracts/policy.py)、[PostgreSQL 写入口](../../src/personal_agent/infra/storage/postgres_tool_governance_store.py) | [审计装配与错误隔离](cross-cutting.md#4-横切实现的强制边界) · [观测与治理](../topics/observability-governance.md) |

### 事件与扩展

| 修改目标 | 主要入口与直接协作者 | 详细契约 |
| --- | --- | --- |
| Agent 事件、同步扩展与模型反馈 | [扩展绑定](../../src/personal_agent/application/conversation/agent_events.py)、[决策准备](../../src/personal_agent/application/conversation/turn_loop.py)、[历史投影](../../src/personal_agent/application/conversation/model_history.py)、[交付前检查](../../src/personal_agent/application/conversation/final_delivery.py) | [同步调用时机](hooks.md#决策准备与终答前检查) |
| Capability 事件 | [调用与状态](../../src/personal_agent/capabilities/events.py)、[执行钩子](../../src/personal_agent/capabilities/tool_hooks.py)、[网关策略](../../src/personal_agent/governance/tool_policies.py)、[网关](../../src/personal_agent/governance/gateway.py)、[模型](../../src/personal_agent/application/conversation/model_calls.py)、[文件](../../src/personal_agent/application/workspace/files.py) | [即时通知](hooks.md#agent-与-capability-的即时通知) |
| Session 事件与顺序 | [事件模型和投影](../../src/personal_agent/application/conversation/session_events.py)、[有效步骤](../../src/personal_agent/application/conversation/models.py)、[工具配对](../../src/personal_agent/application/conversation/model_history.py)、[终态判定](../../src/personal_agent/application/conversation/observation/activity.py) | [事件契约](hooks.md#轮次事件的当前归属) |
| 已提交事件的独立读取 | [`LifecycleSource` 和 `LifecycleReader`](../../src/personal_agent/application/conversation/observation/lifecycle_reader.py)、[SQLite 实现](../../src/personal_agent/infra/storage/sqlite_session_observation.py)、[Runtime 装配](../../src/personal_agent/orchestration/runtime.py)、[评测轮询](../../evals/session_observers.py) | [读取与恢复](hooks.md#观察读取与恢复) |
| 评测扩展装配 | [三域时间线](../../evals/event_timeline.py)、[订阅管理](../../src/personal_agent/kernel/subscriptions.py)、[启动器](../../evals/conversation_http.py)、[独立采集](../../evals/data_analysis_verifier.py)、[闭环反馈](../../evals/data_analysis_loop_hook.py)、[终答前补发](../../evals/DynaRev/browser.py) | [工厂和归档](hooks.md#评测-hook-接入) |

## 3. 正式入口与装配

CLI 由 [`pyproject.toml`](../../pyproject.toml) 指向 `personal_agent.main:app`。Web 从 [`create_app()`](../../src/personal_agent/adapters/web/api.py) 和 [`build_web_app_context()`](../../src/personal_agent/adapters/web/context.py) 创建运行资源，飞书监听器共用该服务。下图实线表示创建或调用，虚线表示注入。[各渠道的推进时机](core-architecture-current-state.md#3-正式入口与对话主链)

```mermaid
flowchart TD
    CLI["CLI"] --> Facade["AgentService"]
    Web["Web 应用上下文"] --> Facade
    Web --> Feishu["飞书监听器"] --> Facade
    Facade --> Root["AgentRuntime"]
    Root --> DI["Dishka 部署容器"]
    DI --> Host["策略、网关和产物"]
    DI --> Data["session-data 统一日志和模型原件"]
    DI --> Llm["llm 准备、发送和恢复"]
    DI --> Adapters["按部署选择的提供方插件"]
    DI --> Retry["llm-retry 等恢复处理器"]
    Loop --> Recovery["失败恢复处理链"]
    Recovery --> Retry
    Llm --> Recovery
    Llm --> Adapters
    Loop --> Data
    DI --> Prompt["system-prompt 组装指令"]
    DI --> Views["session-projection 读取结果和事件"]
    Views --> Data
    DI --> Preset["每个预设的插件"]
    Preset --> Tools["tools 插件"]
    Loop --> Tools
    DI --> Loop["agent-loop 插件"]
    Loop --> Llm
    Loop --> Prompt
    Loop --> Inbox["LoopInbox 接收输入"]
    DI --> Drive["session-store 仲裁和恢复"]
    Drive --> Inbox
    Drive --> Data
    Root --> Views
    Root --> Drive
    DI --> Agents["agent 插件"]
    Root --> Agents
    Drive --> Agents
    Agents --> Factory["agent-loop 注册的工厂"]
    Loop --> Factory
    Factory --> Main["主预设的 ConversationService"]
    Main --> Delegation["本地委派"]
    Delegation --> Agents
    Factory --> Child["每次激活的 ConversationService"]
    Preset -.-> Main
    Preset -.-> Child
    Host -.-> Main
    Host -.-> Child
```

### 受信任模块装配

[`AgentService`](../../src/personal_agent/orchestration/service.py) 把部署配置交给 [`AgentRuntime`](../../src/personal_agent/orchestration/runtime.py)。[`build_container()`](../../src/personal_agent/orchestration/providers.py) 根据 [`Profile`](../../src/personal_agent/kernel/config_models.py) 构造 Dishka 依赖图。[配置入口](../env.md#运行时插件) · [架构决定](../adr/0087-plugin-runtime.md)

| 范围 | 创建与绑定 | 使用者 |
| --- | --- | --- |
| 部署 | 一个 Runtime 对应一个 `APP` 容器。`CoreProvider` 提供策略记录器、网关与宿主回调等共享服务 | [加载器](../../src/personal_agent/orchestration/plugin_loader.py)从[内置声明](../../src/personal_agent/orchestration/plugins.py)或 `personal_agent.plugins` 入口唯一解析 `Plugin`。`host_services` 提供部署级依赖。宿主按需构造 `AgentGateway`，统一接收 `ExternalAgent` 声明 |
| 预设 | 每个预设有独立组件、`ToolRegistry` 和 `ToolExecutor`。`services` 和插件配置在本组件内按类型注入。`collects` 声明需收集的多份实现 | `ConversationProvider` 收集带来源的 `InstalledContribution`，`tools` 插件收集 [`ToolHooks` 和 `SpillPolicy`](hooks.md#工具执行策略)。声明顺序决定贡献顺序，工厂依赖决定资源构造顺序 |
| Agent 管理 | [宿主插件](../../src/personal_agent/orchestration/agent_plugin.py)接收循环插件注册的唯一工厂，统一管理主、子驱动的获取和恢复绑定 | [活跃登记](../../src/personal_agent/application/conversation/agent_registry.py)按主体和轮次隔离，跟踪驱动发起方。[决定与验证](../adr/0090-agent-plugin.md) |
| 工具装配 | [tools 插件](../../src/personal_agent/orchestration/tools_plugin.py)按预设注册工具、绑定主子会话权限并创建批次执行器 | [步骤目录](../../src/personal_agent/application/conversation/session_tools.py)由决策和准入读取，[批次](../../src/personal_agent/application/conversation/tool_batch.py)由循环恢复和执行。[决定与验证](../adr/0093-tools-plugin.md) |
| 循环装配 | [agent-loop 插件](../../src/personal_agent/orchestration/agent_loop.py)装配 [TurnLoop](../../src/personal_agent/application/conversation/turn_loop.py)，绑定主预设扩展后才注册工厂 | [LoopInbox](../../src/personal_agent/orchestration/loop_inbox.py)接收输入。会话服务通过注入的运行入口推进已恢复的轮次。[决定与验证](../adr/0091-agent-loop-plugin.md) |
| 模型与提示 | [llm](../../src/personal_agent/orchestration/llm_plugin.py)使用[提供方插件](../../src/personal_agent/orchestration/provider_plugins.py)发布的适配器，准备会话和固定模型调用。[system-prompt](../../src/personal_agent/application/conversation/system_prompt.py)共享模板目录 | 驱动传入本次激活的扩展与检查点。请求使用同一步的工具和模型绑定 |
| 会话 | [session-data](../../src/personal_agent/orchestration/session_data.py)提供日志和原件。[session-projection](../../src/personal_agent/orchestration/session_projection.py)读取已提交的修订 | [session-store](../../src/personal_agent/orchestration/session_drive.py)在会话写锁内仲裁恢复和排队工作。[决定与验证](../adr/0094-core-runtime-plugins.md) |
| 主会话 | 每个主预设在启动时构造一份 `ConversationService`。该预设下的会话共享此服务 | `PluginContribution.parent` 提供 [`ParentServices`](../../src/personal_agent/application/conversation/contributions.py)。同一职责只接受同一实例。Goal 提供轮次策略，实验部署同时提供材料绑定、指令和交付检查。Bash 与委派共用延迟执行服务 |
| 本地子激活 | 每次激活进入循环插件的子驱动作用域，传入激活和检查点，按激活标识从 Journal 取预留。退出时释放该次服务 | 按已绑定预设构造子服务，绑定自身的工具和扩展。子服务使用固定模型和空的 `ParentServices` |

**资源策略。** 每个预设的 `Plugin.services` 最多提供一个 `ResourcePolicy`。省略时组合根提供 `ExecutionResources`，保留授权与调度约束。加载器检查数量，启动时解析主、子预设。共享任务按原父轮的预设取策略，子激活按本次预留派生局部实例。[预算规则](../budge/README.md)

**从插件到工具。** [选择清单](../env.md#按能力选择内置插件)区分默认能力、显式依赖和[按需启用的提示](../../src/personal_agent/orchestration/prompt_plugins.py)。 [`build_tools()`](../../src/personal_agent/orchestration/tools_plugin.py) 按声明注册 `ToolGroup` 和动态来源，核对本地操作名称并保留静态绑定。受信宿主可通过[注册表](../../src/personal_agent/governance/tool_registry.py)追加和撤销挂载。工具组关联定义与步骤行为。[会话控制](../../src/personal_agent/orchestration/conversation_controls.py)提供控制工厂，[Goal](../../src/personal_agent/orchestration/goal_host.py) 和[工作区确认](../../src/personal_agent/orchestration/workspace_changes.py)提供主会话本地操作，[MCP](../../src/personal_agent/orchestration/mcp_bindings.py)提供动态目录。主服务与子激活按各自预设绑定[同步扩展](hooks.md#决策准备与终答前检查)。MCP 插件提供目录和指引，循环插件向工具批次提供父子授权。

**工具组可以声明哪些规则。** 同一操作需要按输入选择多个目标时，相关工具组通过 `ToolGroup.actions` 共享一个[动作投影](../../src/personal_agent/application/conversation/tool_requests.py)。例如文件与附件共用[文件操作](../../src/personal_agent/application/conversation/file_tools.py)。投影只能组合本步可见的本组目标，分支的身份、权限、并发和处理器必须与原目标一致。恢复时按冻结声明选择同一分支。普通单目标工具走直接绑定。

`ToolGroup.check_batch` 在分段执行前查看本组的完整调用，只能拒绝本组唯一对应的原调用。委派用它拦截重复等待。`ToolStepHandler.history_feedback` 为每轮可见历史创建独立的读取器。技能用它判断重复加载，其他工具调用、插话或历史缺口中断计数。具体顺序见[步骤上下文](../context/systemPrompt.md#从预设到模型请求)。

**选择与恢复。** [`AgentRoles`](../../src/personal_agent/orchestration/agent_roles.py) 将第一个主预设设为默认值。[`Agents`](../../src/personal_agent/orchestration/agent_plugin.py) 优先读取最近轮次的绑定，没有轮次时读取队首任务。原绑定与当前配置冲突时拒绝续用，驱动发现队首绑定失效时将输入标为 `preset_changed`。本地成员由父预设限定，`local` 继承父预设。[委派服务](../../src/personal_agent/application/delegation.py)在首次派工时绑定子会话，续发和领取时核对。主预设可选的外部成员由[委派装配](../../src/personal_agent/orchestration/delegation.py)统一计算，供工具声明、派工和恢复使用。

**动态角色。** [可选插件](../../src/personal_agent/orchestration/dynamic_role.py)在发起本地委派时收窄可用工具，并为子激活提供角色上下文。派工与续发共用 [ChildSession](../../src/personal_agent/application/delegation.py)。[职责与验证](../adr/0089-dynamic-role.md)

**盘点与授权。** [部署清单](../../src/personal_agent/orchestration/capability_inventory.py)按预设读取执行器快照。[加载器](../../src/personal_agent/orchestration/plugin_loader.py)为贡献工厂分配私有 Dishka 类型键，将实际返回值与插件名绑定。清单按插件统计工具和扩展。`prompt_providers` 是 `hooks` 中的提示扩展数，实际区块取决于步骤。技能来源通过[预设内收集](../../src/personal_agent/orchestration/skills.py)交给同一个目录。`AgentRuntime.list_tools()` 和 `AgentRuntime.execute_tool()` 使用默认主预设。[`SessionTools`](../../src/personal_agent/application/conversation/session_tools.py) 每步按轮次状态投影可用工具。子激活通过 `child_grant` 检查本地工具，远端 MCP 工具另查资源范围。[派发授权](../../src/personal_agent/orchestration/deferred_tool_access.py)还要核对父轮限制、预设和租约。结果轮只开放标记为 `result_reader` 的只读操作。

**停止与释放。** 正常退出与构造失败共用资源栈。宿主先停止所有预设接收新工具派发，再停驱动、委派执行池和后台作业。工具网关等待同步调用和策略退出，工具池等待超时后仍在运行的工作和审计写入结束，最后关闭容器。工具超时不会中断线程，插件自身须限制阻塞时间。插件可在生成器的 `finally` 中释放资源。MCP 连接由 `CoreProvider.sources()` 的资源栈关闭。

## 4. 依赖检查的权威来源与覆盖

[`scripts/check_layers.py`](../../scripts/check_layers.py) 中的 `ALLOWED_DEPENDENCIES` 定义包间允许的直接依赖。实际依赖由源码扫描得出。即使两个包已通过其他模块间接连接，新增直接导入仍须满足该表的约束。

脚本排除作为数据分发的 `bundled_skills/` 和仅剩缓存的目录，扫描包内静态 `import` 与 `from`，检查未知包、缺失包、包间循环及禁止依赖。CI 入口见 [architecture.yml](../../.github/workflows/architecture.yml)。

脚本还检查会话内部的显式导入。主循环不能导入预算实现或资源策略，步骤、请求、工具、交付与后台处理不能导入具体的 `budget_plugin` 或 `execution_resources`。第三方依赖、动态导入、事实归属和运行时调用关系需要另沿实际调用方核对。依赖调整遵循 [ARC 演进规则](../devSpec/architecture-ownership.md#8-架构基线与持续演进)。
