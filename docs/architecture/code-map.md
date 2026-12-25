# 代码地图与依赖

按要修改的行为定位直接调用方。理解设计取舍先读[整体架构](architecture-overview.md)，检查依赖方向见 [ARC](../devSpec/architecture-ownership.md)。

| 要追踪的问题 | 从这里进入 |
| --- | --- |
| 一次模型请求怎样带上角色指令、工具和历史？ | [会话主循环](#会话推进与用户交互) · [模型与上下文](#模型与上下文) |
| 哪些工具可以在同一程序中调用？ | [程序化工具调用](#程序化工具调用) · [MCP 客户端](#mcp-客户端插件) |
| 谁能委派成员、收取结果、修改任务？ | [子智能体插件](#子智能体插件) · [团队插件](#团队插件) |
| 增加能力应该改哪些装配点？ | [插件归属](#新增插件放在哪里) · [受信任模块装配](#受信任模块装配) |

## 1. 逻辑角色与实际包

下表按 [`src/personal_agent/`](../../src/personal_agent/) 中的实际包定位职责。一个业务用例可能跨多个包，关键是找到作决定和写入事实的代码。

| 包 | 当前实现与阅读入口 | 实际职责 |
| --- | --- | --- |
| `adapters` | [CLI](../../src/personal_agent/adapters/cli/main.py)、[Web](../../src/personal_agent/adapters/web/api.py)、[飞书](../../src/personal_agent/adapters/feishu/service.py) | 处理传输、认证与输入转换，调用应用层用例 |
| `plugins` | [八个核心插件的源码入口](#八个核心插件的源码入口) · [内置扩展](#新增插件放在哪里) | 按功能域放置服务和工厂，核心服务在各自包内声明生命周期 |
| `orchestration` | [`AgentService`](../../src/personal_agent/orchestration/service.py)、[`AgentRuntime`](../../src/personal_agent/orchestration/runtime.py) | 提供服务外观，装配依赖，协调会话与后台工作 |
| `application` | [Conversation](../../src/personal_agent/application/conversation/service.py)、[Artifact](../../src/personal_agent/application/artifacts/service.py) 等 | 维护业务用例、领域规则与结果契约 |
| `capabilities` | [运行时能力清单](../../src/personal_agent/capabilities/inventory.py)、[模型准入](../../src/personal_agent/capabilities/model_resolution.py)、[contracts](../../src/personal_agent/capabilities/contracts/) | 定义跨业务协议，执行模型调用准入，提供只读的能力清单 |
| `runtime` | [运行管理原语](../../src/personal_agent/runtime/run_manager.py) | 运行与租约技术协议 |
| `governance` | [`ToolRegistry`](../../src/personal_agent/governance/tool_registry.py)、[`ToolExecutor`](../../src/personal_agent/governance/registry.py)、[`ToolGateway`](../../src/personal_agent/governance/gateway.py)、[`PolicyEngine`](../../src/personal_agent/governance/policy/engine.py) | 工具执行准入、授权决定消费、限流与审计 |
| `tools` | [业务工具工厂及外部工具](../../src/personal_agent/tools/) | 工具定义和执行适配，复用业务用例及受治理网关 |
| `agents` | [`AgentGateway`](../../src/personal_agent/agents/gateway.py)、[GPT Researcher Adapter](../../src/personal_agent/agents/gpt_researcher_a2a.py) | 处理外部委派提交、子运行状态与提供方协议。父任务负责验收 |
| `infra` | [提供方协议](../../src/personal_agent/infra/model_providers/)、[存储实现](../../src/personal_agent/infra/storage/)、[工作区](../../src/personal_agent/infra/workspace/) | 实现外部协议与存储端口，模型调用的传输实现在 [llm/llm/infra](../../src/personal_agent/plugins/llm/llm/infra/) |
| `kernel` | [contracts](../../src/personal_agent/kernel/contracts/)、[共享模型](../../src/personal_agent/kernel/models.py)、[提示区块版本契约](../../src/personal_agent/kernel/contracts/prompt.py)、[配置](../../src/personal_agent/kernel/config.py) | 维护共享契约和配置。提示正文见[业务模块入口](../llm-prompts.md) |

### 八个核心插件的源码入口

[部署配置](../../src/personal_agent/kernel/config_models.py)的 `CORE_PLUGINS` 决定必装项。[`plugins/`](../../src/personal_agent/plugins/) 先按功能域分组。八个核心入口分布在 `core/`、`llm/` 和 `session/`，目录名与插件名对应，连字符写作下划线。先读 `plugin.py` 的 `PLUGIN` 声明，按工厂和服务进入实现。包初始化不注册服务。

| 插件入口 | 接着读 | 负责的边界 |
| --- | --- | --- |
| [agent](../../src/personal_agent/plugins/core/agent/plugin.py) | [登记](../../src/personal_agent/plugins/core/agent/registry.py) · [激活](../../src/personal_agent/plugins/core/agent/lifecycle.py) | 发布驱动工厂，管理身份、事件与释放 |
| [agent-loop](../../src/personal_agent/plugins/core/agent_loop/plugin.py) | [唤醒](../../src/personal_agent/plugins/core/agent_loop/host/coordinator.py) · [推进](../../src/personal_agent/plugins/core/agent_loop/turn_loop.py) · [步骤请求](../../src/personal_agent/plugins/core/agent_loop/requests.py) | 安装驱动，处理输入、等待、恢复与下一步 |
| [tools](../../src/personal_agent/plugins/core/tools/plugin.py) | [会话绑定](../../src/personal_agent/plugins/core/tools/session_tools.py) · [步骤](../../src/personal_agent/plugins/core/tools/step.py) · [批次](../../src/personal_agent/plugins/core/tools/batch.py) | 约束可用工具，派发和结算调用。具体工具在 [业务工具包](../../src/personal_agent/tools/)，通用执行策略在 [governance](../../src/personal_agent/governance/) |
| [llm](../../src/personal_agent/plugins/llm/llm/plugin.py) | [驱动绑定](../../src/personal_agent/plugins/llm/llm/driver_models.py) · [准备与恢复](../../src/personal_agent/plugins/llm/llm/infra/runtime.py) · [生成](../../src/personal_agent/plugins/llm/llm/infra/generation.py) · [结构化修复](../../src/personal_agent/plugins/llm/llm/infra/instructions.py) | 准备单次调用，解码原件。独立安装[提供方](../../src/personal_agent/plugins/llm/providers/)和[重试策略](../../src/personal_agent/plugins/llm/retry.py) |
| [system-prompt](../../src/personal_agent/plugins/core/system_prompt/plugin.py) | [主指令](../../src/personal_agent/plugins/core/system_prompt/instructions.py) · [区块协议](../../src/personal_agent/plugins/core/system_prompt/sections.py) · [组装](../../src/personal_agent/plugins/core/system_prompt/assembly.py) | 管理指令组装。预设内容由[提示贡献方](../../src/personal_agent/plugins/context/instructions.py)提供 |
| [session-data](../../src/personal_agent/plugins/core/session_data/plugin.py) | [修订](../../src/personal_agent/plugins/core/session_data/journal.py) · [扩展记录](../../src/personal_agent/plugins/core/session_data/records.py) · [提交](../../src/personal_agent/plugins/core/session_data/commits.py) | 在[存储契约](../../src/personal_agent/plugins/core/session_data/storage.py)上实现[轮次事务](../../src/personal_agent/plugins/core/session_data/transactions.py)、输入接收、[规划与模型步骤](../../src/personal_agent/plugins/core/session_data/steps.py)。[JSONL 后端](../../src/personal_agent/plugins/session/session_persistence_jsonl/plugin.py)独立提供实现 |
| [session-store](../../src/personal_agent/plugins/core/session_store/plugin.py) | [活跃会话](../../src/personal_agent/plugins/core/session_store/store.py) · [消息视图契约](../../src/personal_agent/plugins/core/session/surface.py) · [回放](../../src/personal_agent/plugins/core/session_store/surface.py) | 在部署作用域登记会话，管理写入租约和关闭，按冻结分支派生只读消息视图 |
| [session-projection](../../src/personal_agent/plugins/session/session_projection/plugin.py) | [注册](../../src/personal_agent/plugins/session/session_projection/registry.py) · [状态](../../src/personal_agent/plugins/session/session_projection/state.py) · [重放](../../src/personal_agent/plugins/session/session_projection/replay.py) | 根据已提交记录恢复派生状态，支持订阅与缓存 |

### 新增插件放在哪里

**先选功能域，再选装配范围。** 只有所有部署都依赖的基础服务才进入 `CORE_PLUGINS`。默认开启、可关闭或可替换的插件都属于扩展。目录说明代码做什么，配置决定运行时启用哪些服务。

| 需求 | 源码位置 | 选择方式 |
| --- | --- | --- |
| 新增模型提供方或调整重试 | [提供方工厂和实现](../../src/personal_agent/plugins/llm/providers/) · [重试](../../src/personal_agent/plugins/llm/retry.py) | `model_plugins` |
| 新增会话存储后端 | [session](../../src/personal_agent/plugins/session/) 下与 [JSONL](../../src/personal_agent/plugins/session/session_persistence_jsonl/plugin.py) 并列 | `session_persistence` 单选 |
| 注册工具执行策略 | [策略实现](../../src/personal_agent/governance/default_tool_policies.py) · [工具基础扩展声明](../../src/personal_agent/plugins/catalog.py) | `tool_plugins` |
| 增加提示、技能或历史策略 | [context](../../src/personal_agent/plugins/context/) | `plugins` 与具体预设 |
| 增加子智能体、通信或团队能力 | [subagent](../../src/personal_agent/plugins/subagent/) | `plugins` 与具体预设 |
| 接入命令、作业或实验 | [execution](../../src/personal_agent/plugins/execution/) | `plugins` 与具体预设 |
| 接入 MCP 服务 | [mcp/client/plugin.py](../../src/personal_agent/plugins/mcp/client/plugin.py) · [插件内分工](../adr/0119-mcp-client.md) | `mcp` 扩展与具体预设 |
| 调整工作区隔离与子级访问 | [sandbox](../../src/personal_agent/plugins/sandbox/) 下的四个[沙箱插件](#工作区与作业) | [宿主装配](../../src/personal_agent/orchestration/plugin_loader.py)统一安装 `SANDBOX_HOST`，预设不能替换授权边界。部署提供工作区，预设只选工具 |
| 增加文件、网页、产物或工作区工具 | [workspace](../../src/personal_agent/plugins/workspace/) | `plugins` 与具体预设 |
| 读取原件与操作工作区文件 | [tool_fs/plugin.py](../../src/personal_agent/plugins/workspace/tool_fs/plugin.py) 注册读取、写入与编辑 | 预设独立选择 `tool-fs`。两项插件共用[文件操作声明](../../src/personal_agent/plugins/workspace/file_actions.py) |
| 检索授权原件与工作区文件 | [tool_fs_search/plugin.py](../../src/personal_agent/plugins/workspace/tool_fs_search/plugin.py) 装配[随包引擎](../../src/personal_agent/plugins/workspace/tool_fs_search/ripgrep.py)，独立注册原件与[工作区](../../src/personal_agent/application/conversation/workspace_file_tools.py)搜索，复用[原件读取边界](../../src/personal_agent/application/conversation/local_tools.py)和[命中分页](../../src/personal_agent/application/conversation/file_search.py) | 预设独立选择 `tool-fs-search`。[搜索契约](../adr/0024-plain-source-tools-and-inline-citations.md#文件搜索插件与引擎交付) |
| 增加目标、交互控制或预算 | [interaction](../../src/personal_agent/plugins/interaction/) | `plugins` 与具体预设 |

内置扩展在对应功能域编写工厂，在 [`catalog.py`](../../src/personal_agent/plugins/catalog.py) 的 `EXTENSIONS` 注册。单个装配模块即可表达时直接使用 `<功能域>/<名称>.py`。有独立协作者时使用 `<功能域>/<名称>/plugin.py`，将协作者放在同包。全新功能域可在 `plugins/` 下新增目录。独立发布的第三方包通过 [`personal_agent.plugins` 入口](../env.md#运行时插件) 提供 `Plugin`，无需修改内置清单。

**装配顺序。** [内置清单](../../src/personal_agent/plugins/catalog.py)分别登记核心服务和扩展。[加载器](../../src/personal_agent/orchestration/plugin_loader.py)按部署配置选择内置声明或外部入口，重名或缺项时拒绝启动。[容器](../../src/personal_agent/orchestration/providers.py)分别装配宿主与预设服务。扩展声明使用 [Plugin 和 PluginContribution](../../src/personal_agent/orchestration/plugin_api.py)。

**目录与分层。** 插件包中的 `plugin.py`、`host.py` 和 `host/` 负责装配，`infra/` 实现适配器。MCP 客户端的 `source.py`、`tools.py` 和 `results.py` 属于工具适配层，插件内其余实现属于应用层。功能域下的单文件入口负责装配。模型提供方和重试策略按基础设施层检查。各层沿用下文的依赖检查。业务用例和共享的会话事实留在 `application/`，跨层的模型、工具和身份契约仍从 `capabilities/`、`kernel/` 读取。

### 程序化工具调用

[工具注册插件](../../src/personal_agent/plugins/execution/ptc/plugin.py)按本步操作提供[程序调用指令](../../src/personal_agent/plugins/execution/ptc/instructions.py)，生成 `run_code` 和 [TypeScript 声明](../../src/personal_agent/plugins/execution/ptc/sdk.py)。[子调用调度](../../src/personal_agent/plugins/execution/ptc/dispatch.py)通过[派发审计](../../src/personal_agent/plugins/execution/ptc/audit.py)记录程序内部调用，通过[工具执行器](../../src/personal_agent/plugins/core/tools/execution.py)复用原生参数绑定、权限、持久受理与网关。[Node 运行时](../../src/personal_agent/plugins/execution/ptc_runtime_node/)负责隔离程序，超限回执交给 `tool-result-spill` 保存。[设计与恢复边界](../adr/0125-ptc.md) · [部署配置](../env.md#运行时插件)

### MCP 客户端插件

扩展名为 `mcp`，入口在 [plugins/mcp/client/plugin.py](../../src/personal_agent/plugins/mcp/client/plugin.py)。下图中箭头从调用方指向直接依赖。部署容器为盘点和工作区审批提供同一组来源，未启用时为空。预设通过 `PLUGIN` 取得加载器和已授权目录。共享的[选择回执与目录契约](../../src/personal_agent/kernel/contracts/mcp.py)不依赖客户端实现。

```mermaid
flowchart LR
    subgraph Client["plugins/mcp/client"]
        Entry["plugin.py"] --> Load["loading.py"]
        Entry --> Source["source.py"]
        Source --> Mapping["tools.py"]
        Mapping --> Output["results.py"]
        Source --> RPC["infra/rpc.py"]
        RPC --> Wire["infra/transport.py"]
    end
    Host["orchestration/providers.py"] --> Entry
    Catalog["plugins/catalog.py"] --> Entry
    Mapping --> Base["tools/base.py"]
    Output --> Contract["kernel/contracts/tool_result.py"]
    Receipt["plugins/core/tools/results.py"] --> Contract
```

[分层检查](../../scripts/check_layers.py)限制产品包从外部直接导入客户端内部实现。组合根和内置清单访问插件入口，盘点和审批通过来源访问当前绑定。评测环境的独立 MCP 客户端直接使用协议适配器，不取得生产会话的权限。[设计与验收](../adr/0119-mcp-client.md)

## 2. 从功能进入代码

先查修改目标所在的用例和直接协作者。涉及共享服务、预设或资源释放时，再查[装配关系](#3-正式入口与装配)。

[会话推进](#会话推进与用户交互) · [模型与上下文](#模型与上下文) · [工具与委派](#工具与委派) · [工作区与作业](#工作区与作业) · [观察与诊断](#观察与诊断) · [事件与扩展](#事件与扩展)

### 会话推进与用户交互

| 修改目标 | 主要入口与直接协作者 | 详细契约 |
| --- | --- | --- |
| 会话输入与收件箱 | [Web 路由](../../src/personal_agent/adapters/web/routes/session_inputs.py)、[输入契约](../../src/personal_agent/application/conversation/session_inbox.py)、[接收与领取](../../src/personal_agent/plugins/core/session_data/inputs.py)、[投递状态](../../src/personal_agent/plugins/core/session_data/persisted/inbox.py)、[循环收件箱](../../src/personal_agent/plugins/core/agent_loop/host/inbox.py)、[唤醒调度](../../src/personal_agent/plugins/core/agent_loop/host/coordinator.py)、[会话仲裁](../../src/personal_agent/plugins/core/agent_loop/host/drive.py) | 同轮补充绑定目标轮次，领取时登记所接续的步骤。后续任务排队开启新轮。[ADR 0067](../adr/0067-web-session-input-inbox.md) |
| 对话历史、Turn 与 Step | [`ConversationService.respond`](../../src/personal_agent/application/conversation/service.py)、[`InteractionTrace` 与 `ModelDecisionRecord`](../../src/personal_agent/application/conversation/models.py)、[`SessionData`](../../src/personal_agent/plugins/core/session_data/journal.py)、[`PersistedSessions`](../../src/personal_agent/plugins/core/session_data/persisted/persistence.py)、[原生历史](../../src/personal_agent/application/conversation/model_history.py) | [会话管理](../../src/personal_agent/plugins/core/session_store/store.py)按主体和会话取得写锁并拼接已交付历史。[只读查询](../../src/personal_agent/plugins/core/session_data/persisted/reader.py)按轮次与修订读取。[会话坐标](core-architecture-current-state.md#32-会话运行与主决策的现状) |
| 对话决策、执行与交付 | [入口](../../src/personal_agent/application/conversation/service.py)、[主循环](../../src/personal_agent/plugins/core/agent_loop/turn_loop.py)、[步骤请求](../../src/personal_agent/plugins/core/agent_loop/requests.py)、[模型决策](../../src/personal_agent/plugins/core/agent_loop/model_decision.py)、[工具批次](../../src/personal_agent/plugins/core/tools/batch.py)、[步骤提交](../../src/personal_agent/plugins/core/agent_loop/step_settlement.py)、[交付](../../src/personal_agent/application/conversation/final_delivery.py) | [职责与依赖](core-architecture-current-state.md#31-会话主循环的职责) · [运行链](../topics/runtime.md) |
| 对话预算治理 | [资源策略契约](../../src/personal_agent/application/conversation/resource_policy.py)、[运行约束](../../src/personal_agent/application/conversation/execution_resources.py)、[可选预算插件](../../src/personal_agent/plugins/interaction/budget.py)、[插件注册](../../src/personal_agent/plugins/catalog.py)、[执行时间](../../src/personal_agent/application/conversation/execution_time.py) | 累计模型额度由根预设选择的插件提供。Bash 授权约束进程资源。步骤、模型请求、工具执行与共享任务消费同步决定。[ADR 0088](../adr/0088-budget-plugin.md) |
| 会话控制工具 | [步骤绑定](../../src/personal_agent/plugins/core/tools/step.py)、[本地控制](../../src/personal_agent/plugins/core/tools/control_tools.py)、[Plan Mode](../../src/personal_agent/application/conversation/plan_mode.py)、[Todo](../../src/personal_agent/application/conversation/todo.py)、[插件装配](../../src/personal_agent/orchestration/plugin_api.py) | Plan 保存审阅状态，Todo 保存进度。[审阅与进度协议](../adr/0075-plan-mode-and-todo.md) |
| 原生工具声明 | [本步工具范围](../../src/personal_agent/plugins/core/tools/session_tools.py)、[构造与分支绑定](../../src/personal_agent/plugins/core/tools/requests.py)、[动态角色候选](../../src/personal_agent/plugins/subagent/dynamic_role/plugin.py)及[对应指令](../../src/personal_agent/plugins/subagent/dynamic_role/instructions.py) | 工具插件把约束随动作发送，应用层解码提议。见 [ADR 0120](../adr/0120-tool-declarations.md) |
| 用户交互 | [问题记录](../../src/personal_agent/application/conversation/user_questions.py)、[交互投影](../../src/personal_agent/application/conversation/interaction_views.py)、[Web 路由](../../src/personal_agent/adapters/web/routes/session_turns.py) | 按请求绑定原轮和答复。[ADR 0077](../adr/0077-conversation-user-interactions.md) |
| 单次工具审批与续跑 | [审批插件](../../src/personal_agent/plugins/interaction/user_approval.py) · [工具受理](../../src/personal_agent/plugins/core/tools/execution.py) · [普通 MCP 命令](../../src/personal_agent/application/conversation/mcp_approvals.py)、[Conversation 工作区用例](../../src/personal_agent/application/conversation/workspace_changes.py)、[部署装配](../../src/personal_agent/plugins/workspace/changes.py) | [工具审批](../adr/0126-user-approval.md) · [用户交互](../adr/0077-conversation-user-interactions.md) · [工作区授权](../adr/0076-session-workspace-sandbox.md) |
| 答复候选与交付 | [回答内容](../../src/personal_agent/application/conversation/answer_results.py)、[交付检查](../../src/personal_agent/application/conversation/final_delivery.py)、[提交守卫](../../src/personal_agent/plugins/core/session_data/journal.py) | 普通正文形成 `FinalMessage` 候选。新补充可以阻止终答提交。[主循环](core-architecture-current-state.md#31-会话主循环的职责) |
| 可选会话 Goal | [会话服务](../../src/personal_agent/application/conversation/session_goal.py)、[三个原生工具](../../src/personal_agent/application/conversation/session_goal_tools.py)、[目标存储](../../src/personal_agent/plugins/core/session_data/persisted/goal.py)、[目标插件](../../src/personal_agent/plugins/interaction/goal.py) | `command-goal` 与 `tool-goal` 共用服务，[循环调度器](../../src/personal_agent/plugins/core/agent_loop/host/scheduler.py)统一唤醒会话。见 [ADR 0066](../adr/0066-session-goal.md)。 |

### 模型与上下文

| 修改目标 | 主要入口与直接协作者 | 详细契约 |
| --- | --- | --- |
| 会话选择主模型 | [llm 插件](../../src/personal_agent/plugins/llm/llm/plugin.py)、[会话用例](../../src/personal_agent/plugins/llm/llm/session_model.py)、[路由目录](../../src/personal_agent/plugins/llm/llm/infra/catalog.py)、[调用准备](../../src/personal_agent/plugins/llm/llm/infra/runtime.py)、[驱动绑定](../../src/personal_agent/plugins/llm/llm/driver_models.py)、[Web 路由](../../src/personal_agent/adapters/web/routes/session_models.py) | 步骤在首次测算前固定选择，[一次性句柄](../../src/personal_agent/plugins/llm/llm/infra/prepared_call.py)共用测量与首次发送的适配器。[ADR 0072](../adr/0072-session-model-selection.md) |
| 系统指令与步骤信息 | [区块、作用域和变量](../../src/personal_agent/plugins/core/system_prompt/sections.py)、[预设指令和时间](../../src/personal_agent/plugins/context/instructions.py)、[系统提示组装器](../../src/personal_agent/plugins/core/system_prompt/assembly.py) | `SessionTools` 捕获动作，`SystemPrompt` 为驱动绑定提供方。每步按作用域选择区块，窗口恢复从[原请求位置](../../src/personal_agent/application/conversation/history_models.py)读取已登记正文。[组合顺序和来源](../context/systemPrompt.md) |
| Context 与来源读取 | Conversation 内的 [决策请求构造](../../src/personal_agent/plugins/core/agent_loop/decision_request.py)、[Context 物化](../../src/personal_agent/application/conversation/context_materialization.py)、[来源读取](../../src/personal_agent/application/conversation/source_reading.py)、[回执投影](../../src/personal_agent/application/conversation/interaction_projection.py) | 决策请求构造器将指令、历史、反馈和本步声明组合为模型请求，登记来源和计量。[Context Engineering](../topics/context-engineering.md) |
| 会话历史及授权 | [任务历史](../../src/personal_agent/application/conversation/analysis_tasks.py)、[资源投影](../../src/personal_agent/application/conversation/resource_projection.py) | [任务文件投影](../../src/personal_agent/application/conversation/task_files.py)由 Journal 核实本地委派关系，向读、搜与 Bash 提供同一批文件。通用工具与编辑沿用当前分支授权。 |
| 模型请求 Hook 与历史读取 | [请求 Hook](../../src/personal_agent/application/conversation/request_hooks.py)、[历史读取](../../src/personal_agent/application/conversation/model_history.py)、[插件声明](../../src/personal_agent/plugins/catalog.py)、[压缩工厂](../../src/personal_agent/application/conversation/history_compaction.py) | 主、子驱动按各自预设的 `history` 贡献独立绑定压缩器，按需注入回执裁剪策略。[准备与恢复](hooks.md#模型请求准备与历史压缩) · [历史压力证据](../adr/0038-history-compaction-before-natural-pressure.md#2026-10-25-longds补充证据) |
| 原生消息及动作模型接口 | [`model_actions.py`](../../src/personal_agent/application/conversation/model_actions.py)、[`answer_results.py`](../../src/personal_agent/application/conversation/answer_results.py)、[`ModelActionDefinition`](../../src/personal_agent/capabilities/contracts/model.py) | 工具调用优先于同一响应中的正文。无效调用不能改作正文交付。见 [ADR 0045](../adr/0045-native-intent-loop-and-recorded-model-output.md) |
| 原生工具历史续接 | [`model_history.py`](../../src/personal_agent/application/conversation/model_history.py)、[回执投影](../../src/personal_agent/application/conversation/interaction_projection.py)、[模型调用记录](../../src/personal_agent/plugins/core/session_data/model_invocations.py) | 按原请求位置恢复可见的调用和回执。[ADR 0042](../adr/0042-native-model-tool-continuation.md) |
| 模型协议、提供方与重试 | [模型生成](../../src/personal_agent/plugins/llm/llm/infra/generation.py)、[协议与原件恢复](../../src/personal_agent/plugins/llm/llm/infra/chat_protocol.py)、[模型观测](../../src/personal_agent/plugins/llm/llm/infra/observation.py)、[单次传输](../../src/personal_agent/plugins/llm/llm/infra/sdk.py)、[Provider 策略与错误解释](../../src/personal_agent/infra/model_providers/)、[重试插件](../../src/personal_agent/plugins/llm/retry.py)、[物理派发执行器](../../src/personal_agent/plugins/llm/llm/infra/dispatch.py)、[模型失败契约](../../src/personal_agent/capabilities/contracts/model_failure.py)、[单次等待计时器](../../src/personal_agent/plugins/llm/llm/infra/timeout.py)、[请求内 HTTP 诊断](../../src/personal_agent/plugins/llm/llm/infra/http_transport.py) | [调用顺序与恢复](cross-cutting.md#2-模型调用的实际组合) |
| 模型响应登记与恢复 | [调用协调](../../src/personal_agent/plugins/core/agent_loop/model_calls.py)、[模型调用记录](../../src/personal_agent/plugins/core/session_data/model_invocations.py)、[文件原件](../../src/personal_agent/plugins/session/session_persistence_jsonl/infra/model_originals.py) | 原件适配器保存请求与响应，调用记录组件凭已提交引用恢复并登记用量。[ADR 0045](../adr/0045-native-intent-loop-and-recorded-model-output.md) |

### 子智能体插件

[部署目录](../../src/personal_agent/plugins/catalog.py)为委派预设安装以下服务。预设仍逐项授予模型工具。身份、恢复与验收见 [ADR 0122](../adr/0122-subagent-runtime.md)。

| 插件名与源码目录 | 责任 |
| --- | --- |
| [subagent](../../src/personal_agent/plugins/subagent/subagent/) | `runtime` 负责派工和续发，`provider` 管理受信实现与成员绑定，`scheduler` 管理租约及回送，`projections` 恢复目录和活动，`members` 解析成员身份并校验可见范围。`contracts` 提供共享协议 |
| [subagent-spawn](../../src/personal_agent/plugins/subagent/subagent_spawn/) | 将持久化激活转换为 [ChildRequest](../../src/personal_agent/plugins/core/agent/plugin.py)，经 Agents.child 创建驱动，逐步核对执行权限。核心插件不读取子任务表或导入子智能体插件 |
| [subagent-external](../../src/personal_agent/plugins/subagent/subagent_external/) | 单次外部提交、查询、取消和不确定结果通过 AgentGateway 处理 |
| [delegation](../../src/personal_agent/plugins/subagent/delegation/) | 启动、续发、关闭和指定结果等待，按本步可见操作选择[协作提示](../../src/personal_agent/plugins/subagent/delegation/guidance.py)。[团队插件](../../src/personal_agent/plugins/team/tool_agent_team/plugin.py)直接贡献看板指令和所需操作集合 |
| [dynamic-role](../../src/personal_agent/plugins/subagent/dynamic_role/) | 在本预设屏蔽普通启动，提供动态角色工具、分工指导与候选工具范围 |
| [agent-communication](../../src/personal_agent/plugins/subagent/agent_communication/) | 提供成员发现、等待和同伴消息通道 |
| [gpt-researcher](../../src/personal_agent/plugins/subagent/gpt_researcher/) | 注册外部成员适配器 |

### 团队插件

部署和预设通过[插件清单](../../src/personal_agent/plugins/catalog.py)选择入口。插件名中的连字符在 Python 包名中写作下划线。部署选板和子会话授权共用[预设判据](../../src/personal_agent/plugins/team/access.py)。[分工依据与验证](../adr/0078-agent-teams.md)

| 插件入口 | 职责和直接协作者 |
| --- | --- |
| [agent-team](../../src/personal_agent/plugins/team/agent_team/plugin.py) | 从[成员目录](../../src/personal_agent/plugins/subagent/subagent/members.py)取得当前身份和可改派成员。[服务](../../src/personal_agent/plugins/team/agent_team/service.py)协调[任务契约](../../src/personal_agent/plugins/team/agent_team/contracts.py)、[状态转换](../../src/personal_agent/plugins/team/agent_team/task_board.py)和 [SQLite 日志](../../src/personal_agent/plugins/team/agent_team/infra/sqlite_journal.py) |
| [tool-agent-team](../../src/personal_agent/plugins/team/tool_agent_team/plugin.py) | 按预设授权提供[四个任务工具](../../src/personal_agent/plugins/team/tool_agent_team/tools.py)和协作指导。与成员工具共用[工具声明](../../src/personal_agent/application/conversation/tools/collaboration.py)，通过服务调用任务板 |

### 工具与委派

| 修改目标 | 主要入口与直接协作者 | 详细契约 |
| --- | --- | --- |
| 工具范围与成员授权 | [会话工具](../../src/personal_agent/plugins/core/tools/session_tools.py)、[委派工具](../../src/personal_agent/plugins/subagent/delegation/start.py)、[授权检查](../../src/personal_agent/orchestration/deferred_tool_access.py)、[预设角色](../../src/personal_agent/orchestration/agent_roles.py) | [服务绑定与准入](#受信任模块装配) · [子会话授权](../adr/0092-child-tool-access.md) |
| 工具与委派接入 | [`ToolExecutor`](../../src/personal_agent/governance/registry.py)、[`ToolGateway`](../../src/personal_agent/governance/gateway.py)、[`AgentGateway`](../../src/personal_agent/agents/gateway.py)、[Conversation Port](../../src/personal_agent/application/conversation/ports.py) | [工具专题](../topics/tools.md)、[A2A 链路](../workflow/gpt-researcher-a2a-workflow.md) |
| 工具准入与轮次执行记录 | [步骤组装](../../src/personal_agent/plugins/core/tools/step.py)、[文件来源](../../src/personal_agent/application/conversation/file_tools.py)、[持久策略索引](../../src/personal_agent/plugins/core/tools/durable_tools.py)、[各工具策略](../../src/personal_agent/application/conversation/tools/)、[工具准入](../../src/personal_agent/plugins/core/tools/admission.py)、[结果预算](../../src/personal_agent/plugins/core/tools/results.py)、[派发与恢复](../../src/personal_agent/plugins/core/tools/execution.py) | 准入核对原绑定和本轮约束。各策略在受理时冻结所需输入。[装配决定](../adr/0083-tool-contributions.md) |
| 持久工具回执 | [Artifact](../../src/personal_agent/application/conversation/artifact_records.py)、[Bash](../../src/personal_agent/application/conversation/bash_records.py)、[工作区](../../src/personal_agent/application/conversation/workspace_records.py)、[实验](../../src/personal_agent/application/conversation/experiment_records.py)、[MCP](../../src/personal_agent/application/conversation/mcp_records.py) | [持久请求](../../src/personal_agent/application/conversation/records/)按操作保存命令、派发与回执。[会话职责决定](../adr/0054-session-run-step-journal.md#存储启用与验收) |
| MCP 发现、映射与关闭 | [MCP 来源](../../src/personal_agent/plugins/mcp/client/source.py)、[单工具转换](../../src/personal_agent/plugins/mcp/client/tools.py)、[回执](../../src/personal_agent/plugins/mcp/client/results.py)、[客户端](../../src/personal_agent/plugins/mcp/client/infra/rpc.py)、[按需加载](../../src/personal_agent/plugins/mcp/client/loading.py) | [步骤绑定和目录生命周期 ADR](../adr/0060-tool-binding-and-mcp-source.md) |
| 技能发现与加载 | [技能包读取](../../src/personal_agent/infra/skill_files.py)、[作用域选择](../../src/personal_agent/application/conversation/skills.py)、[按名加载](../../src/personal_agent/tools/load_skill.py)、[技能装配](../../src/personal_agent/plugins/context/skills.py) | 按作用域选包，Journal 记录加载结果，Artifact 保留字节。Bash 从成功回执冻结只读输入。[技能契约](../context/skill.md) |
| 网页搜索和正文读取 | [供应商选择](../../src/personal_agent/plugins/workspace/web.py)、[搜索与读取端口](../../src/personal_agent/application/capture/ports.py)、[网络实现](../../src/personal_agent/infra/web/)、[`CaptureService`](../../src/personal_agent/application/capture/service.py) | 按部署注入搜索与正文提供方。长结果保存为文件，续读时检查权限。[网页来源正文保留与重读](../topics/context-engineering.md#网页来源正文保留与重读) |
| 子会话与后台回送 | [子会话](../../src/personal_agent/plugins/subagent/subagent/runtime.py)、[延迟工作授权](../../src/personal_agent/application/conversation/deferred_authorization.py)、[子会话接纳](../../src/personal_agent/application/conversation/deferred_runtime.py)、[Bash 作业](../../src/personal_agent/application/bash_execution/background.py)、[结果收件和领取](../../src/personal_agent/plugins/core/session_data/deferred_journal.py)、[会话仲裁](../../src/personal_agent/plugins/core/agent_loop/host/drive.py) | 按父轮授权占用并发名额，按[各自用量](../adr/0100-child-activation.md)检查预算，记录原轮、同源目标轮或独立结果轮的领取。[ADR 0064](../adr/0064-continuable-agents-and-background-results.md) |
| 成员通信 | [通信装配](../../src/personal_agent/plugins/subagent/agent_communication/plugin.py)、[成员工具](../../src/personal_agent/plugins/subagent/agent_communication/members.py)、[通信服务](../../src/personal_agent/plugins/subagent/agent_communication/channel.py)、[消息契约](../../src/personal_agent/application/conversation/team_messaging.py)、[收件箱](../../src/personal_agent/plugins/core/session_data/persisted/context_inbox.py) | 通信插件提供成员发现、等待和同伴消息通道。运行中的成员从收件箱领取消息，空闲成员由委派服务受理新激活。 |
| 团队任务板 | [团队插件](#团队插件) | 查询任务、改派与更新任务修订。成员消息与任务更新独立。 |

### 工作区与作业

| 修改目标 | 主要入口与直接协作者 | 详细契约 |
| --- | --- | --- |
| 文件与 Bash 的选择 | [文件插件](../../src/personal_agent/plugins/workspace/tool_fs/plugin.py)、[搜索插件](../../src/personal_agent/plugins/workspace/tool_fs_search/plugin.py)、[文件操作声明](../../src/personal_agent/plugins/workspace/file_actions.py)、[Bash 插件](../../src/personal_agent/plugins/execution/bash.py) | [适用条件](../context/tool.md#文件和-bash-的选择)。原生工具和 [PTC SDK](../../src/personal_agent/plugins/execution/ptc/sdk.py)共用步骤声明 |
| 会话授权与任务盘 | [sandbox-policy](../../src/personal_agent/plugins/sandbox/sandbox_policy/plugin.py)、[策略](../../src/personal_agent/plugins/sandbox/sandbox_policy/policy.py)、[会话操作](../../src/personal_agent/plugins/sandbox/sandbox_policy/host.py) | [工作区契约](../../src/personal_agent/application/workspace/sandbox.py)定义目录身份及可写范围。[会话存储](../../src/personal_agent/plugins/core/session_data/persisted/sandbox.py)保存选择和修订，派发在锁内重验。切换与关闭需独占。[沙箱 ADR](../adr/0076-session-workspace-sandbox.md) |
| 本地隔离 | [sandbox-local](../../src/personal_agent/plugins/sandbox/sandbox_local/plugin.py)、[会话锁](../../src/personal_agent/plugins/sandbox/sandbox_local/infra/leases.py)、[Bubblewrap](../../src/personal_agent/plugins/sandbox/sandbox_local/infra/bubblewrap.py) | 依照[部署](../../src/personal_agent/infra/workspace/deployment.py)绑定[物理目录](../../src/personal_agent/infra/workspace/directories.py)，负责进程隔离与目录挂载 |
| Bash 沙箱接入 | [bash-sandbox](../../src/personal_agent/plugins/sandbox/bash_sandbox/plugin.py)、[委托与派发](../../src/personal_agent/plugins/sandbox/bash_sandbox/access.py) | 核对授权会话与当前激活，把进程隔离端口交给原生后端。独立子进程共享获准目录，各自使用临时目录 |
| 文件沙箱接入 | [fs-sandbox](../../src/personal_agent/plugins/sandbox/fs_sandbox/plugin.py) | 将已接纳目标绑定到物理目录。多写者共享目录的原生写入只准新建，受保护的写入先确认 Bash 已退出 |
| 工作区文件读写 | [文件服务](../../src/personal_agent/application/workspace/files.py)、[Conversation 文件分支](../../src/personal_agent/application/conversation/workspace_file_tools.py)、[本地适配器](../../src/personal_agent/infra/workspace/files.py) | [tool-fs 插件](../../src/personal_agent/plugins/workspace/tool_fs/plugin.py)装配读取、原生写入与精确编辑。后两项共用[受理策略](../../src/personal_agent/application/conversation/tools/workspace.py)和[命令记录](../../src/personal_agent/application/conversation/workspace_records.py)，由本地适配器补建目录和原子发布。[权限与恢复](../adr/0076-session-workspace-sandbox.md#原生工作区写入) |
| 共享程序产物及用户文件 | [`ArtifactService`](../../src/personal_agent/application/artifacts/service.py)、[文本坐标](../../src/personal_agent/application/artifacts/text_coordinates.py)、[认证内容路由](../../src/personal_agent/adapters/web/routes/artifacts.py) | 产物服务保存字节和不可变引用。文件工具从获准集合解析 `file_path`，下载时复核权限。 |
| Bash 命令执行 | [装配与后台作业](../../src/personal_agent/plugins/execution/bash.py)、[会话释放](../../src/personal_agent/application/bash_execution/lifecycle.py)、[输入投影](../../src/personal_agent/application/conversation/resource_projection.py)、[执行协调](../../src/personal_agent/application/bash_execution/service.py)、[只读输入物化](../../src/personal_agent/infra/bash_execution/inputs.py)、[命令执行与恢复](../../src/personal_agent/infra/bash_execution/backend.py) | [执行端口](../../src/personal_agent/application/bash_execution/ports.py)接收冻结命令派生的执行规格。执行后端使用隔离后的命令行并保存退出码及输出。[原生执行](../adr/0056-bash-workspace.md) |
| 后台作业 | [作业工具](../../src/personal_agent/tools/jobs.py)、[回执呈现](../../src/personal_agent/application/conversation/tools/jobs.py)、[工作者与控制](../../src/personal_agent/application/bash_execution/background.py)、[持久化](../../src/personal_agent/infra/bash_execution/jobs.py) | 组合根把提交端口交给 Bash，把控制端口交给作业工具。工作者核对原命令、执行或对账并投递版本。主动取回的版本随观察提交。[ADR 0086](../adr/0086-capability-records.md) |
| 检索实验与候选程序执行 | [实验用例](../../src/personal_agent/application/retrieval_experiment/service.py)、[外层 Docker](../../src/personal_agent/infra/retrieval_experiment/backend.py)、[唯一引擎](../../src/personal_agent/infra/retrieval_experiment/controller.py)、[插件装配](../../src/personal_agent/plugins/execution/experiment.py) | 预设选择实验工具与交付检查。实验服务负责评分、冻结和终态。[研究 Spec](../optimization/to_verify/knowledge-decision-delivery.md) |
| 研究实验完成与恢复 | [领域交付](../../src/personal_agent/application/conversation/research_delivery.py)、[实验校验](../../src/personal_agent/application/retrieval_experiment/delivery.py) | 结合 `SubmittedFinal`、实际执行和原件引用检查交付。[离线复现](../../src/personal_agent/infra/retrieval_experiment/reproduction.py)独立读取实验记录。 |

### 观察与诊断

| 修改目标 | 主要入口与直接协作者 | 详细契约 |
| --- | --- | --- |
| 会话投影注册和重建 | [提交契约](../../src/personal_agent/plugins/core/session_data/commits.py)、[注册表](../../src/personal_agent/plugins/session/session_projection/registry.py)、[宿主装配](../../src/personal_agent/plugins/session/session_projection/plugin.py) | 插件声明[状态](../../src/personal_agent/plugins/session/session_projection/state.py)，订阅每次提交的变化。[增量读取](../../src/personal_agent/plugins/session/session_projection/replay.py)按键恢复[检查点](../../src/personal_agent/plugins/session/session_persistence_jsonl/infra/projection_cache.py)。[ADR 0111](../adr/0111-projection-recovery.md) |
| 业务投影与消费 | [Agent](../../src/personal_agent/plugins/core/agent/projections.py)、[主循环](../../src/personal_agent/plugins/core/agent_loop/projections.py)、[会话存储](../../src/personal_agent/plugins/core/session_store/projections.py) | 各插件声明并读取自己的状态。[Web 装配](../../src/personal_agent/plugins/api/session_controller/host.py)组合观察帧。历史只读轮次，生命周期按页保留不同修订。[ADR 0121](../adr/0121-projection-owners.md) |
| 工具回执与历史裁剪 | [结果落盘](../../src/personal_agent/plugins/context/tool_result_spill/plugin.py) · [历史装配](../../src/personal_agent/plugins/context/history/plugin.py) · [裁剪插件](../../src/personal_agent/plugins/context/compaction_tool_result_pruner/plugin.py) · [裁剪策略](../../src/personal_agent/plugins/context/compaction_tool_result_pruner/policy.py) | 回执保留原件。策略按[可见结果契约](../../src/personal_agent/application/conversation/history_tool_pruning.py)生成替换，历史服务在达压或超窗时提交并重测。见[上下文管理](../context/context-management.md) |
| 可替换的会话存储 | [session-persistence-jsonl](../../src/personal_agent/plugins/session/session_persistence_jsonl/plugin.py) · [日志契约](../../src/personal_agent/plugins/core/session_data/persisted/logs.py) · [按会话追加](../../src/personal_agent/plugins/session/session_persistence_jsonl/infra/log.py) · [存储实现](../../src/personal_agent/plugins/core/session_data/persisted/persistence.py) · [快照](../../src/personal_agent/plugins/core/session_data/persisted/reader.py) | 同一部署复用内存视图，每个会话独立提交，重开时按完整行重建。见 [ADR 0118](../adr/0118-session-transactions.md) |
| 会话变更追加 | [批次与版本](../../src/personal_agent/plugins/core/session_data/commits.py)、[事实操作](../../src/personal_agent/plugins/core/session_data/persisted/facts.py)、[提交和索引](../../src/personal_agent/plugins/core/session_data/persisted/events.py)、[Goal Store](../../src/personal_agent/plugins/core/session_data/persisted/goal.py) | 同一行提交事实变化与公开批次，提交后唤醒订阅者。[ADR 0074](../adr/0074-session-append-transaction.md) |
| Web 会话控制器 | [宿主插件](../../src/personal_agent/plugins/api/session_controller/plugin.py)、[公开契约](../../src/personal_agent/plugins/api/session_controller/controller.py)、[创建请求和回执](../../src/personal_agent/plugins/api/session_controller/contracts.py) | 仅 Web 部署装配。按 `lifecycle`、`queries`、`inputs`、`turns`、`observation` 分别提供创建、查询、输入、轮次操作与观察。[ADR 0124](../adr/0124-session-controller.md) |
| 主会话身份 | [身份用例](../../src/personal_agent/plugins/core/session_data/identity.py)、[创建记录](../../src/personal_agent/plugins/core/session_data/persisted/facts.py) | Web、CLI 和飞书共用创建事务。主会话头记录主体、会话、主预设和创建时间。 |
| Web 会话观察与 SSE | [读取用例](../../src/personal_agent/application/conversation/observation/session_observation.py)、[共享消息投影](../../src/personal_agent/application/conversation/observation/visible_messages.py)、[已提交视图](../../src/personal_agent/plugins/core/session_data/persisted/observation.py)、[Web 路由](../../src/personal_agent/adapters/web/routes/session_observation.py) | 按签名游标读取快照和增量。[SSE 协议](../api.md#sse-响应) · [会话等待](../adr/0068-web-session-observation.md#会话空闲等待) |
| 运行中的会话活动 | [活动投影](../../src/personal_agent/application/conversation/observation/activity.py)、[会话变更选择](../../src/personal_agent/application/conversation/observation/turn_updates.py)、[模型调用登记](../../src/personal_agent/plugins/core/session_data/model_invocations.py) | 从既有尝试和已接手工具生成活动。会话事务发布来源修订，恢复由业务记录和专门的派发保护决定。[ADR 0071](../adr/0071-session-activity.md) |
| 原任务交付查询 | [任务读取用例](../../src/personal_agent/application/conversation/observation/task_outcome.py)、[任务读取器](../../src/personal_agent/plugins/core/session_data/persisted/task_outcome.py) | 从原任务绑定读取固定水位的补充、作业回执与轮次交付，复用会话消息条目。[ADR 0069](../adr/0069-task-outcome-evidence.md) |
| 冻结调用历史 | [视图回放](../../src/personal_agent/plugins/core/session_store/surface.py)、[调用登记](../../src/personal_agent/plugins/core/session_data/model_invocations.py)、[请求区块来源](../../src/personal_agent/application/conversation/observation/frozen_request.py)、[历史诊断](../../src/personal_agent/application/conversation/observation/invocation_history.py) | 以 Journal 的显式替换折叠主模型历史。步骤查询和授权下钻复用冻结请求的区块解释。[ADR 0070](../adr/0070-observation-read-model.md) |
| 模型与工具的运行指标 | [诊断用例](../../src/personal_agent/application/conversation/observation/diagnostics.py)、[指标查询](../../src/personal_agent/application/conversation/observation/runtime_metrics.py)、[指标定义](../../src/personal_agent/application/conversation/observation/metric_definitions.py)、[归档 CLI](../../scripts/read_conversation_metrics.py) | 按主体与指定修订关联模型、工具和网关样本。Web 与评测共用计算。[ADR 0070](../adr/0070-observation-read-model.md) |
| 策略审计归属 | [`PolicyDecisionRecorder`](../../src/personal_agent/kernel/observability.py)、[策略事件](../../src/personal_agent/kernel/contracts/policy.py)、[PostgreSQL 写入口](../../src/personal_agent/infra/storage/postgres_tool_governance_store.py) | [审计装配与错误隔离](cross-cutting.md#4-横切实现的强制边界) · [观测与治理](../topics/observability-governance.md) |

### 事件与扩展

| 修改目标 | 主要入口与直接协作者 | 详细契约 |
| --- | --- | --- |
| Agent 事件、同步扩展与模型反馈 | [扩展绑定](../../src/personal_agent/plugins/core/agent/events.py)、[决策准备](../../src/personal_agent/plugins/core/agent_loop/turn_loop.py)、[历史投影](../../src/personal_agent/application/conversation/model_history.py)、[交付前检查](../../src/personal_agent/application/conversation/final_delivery.py) | [同步调用时机](hooks.md#决策准备与终答前检查) |
| Capability 事件 | [调用与状态](../../src/personal_agent/capabilities/events.py)、[执行钩子](../../src/personal_agent/capabilities/tool_hooks.py)、[网关策略](../../src/personal_agent/governance/tool_policies.py)、[网关](../../src/personal_agent/governance/gateway.py)、[模型](../../src/personal_agent/plugins/core/agent_loop/model_calls.py)、[文件](../../src/personal_agent/application/workspace/files.py) | [即时通知](hooks.md#agent-与-capability-的即时通知) |
| Session 事件与顺序 | [事件模型和投影](../../src/personal_agent/application/conversation/session_events.py)、[有效步骤](../../src/personal_agent/application/conversation/models.py)、[工具配对](../../src/personal_agent/application/conversation/model_history.py)、[终态判定](../../src/personal_agent/application/conversation/observation/activity.py) | [事件契约](hooks.md#轮次事件的当前归属) |
| 已提交事件的独立读取 | [`LifecycleSource` 和 `LifecycleReader`](../../src/personal_agent/application/conversation/observation/lifecycle_reader.py)、[会话读视图](../../src/personal_agent/plugins/core/session_data/persisted/observation.py)、[Runtime 装配](../../src/personal_agent/orchestration/runtime.py)、[评测轮询](../../evals/session_observers.py) | [读取与恢复](hooks.md#观察读取与恢复) |
| 评测扩展装配 | [三域时间线](../../evals/event_timeline.py)、[订阅管理](../../src/personal_agent/kernel/subscriptions.py)、[启动器](../../evals/conversation_http.py)、[独立采集](../../evals/data_analysis_verifier.py)、[闭环反馈](../../evals/data_analysis_loop_hook.py)、[终答前补发](../../evals/DynaRev/browser.py) | [工厂和归档](hooks.md#评测-hook-接入) |

## 3. 正式入口与装配

CLI 由 [`pyproject.toml`](../../pyproject.toml) 指向 `personal_agent.main:app`。Web 从 [`create_app()`](../../src/personal_agent/adapters/web/api.py) 和 [`build_web_app_context()`](../../src/personal_agent/adapters/web/context.py) 创建运行资源，飞书监听器共用该服务。下图实线表示创建或调用，虚线表示注入。[各渠道的推进时机](core-architecture-current-state.md#3-正式入口与对话主链)

```mermaid
flowchart TD
    CLI["CLI"] --> Facade["AgentService"]
    Web["Web 应用上下文"] --> Controller["api-session-controller"]
    Controller --> Data
    Controller --> Inbox
    DI -.-> Controller
    Web -->|诊断| Facade
    Web --> Feishu["飞书监听器"] --> Facade
    Facade --> Root["AgentRuntime"]
    Root --> DI["Dishka 部署容器"]
    DI --> Host["策略、网关和产物"]
    DI --> Data["session-data 修订、领域端口和模型原件"]
    DI --> Llm["llm 准备、发送和恢复"]
    DI --> Adapters["按部署选择的提供方插件"]
    DI --> Retry["llm-retry 等恢复处理器"]
    Loop --> Recovery["失败恢复处理链"]
    Recovery --> Retry
    Llm --> Recovery
    Llm --> Catalog["ModelRoutes 目录与派发授权"]
    Catalog --> Adapters
    Loop --> Data
    DI --> Prompt["system-prompt 组装指令"]
    DI --> Views["session-projection 注册和读取派生状态"]
    Loop -.注册输入引用.-> Views
    Agents -.注册轮次引用.-> Views
    Views --> Data
    DI --> Preset["每个预设的插件"]
    Preset --> Tools["tools 插件"]
    Loop --> Tools
    DI --> Loop["agent-loop 插件"]
    Loop --> Llm
    Loop --> Prompt
    Loop --> LoopHost["AgentLoop 唤醒与调度"]
    LoopHost --> Inbox["LoopInbox 接收输入和轮次控制"]
    DI --> Sessions["session-store 会话与写入作用域"]
    Loop --> Sessions
    Sessions --> Data
    LoopHost --> Scheduler["LoopScheduler 按会话合并唤醒"]
    Scheduler --> Drive["SessionDrive 仲裁和恢复"]
    Drive --> Sessions
    Drive --> Inbox
    Drive --> Data
    Root --> Views
    Root --> LoopHost
    DI --> Agents["agent 插件"]
    Root --> Agents
    Drive --> Agents
    Agents --> Factory["agent-loop 注册的驱动构造函数"]
    Loop --> Factory
    Factory --> Main["每个主预设共享一个驱动"]
    Main --> Delegation["委派与控制工具"]
    Delegation --> Subagents["subagent 运行时"]
    Subagents --> Members["当前成员身份与可见成员"]
    Main --> Communication["agent-communication 成员通信"]
    Communication --> Members
    Main --> BoardTools["tool-agent-team 任务工具"]
    BoardTools --> Team["agent-team 任务服务"]
    Team --> Members
    Team --> JournalTasks["任务修订与回执"]
    Subagents --> Registry["Provider 注册表"]
    Subagents --> MemberCatalog["成员目录和活动投影"]
    Subagents --> Queue["持久化激活"]
    LoopHost --> SchedulerChild["子任务调度器"]
    SchedulerChild --> Queue
    SchedulerChild --> Registry
    Registry --> Spawn["独立本地会话"]
    Registry --> External["外部单次执行"]
    Spawn --> Agents
    External --> Gateway["AgentGateway"]
    Factory --> Child["每次子激活独立构造驱动"]
    Preset -.-> Main
    Preset -.-> Child
    Host -.-> Main
    Host -.-> Child
```

### 受信任模块装配

[`AgentService`](../../src/personal_agent/orchestration/service.py) 把部署配置交给 [`AgentRuntime`](../../src/personal_agent/orchestration/runtime.py)。[`build_container()`](../../src/personal_agent/orchestration/providers.py) 根据 [`Profile`](../../src/personal_agent/kernel/config_models.py) 构造 Dishka 依赖图。[配置入口](../env.md#运行时插件) · [架构决定](../adr/0087-plugin-runtime.md)

| 范围 | 创建与绑定 | 使用者 |
| --- | --- | --- |
| 部署 | 一个 Runtime 对应一个 `APP` 容器。`CoreProvider` 提供策略记录器、网关与宿主回调等共享服务 | [加载器](../../src/personal_agent/orchestration/plugin_loader.py)从[内置声明](../../src/personal_agent/plugins/catalog.py)或 `personal_agent.plugins` 入口唯一解析 `Plugin`。`host_services` 提供部署级依赖。宿主按需构造 `AgentGateway`，统一接收 `ExternalAgent` 声明 |
| 预设 | 每个预设有独立组件、`ToolRegistry` 和 `ToolExecutor`。[工具插件](../../src/personal_agent/plugins/core/tools/plugin.py)按预设提供清单、会话绑定和直接执行入口。`services` 和插件配置在本组件内按类型注入。`collects` 声明需收集的多份实现 | `ConversationProvider` 收集带来源的 `InstalledContribution`，`tools` 插件收集 [`ToolHooks` 和 `SpillPolicy`](hooks.md#工具执行策略)。声明顺序决定贡献顺序，工厂依赖决定资源构造顺序 |
| Agent 管理 | [宿主插件](../../src/personal_agent/plugins/core/agent/plugin.py)用循环插件提供的同一工厂构造主、子驱动，主预设全部就绪后发布，子驱动按激活释放 | [活跃登记](../../src/personal_agent/plugins/core/agent/registry.py)按主体和会话登记唯一[激活句柄](../../src/personal_agent/plugins/core/agent/identity.py)。[激活生命周期](../../src/personal_agent/plugins/core/agent/lifecycle.py)管理通知与发起方作用域。[决定与验证](../adr/0114-agent-identity.md) |
| 工具装配 | [tools 插件](../../src/personal_agent/plugins/core/tools/plugin.py)按预设注册工具，为每个驱动返回 `BoundTools` | [会话工具](../../src/personal_agent/plugins/core/tools/session_tools.py)提供当前能力，捕获或恢复[步骤声明](../../src/personal_agent/plugins/core/tools/step.py)。循环使用同一绑定的[批次执行器](../../src/personal_agent/plugins/core/tools/batch.py)恢复和执行调用。[决定与验证](../adr/0108-tool-steps.md) |
| 循环装配 | [agent-loop 插件](../../src/personal_agent/plugins/core/agent_loop/plugin.py)装配 [TurnLoop](../../src/personal_agent/plugins/core/agent_loop/turn_loop.py)，向 Agent 插件注册驱动构造函数 | [AgentLoop](../../src/personal_agent/plugins/core/agent_loop/host/coordinator.py)管理收件箱、[统一调度](../adr/0115-loop-scheduling.md)与仲裁。会话服务通过注入的运行入口推进已恢复的轮次。[决定与验证](../adr/0107-agent-loop.md) |
| 模型与提示 | [llm](../../src/personal_agent/plugins/llm/llm/plugin.py)使用[提供方插件](../../src/personal_agent/plugins/llm/providers/)发布的适配器，按驱动提供[会话和固定模型绑定](../adr/0109-llm-bindings.md)。[system-prompt](../../src/personal_agent/plugins/core/system_prompt/assembly.py)管理[预设和临时提示提供方](../adr/0105-system-prompt.md)与[步骤快照](../adr/0113-prompt-assembly.md) | 驱动绑定本次激活的来源和检查点。请求使用同一步的工具和模型绑定 |
| 会话 | [session-data](../../src/personal_agent/plugins/core/session_data/plugin.py)装配[修订服务](../../src/personal_agent/plugins/core/session_data/journal.py)、只读历史、[输入与步骤端口](../../src/personal_agent/plugins/core/session_data/operations.py)和模型原件。插件在[同一事务](../adr/0118-session-transactions.md)内执行领域规则，受信插件可声明[私有会话记录](../adr/0110-session-events.md)。[session-projection](../../src/personal_agent/plugins/session/session_projection/plugin.py)按插件声明注册投影，从已提交记录[增量恢复并发布变化](../adr/0111-projection-recovery.md) | [session-store](../../src/personal_agent/plugins/core/session_store/store.py)管理[活跃实例的发布和释放](../adr/0112-session-lifecycle.md)、写入作用域、已交付历史和[模型消息视图](../adr/0123-session-surface.md)。agent-loop 的 [SessionDrive](../../src/personal_agent/plugins/core/agent_loop/host/drive.py)在该作用域内仲裁就绪工作。[会话管理](../adr/0104-session-store.md) · [数据边界](../adr/0103-session-data.md) |
| 主会话 | 每个主预设在启动时构造一份 `ConversationService`。该预设下的会话共享此服务 | `PluginContribution.parent` 提供 [`ParentServices`](../../src/personal_agent/application/conversation/contributions.py)。同一职责只接受同一实例。Goal 提供轮次策略，实验部署同时提供材料绑定、指令和交付检查。Bash 与委派共用延迟执行服务 |
| 本地子激活 | 每次激活进入循环插件的子驱动作用域，传入激活和检查点，从 Journal 核对活跃名额和父轮共享规则。退出时释放该次服务 | 按已绑定预设构造子服务，绑定自身的工具和扩展。子服务使用固定模型和空的 `ParentServices` |

**资源策略。** 每个预设的 `Plugin.services` 最多提供一个 `ResourcePolicy`。省略时组合根提供 `ExecutionResources`，保留授权与调度约束。加载器检查数量，启动时解析主、子预设。共享任务按原父轮的预设取策略，子激活按父轮共享规则和工具授权派生局部实例。[预算规则](../budge/README.md)

**从插件到工具。** [选择清单](../env.md#按能力选择内置插件)区分默认能力、显式依赖和[按需启用的提示](../../src/personal_agent/plugins/context/instructions.py)。 [`build_tools()`](../../src/personal_agent/plugins/core/tools/plugin.py) 按声明注册 `ToolGroup` 和动态来源，核对本地操作名称并保留静态绑定。受信宿主可通过[注册表](../../src/personal_agent/governance/tool_registry.py)追加和撤销挂载。工具组关联定义与步骤行为。[会话控制](../../src/personal_agent/plugins/interaction/controls.py)提供控制工厂，[Goal](../../src/personal_agent/plugins/interaction/goal.py) 和[工作区确认](../../src/personal_agent/plugins/workspace/changes.py)提供主会话本地操作，[MCP](../../src/personal_agent/plugins/mcp/client/plugin.py)提供动态目录。主服务与子激活按各自预设绑定[同步扩展](hooks.md#决策准备与终答前检查)。MCP 插件提供目录和指引。循环插件选择父子授权工厂，工具插件以当前预设的注册表绑定查询入口。

**工具组可以声明哪些规则。** 同一操作需要按输入选择多个目标时，相关工具组通过 `ToolGroup.actions` 共享一个[动作投影](../../src/personal_agent/plugins/core/tools/requests.py)。例如工作区插件将[实际文件来源](../../src/personal_agent/application/conversation/file_tools.py)投影为[本步文件操作](../../src/personal_agent/plugins/workspace/file_actions.py)。投影只能组合本步可见的本组目标，分支的身份、权限、并发和处理器必须与原目标一致。恢复时按冻结声明选择同一分支。普通单目标工具走直接绑定。

`ToolGroup.check_batch` 在分段执行前查看本组的完整调用，只能拒绝本组唯一对应的原调用。委派用它拦截重复等待。`ToolStepHandler.history_feedback` 为每轮可见历史创建独立的读取器。技能用它判断重复加载，其他工具调用、插话或历史缺口中断计数。具体顺序见[步骤上下文](../context/systemPrompt.md#从预设到模型请求)。

**选择与恢复。** [`AgentRoles`](../../src/personal_agent/orchestration/agent_roles.py) 将第一个主预设设为默认值。[`Agents`](../../src/personal_agent/plugins/core/agent/plugin.py) 从主会话头读取创建时确定的预设绑定。原绑定与当前配置冲突时拒绝续用，驱动发现队首绑定失效时将输入标为 `preset_changed`。本地成员由父预设限定，`local` 继承父预设。[委派服务](../../src/personal_agent/plugins/subagent/subagent/runtime.py)在首次派工时绑定子会话，续发和领取时核对。主预设可选的成员由[Provider 注册表](../../src/personal_agent/plugins/subagent/subagent/provider.py)统一计算，供工具声明、派工和恢复使用。

**动态角色。** [可选插件](../../src/personal_agent/plugins/subagent/dynamic_role/plugin.py)在预设生命周期内屏蔽普通启动，按 `start_role_agent` 的可见性提供分工指导。[角色声明](../../src/personal_agent/plugins/subagent/dynamic_role/declaration.py)负责参数说明和各预设的候选工具。执行前插件按实际授权复核所选范围。派工与续发共用 [ChildSession](../../src/personal_agent/plugins/subagent/subagent/contracts.py)。[职责与验证](../adr/0089-dynamic-role.md)

**盘点与授权。** [部署清单](../../src/personal_agent/orchestration/capability_inventory.py)按预设读取根注册表的条目。`tools` 插件在部署组件注册 `ToolHost`，收集各预设的 `Tools`，循环、清单和委派共用这份映射。[加载器](../../src/personal_agent/orchestration/plugin_loader.py)为贡献工厂分配私有 Dishka 类型键，将实际返回值与插件名绑定。清单按插件统计工具和扩展。`prompt_providers` 与 `hooks` 分别统计提示提供方和 Agent 同步扩展，实际区块取决于步骤。技能来源通过[预设内收集](../../src/personal_agent/plugins/context/skills.py)交给同一个目录。`AgentRuntime.list_tools()` 和 `AgentRuntime.execute_tool()` 使用默认主预设。[`SessionTools`](../../src/personal_agent/plugins/core/tools/session_tools.py) 每步按轮次状态投影可用工具。子激活通过 `child_grant` 检查本地工具，远端 MCP 工具另查资源范围。[派发授权](../../src/personal_agent/orchestration/deferred_tool_access.py)还要核对父轮限制、预设和租约。结果轮只开放标记为 `result_reader` 的只读操作。

**停止与释放。** 正常退出与构造失败共用资源栈。宿主先停止所有预设接收新工具派发，再停驱动、委派执行池和后台作业。工具网关等待同步调用和策略退出，工具池等待超时后仍在运行的工作和审计写入结束，最后关闭容器。工具超时不会中断线程，插件自身须限制阻塞时间。插件可在生成器的 `finally` 中释放资源。MCP 连接由[插件的部署工厂](../../src/personal_agent/plugins/mcp/client/plugin.py)随容器关闭。

## 4. 依赖检查的权威来源与覆盖

[`scripts/check_layers.py`](../../scripts/check_layers.py) 中的 `ALLOWED_DEPENDENCIES` 定义 10 个逻辑层之间允许的直接依赖。脚本按 `layer()` 将插件内的模块映射到相应层，并核对核心插件、子智能体和团队插件的目录与配置。任务工具只能引用任务服务及其契约。子智能体不依赖 Team，任务服务只通过成员目录访问子智能体。实际依赖由源码扫描得出。即使两个包已通过其他模块间接连接，新增直接导入仍须满足该表的约束。

脚本排除作为数据分发的 `bundled_skills/` 和仅剩缓存的目录，扫描包内静态 `import` 与 `from`，检查未知包、缺失包、包间循环及禁止依赖。CI 入口见 [architecture.yml](../../.github/workflows/architecture.yml)。

脚本还检查会话内部的显式导入。主循环不能导入预算实现或资源策略，步骤、请求、工具、交付与后台处理不能导入具体的 `plugins.interaction.budget` 或 `execution_resources`。第三方依赖、动态导入、事实归属和运行时调用关系需要另沿实际调用方核对。依赖调整遵循 [ARC 演进规则](../devSpec/architecture-ownership.md#8-架构基线与持续演进)。

## 为什么按插件组织源码

此前配置声明了八个核心插件，工厂、实现和注册表分散在三个顶层包。`application/conversation/` 直接包含 107 个 Python 文件，调整后为 75 个。查找一个插件的生命周期要在部署清单、宿主和实现之间往返。仅按技术层增加子目录仍需跨包寻找同一插件。现在由插件在本地声明服务和投影，部署清单保留名称映射，独立扩展仍可按配置替换。

参考 DeepSeek Harness 提交 `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。[基础装配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L534)选择工具、提示和循环服务，[循环入口](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L181)声明消费关系并注册投影。[投影服务](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-projection/src/index.ts#L303)和[模型运行时](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/llm/llm/src/index.ts#L336)各有独立入口。本工程采用同样的职责划分，用 Python 包和现有 Dishka 声明完成装配，不引入动态扫描或新的发布单元。

依赖检查核对核心入口与配置。变更目录时，还要逐项比对实际注册的工厂、投影、配置和装配顺序，并从运行时验证真实消费者。模型输入对照要覆盖主会话、子会话、原件恢复和拒绝路径。
