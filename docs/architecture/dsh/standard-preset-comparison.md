# DeepSeek Harness 核心插件、标准预设与 personalAgent 对照

**`dsh-agent` 和 `dsh-agent-loop` 由基础配置装配，所有 Web 预设共用。** 前者管理 Agent 注册表，后者提供创建工厂和主循环。personalAgent 已将主循环及其七项直接依赖的对应职责分到[八个固定插件](../../adr/0094-core-runtime-plugins.md)。这些核心职责都在双方的预设插件计数之外。详见[核心服务对照](#主循环和它直接依赖的七个服务)和[会话执行链](#从新建-web-会话到执行工具)。

**DeepSeek Harness（DSH）的 `standard` 预设有 30 条插件声明，来自 29 个不同模块。** 通过 CLI 启动且保留原预设时，宿主提供 `profileContext`。按配置计算，保留 **28 条、27 个模块**。personalAgent 的默认主预设 `profile` 选择 **26 个插件**，加上八个固定宿主插件、五个默认模型插件、五个默认工具基础插件和一个会话存储插件，默认部署共 **45 个**，内置注册表共 **50 个**。

以 [`standard` 的 30 条声明](#标准预设逐项对照)为基准，按每条声明要完成的操作分为三类。

- **16 条在 personalAgent 默认组合中有同类入口。** 具体范围有差别。例如，DSH 用 `glob` 和 `grep` 搜工作区，personalAgent 的同名插件只搜索获授权的原件。
- **3 条需要显式选用。** 角色指令、项目指令和时间信息在 DSH 标准预设中一起加载，personalAgent 默认未选这三项。
- **11 条未找到直接对应的内置入口。** 涉及 PowerShell、定时任务、手动压缩、继承父会话历史、工作流引擎与调用工具、运行时接口查询、已有文件交付、文档处理、插件管理和市场查询。其中市场查询在 DSH 标准预设中也已禁用。

## 标准预设的数量怎么算

[Web 默认预设](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/web-app/cordis.patch.yml#L711)和 [SDK 预设组合](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/sdk-preset/cordis.patch.yml#L123)都将默认值设为 `standard`。[Web 声明](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/web-app/presets/standard.patch.yml)和 [SDK 声明](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/sdk-preset/presets/standard.patch.yml)的 `config.plugins` 相同。只统计该列表，排除外层 `agent-preset`、宿主服务、客户端及其他预设。[全库清单](plugin-catalog.md)中的 347 个插件包覆盖更大范围。

| 统计范围 | 插件声明数 | 按模块名去重 | 计算依据 |
| --- | ---: | ---: | --- |
| 展开全部分组 | 30 | 29 | 顶层 24 项中有 21 条直接声明。`planning`、`compaction`、`delegation` 分别含 1、3、5 条。`tool-subagent` 以不同配置挂载两次 |
| 有 `profileContext` | 28 | 27 | Windows 保留 `tool-pwsh`，其他平台保留 `tool-bash`。另去掉固定禁用的 `tool-plugin-market` |
| 无 `profileContext` | 27 | 26 | 再去掉 `tool-plugin-manager` |

[CLI 启动代码](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/apps/cli/src/profile-boot.ts#L337)在挂载前提供 `profileContext`。上表按 [`flattenRows`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/preset/agent-preset-registry/src/composition-inventory.ts) 的规则只计分组内的插件，后两行仅应用预设自身的 `disabled`。兼容性策略、配置覆盖和宿主服务就绪情况仍会影响[实际挂载](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/preset/agent-preset-registry/src/mount.ts#L192)。查运行实例时，用 [`compositionInventory()` 和 `inspectCompositions()`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/preset/agent-preset-registry/src/index.ts) 分别核对声明状态和已激活的模块。

personalAgent 在未设置 [`PERSONAL_AGENT_PROFILE`](../../../src/personal_agent/kernel/config_env.py) 时，用 [`DEFAULT_PLUGINS` 和 `Profile.compositions`](../../../src/personal_agent/kernel/config_models.py) 生成 `profile`。从 [`BUILTINS`](../../../src/personal_agent/plugins/catalog.py) 中扣除八个固定的宿主插件、五个默认模型插件、五个默认工具基础插件、一个默认会话存储插件及 `persona`、`agent-instructions`、`time-context`、`budget` 和 `dynamic-role`，得到 26 项。这个数字包含只发布服务的插件。即使选了 `web-search`，[搜索服务不可用](../../../src/personal_agent/plugins/workspace/web.py)时也不会生成搜索工具。

## Web 宿主怎样装配核心插件

[官方 `web` 配置](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/util/official-bundles/src/bundles.ts#L14)先加载 `dsh-base`，再叠加 `dsh-web-app`。Web 宿主在启动时装配 Agent 注册表和主循环，在创建会话时为该 Agent 选择预设。换成 `chat` 或 `minimal` 后，仍然使用同一套宿主服务。

### 外层配置有多少条声明

按 [Base](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/package.json#L36) 和 [Web](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/web-app/package.json#L52) 的 `dsh.bundle.patch` 顺序合并配置。遇到 `insert` 计入新行，遇到已有 `id` 只更新原行。展开标为 `group: true` 的分组，在 `dsh-agent-preset` 处停止，内层 `config.plugins` 另计。

| 配置来源 | 新增非分组声明 | 对外层配置的影响 |
| --- | ---: | --- |
| [基础配置](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml) | 104 | 包括 `dsh-agent`、`dsh-agent-loop` 和会话、模型、工具等服务。基础配置先禁用 `agent-preset-registry` |
| [Web 主补丁](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/web-app/cordis.patch.yml) | 121 | 包括会话控制器、定时服务、MCP 管理和浏览器界面。另覆盖 26 条已有声明，其中 22 条设为禁用，1 条启用预设注册表，3 条重设配置 |
| [电脑操作补丁](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/web-app/cua.patch.yml) | 7 | 包括 1 条界面入口和 6 条分组内声明。部分依赖平台和 `cuaEnabled` 服务 |
| [预设声明文件](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/web-app/package.json#L57) | 5 | `standard`、`chat`、`ptc`、`minimal`、`cordis` 各声明一次 `dsh-agent-preset` |
| **合计** | **237** | 按完整模块名 `name` 去重为 **232** 个，包含禁用行 |

限定 `profileContext.name` 为 `web`，不叠加用户补丁，只应用外层 `disabled` 条件，Windows 和 macOS 各保留 206 条，Linux 保留 204 条。这些数字包括客户端和仍可能等待依赖的声明。**不能把外层数字与 30 相加当作单个会话的活跃插件数。** SDK 使用自己的宿主组合。下文的 `standard` 内层清单适用于 Web 和 SDK 预设组合。

[后台作业的配置](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/web-app/cordis.patch.yml#L619)说明了两层如何配合。Web 保留基础配置里的 `dsh-jobs-local` 作业注册表，禁用外层的 `tool-jobs`，再由 `standard` 第 8 条提供查询和停止工具。这样，命令执行插件和管理工具可以访问同一批作业。撤掉预设中的管理工具，只会移除这组入口，宿主的作业注册表仍在。

### 主循环和它直接依赖的七个服务

[`dsh-agent-loop`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L181) 的 `AgentLoop` 注册创建和恢复 Agent 的工厂，[`agent.ts`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L357) 负责推进步骤。personalAgent 由 [`agent-loop`](../../../src/personal_agent/plugins/core/agent_loop/plugin.py) 组合 [`TurnLoop`](../../../src/personal_agent/plugins/core/agent_loop/turn_loop.py)、步骤请求、模型决策和最终交付。[`AgentLoop`](../../../src/personal_agent/plugins/core/agent_loop/host/coordinator.py) 管理输入、[按会话合并唤醒和统一仲裁](../../adr/0115-loop-scheduling.md)，工具批次由 `tools` 插件装配。调整 `Profile.plugins` 可以改变参与一轮执行的工具和策略，无法通过该名单更换主循环。

下表逐项核对 `AgentLoop.inject`。DSH 的依赖图、工厂委托和失败分支见[核心插件与调用链](core-plugins.md)。右列按服务职责对应。personalAgent 的会话推进器依赖循环注册的收件箱，模型选择与输入继续通过 SQLite 事务写入。这里对齐了职责边界，插件依赖方向、动态注册能力和存储协议仍有差异。

| DSH 注入名 | 基础插件与职责 | personalAgent 对应实现 |
| --- | --- | --- |
| `agents` | [`dsh-agent`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent/src/index.ts#L290) 提供 `AgentRegistry`，登记和查找活跃 Agent，将创建与恢复请求转交工厂 | [`Agents`](../../../src/personal_agent/plugins/core/agent/plugin.py) 调用 [`agent-loop`](../../../src/personal_agent/plugins/core/agent_loop/plugin.py) 注册的同一工厂，按主预设共享驱动，按子激活构造和释放驱动。恢复时核对原绑定。每个主体的同一会话只登记一个活跃 Agent，注销后用原句柄通知释放。[激活与通知](../../adr/0114-agent-identity.md) |
| `sessions` | [`dsh-session-store`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/session-store/src/index.ts#L608) 准备会话对象，登记并发布活跃会话 | [`session-store`](../../../src/personal_agent/plugins/core/session_store/store.py) 按主体[登记、发布、刷新和释放会话](../../adr/0112-session-lifecycle.md)，管理写入作用域和已交付历史。由 `agent-loop` 装配的 [SessionDrive](../../../src/personal_agent/plugins/core/agent_loop/host/drive.py) 以同一快照的尾轮和队首恢复绑定并仲裁工作。活跃 Agent 由 `agent` 管理。[ADR 0104](../../adr/0104-session-store.md) |
| `llm` | [`dsh-llm`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm/src/index.ts#L336) 提供 `LlmRuntime`，准备模型调用和响应流 | [`llm`](../../../src/personal_agent/plugins/llm/llm/plugin.py) 通过 [`LlmRuntime`](../../../src/personal_agent/plugins/llm/llm/infra/runtime.py) 统一准备会话和固定模型调用，[生成流程](../../adr/0117-llm-generation.md)协调单次传输、输出修复和原件解码，支持[适配器注册与发现](../../../src/personal_agent/infra/model_providers/__init__.py)、一次性提交、同步流回调和提供方重试策略。受信宿主刷新[模型目录](../../../src/personal_agent/plugins/llm/llm/infra/catalog.py)，[驱动绑定](../../../src/personal_agent/plugins/llm/llm/driver_models.py)按步骤选择和恢复调用。[会话协调器](../../../src/personal_agent/plugins/core/agent_loop/model_calls.py)保留步骤登记与核账 |
| `tools` | [`dsh-tools`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/index.ts#L113) 管理工具注册及批次执行。[`dsh-tool-registry-native`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tool-registry-native/src/index.ts) 安装默认根注册表 | [`tools` 插件](../../../src/personal_agent/plugins/core/tools/plugin.py) 使用 [`tool-registry-native`](../../../src/personal_agent/governance/native_registry.py) 提供的预设注册表。[会话工具](../../adr/0108-tool-steps.md)在新步骤捕获声明，在恢复时使用原请求，[派发时](../../adr/0116-tool-dispatch.md)复核原绑定并取回对应的结果契约。支持撤销挂载、范围限制和有界并发。超时、重试、限流、原文保存均为[独立插件](../../adr/0097-tool-runtime.md)。网关工具由 [`ToolGateway`](../../../src/personal_agent/governance/gateway.py) 执行 |
| `systemPrompt` | [`dsh-system-prompt`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/system-prompt/src/index.ts#L492) 汇集系统指令，主循环提供模型等变量 | [`system-prompt`](../../../src/personal_agent/plugins/core/system_prompt/assembly.py) 独立管理[提示提供方](../../adr/0105-system-prompt.md)，按步骤选择具名区块和变量，使用本步可见工具组装指令与上下文。[窗口恢复](../../adr/0113-prompt-assembly.md)读取已登记请求中的原文 |
| `sessionProjections` | [`dsh-session-projection`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-projection/src/index.ts#L315) 注册从会话事件推导状态的规则。主循环注册模型选择和收件箱投影 | [`session-projection`](../../../src/personal_agent/plugins/session/session_projection/plugin.py) 通过[注册表](../../../src/personal_agent/plugins/session/session_projection/registry.py)按提交序号重建和增量读取状态，支持[插件注册、变化订阅和分键缓存](../../adr/0111-projection-recovery.md)。`agent` 和 `agent-loop` 分别提供轮次和输入引用，供观察增量使用。模型选择和输入领取仍由专用事务维护。[ADR 0102](../../adr/0102-session-projections.md) |
| `sessionData` | [`dsh-session-data-persisted`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-data-persisted/src/index.ts#L35) 创建或打开会话数据，基础配置另挂载 [JSONL 持久化后端](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L142) | [`session-data`](../../../src/personal_agent/plugins/core/session_data/plugin.py) 通过[修订服务](../../../src/personal_agent/plugins/core/session_data/journal.py)使用[部署选择的存储插件](../../adr/0110-session-events.md)，默认装配 [JSONL 后端](../../../src/personal_agent/plugins/session/session_persistence_jsonl/plugin.py)。输入、规划和模型步骤按用途注入，共享提交边界。[只读历史](../../../src/personal_agent/plugins/core/session_data/persisted/reader.py)可独立打开，离线读取无须初始化写入服务。[ADR 0103](../../adr/0103-session-data.md) |

预设选择另有入口。`dsh-base` [声明并禁用预设注册表](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L185)，Web 补丁[启用该注册表并指定默认值](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/web-app/cordis.patch.yml#L711)。具体预设由 [`dsh-agent-preset`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/preset/agent-preset/src/index.ts) 提交给 [`dsh-agent-preset-registry`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/preset/agent-preset-registry/src/index.ts)。personalAgent 在部署时用 [`AgentRoles.compile`](../../../src/personal_agent/orchestration/agent_roles.py) 确定可选主预设和成员，再由 [`ConversationProvider`](../../../src/personal_agent/orchestration/providers.py) 装配各预设的执行器和服务。

### 模型服务的部署插件

DSH 在基础组合中安装 [`llm-retry`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm-retry/src/index.ts#L241)，通过 `agent/request-error` 参与恢复。personalAgent 由循环插件组装有序处理器，[`llm-retry`](../../../src/personal_agent/plugins/llm/retry.py)决定退避，派发层复核边界。Web 继续持久保存计划，宿主到期后唤醒。公开的同名 Agent 事件只通知观察者。

DSH 的 [`llm-pi-ai`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm-pi-ai/src/index.ts#L391) 和 [DeepSeek 提供方](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm-deepseek/src/host.ts#L84)各自注册适配器。personalAgent 将 OpenAI 兼容、DeepSeek、MiniMax、MiMo 分成[四个插件](../../../src/personal_agent/plugins/llm/providers/__init__.py)，与恢复插件一起通过 [`model_plugins`](../../env.md#运行时插件) 选择。调整清单后重建宿主。

### 从新建 Web 会话到执行工具

| 阶段 | DeepSeek Harness | personalAgent |
| --- | --- | --- |
| 选定预设 | [`dsh-api-session-controller`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/api/session-controller/src/agent.ts#L263) 的 `composeAgent` 解析预设名，把 `presets.mount` 放进 `setup` 回调 | [Web 会话路由](../../../src/personal_agent/adapters/web/routes/sessions.py)通过[会话控制器](../../../src/personal_agent/plugins/api/session_controller/lifecycle.py)创建会话。[身份服务](../../../src/personal_agent/plugins/core/session_data/identity.py)解析主预设并写入会话头，提交输入时复核绑定 |
| 启动执行 | [控制器](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/api/session-controller/src/agent.ts#L445) 调用 `ctx.agents.create`。[注册表](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent/src/index.ts#L451) 转交 [`AgentLoop` 注册的工厂](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L220)。工厂[调用 `setup`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L403) 挂载预设，成功后才登记并发布 Agent | [`LoopInbox.submit`](../../../src/personal_agent/plugins/core/agent_loop/host/inbox.py) 通过 `AgentLoop` 唤醒接收到 followup 或 steer 的会话，inject 只登记输入。[`SessionDrive._advance_locked`](../../../src/personal_agent/plugins/core/agent_loop/host/drive.py) 复核绑定，经 `Agents.resume` 取得主预设服务并调用 `respond` |
| 消费模型结果 | [`ReactLoopAgent.step`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L423) 读取模型响应。有工具调用时交给 [`tools.execute`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L572)，把额外上下文放入下一步收件箱 | [`TurnLoop._step`](../../../src/personal_agent/plugins/core/agent_loop/turn_loop.py) 取得模型决定。最终答复交给 [`FinalDelivery`](../../../src/personal_agent/application/conversation/final_delivery.py)，工具批次交给 [`ToolBatch.run`](../../../src/personal_agent/plugins/core/tools/batch.py) |

**失败处理也能看出职责分工。** DSH 即使已有 `dsh-agent`，若没有工厂注册，[`requireFactory`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent/src/index.ts#L439) 仍会在挂载预设前拒绝创建。若工厂已就绪，但预设挂载失败，[初始化清理逻辑](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L414) 会取消并释放未就绪的 Agent。personalAgent 若在输入排队后发现预设绑定变化，[会话驱动](../../../src/personal_agent/plugins/core/agent_loop/host/drive.py) 会以 `preset_changed` 拒绝该输入，避免它进入另一套执行器。

## 标准预设逐项对照

下表按 YAML 展开顺序编号。“DSH 插件”列链接到 DSH 的实现，显示声明的 `id`。模块名与 `id` 不同时另列模块名，省略 `@deepseek-ai/dsh-` 前缀。右列的“默认”和“可选”指 personalAgent 配置选择，“缺少”指内置插件中未找到该操作的直接入口。外接工具和临时编写脚本不计入。

### 角色、文件和执行环境

| 序号 | DSH 插件 | 标准预设行为 | personalAgent 对应情况 |
| ---: | --- | --- | --- |
| 1 | [`persona`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/preset/persona/src/index.ts) | 用 `{{model}}` 填入编码助手的角色前缀。 | **可选**　[`persona`](../../../src/personal_agent/plugins/context/instructions.py) 使用部署指定的固定指令。 |
| 2 | [`agent-instructions`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/context/agent-instructions/src/index.ts) | 加载工作区指令，随工具访问补入子目录指令及更新。配置上限为 65,536 字节。 | **可选**　[`agent-instructions`](../../../src/personal_agent/plugins/context/instructions.py) 读取部署指定的单个 `AGENTS.md` 或 `CLAUDE.md`，校验绝对路径及 SHA-256。工作区切换不会触发自动发现。 |
| 3 | [`time-context`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/context/time-context/src/index.ts) | 提供时间、浏览器时区和时间间隔信息。 | **可选**　[`time-context`](../../../src/personal_agent/plugins/context/instructions.py) 按固定 UTC 偏移显示本步登记时间。 |
| 4 | [`tool-bash`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/shell/tool-bash/src/index.ts) | 在非 Windows 平台提供 Bash。 | **默认**　[`bash`](../../../src/personal_agent/plugins/execution/bash.py) 依赖工作区授权或实验部署及可用的 [Linux 沙箱后端](../../../src/personal_agent/infra/bash_execution/backend.py)。 |
| 5 | [`tool-pwsh`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/shell/tool-pwsh/src/index.ts) | 在 Windows 上改用 PowerShell。 | **缺少**　未见 Windows 原生 `pwsh` 后端。在 Windows 启动宿主也不会自动把 `bash` 换成 PowerShell。 |
| 6 | [`tool-fs`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/fs/tool-fs/src/index.ts) | 提供读、写、编辑和补丁工具。 | **默认**　[`tool-fs`](../../../src/personal_agent/plugins/workspace/tool_fs/plugin.py) 可读原件。工作区绑定和 `include_workspace` 允许时可[读取、新建、整文件写入与精确编辑](../../../src/personal_agent/application/conversation/workspace_file_tools.py)。[`workspace`](../../../src/personal_agent/application/conversation/workspace_changes.py) 另管变更审阅。 |
| 7 | [`tool-fs-search`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/fs/tool-fs-search/src/index.ts) | 按路径模式查文件，用 `grep` 查工作区内容。 | **默认**　[`tool-fs-search`](../../../src/personal_agent/plugins/workspace/tool_fs_search/plugin.py) 通过[随包的 ripgrep](../../../src/personal_agent/plugins/workspace/tool_fs_search/ripgrep.py) 独立检索指定原件或工作区文件。工作区搜索由本插件的 `include_workspace` 控制，未提供工作区目录遍历。 |
| 8 | [`tool-jobs`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/jobs/tool-jobs/src/index.ts) | 列出后台作业、读取输出、请求停止。 | **默认**　[`tool-jobs`](../../../src/personal_agent/tools/jobs.py) 也有 `job_list`、`job_output`、`job_kill`。依赖 `bash` 和后台执行许可，管理对象是 Bash 作业。 |
| 9 | [`tool-schedule`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/schedule/tool-schedule/src/index.ts) | 创建、列出、查看和编辑定时任务。 | **缺少**　后台作业处理已提交的命令，未提供按时间触发会话任务的工具。 |

### 技能、目标和历史

| 序号 | DSH 插件 | 标准预设行为 | personalAgent 对应情况 |
| ---: | --- | --- | --- |
| 10 | [`skill-filesystem`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/skill/skill-filesystem/src/index.ts) | 从项目、用户和预设补充目录发现技能。 | **默认**　[`skill-filesystem`](../../../src/personal_agent/plugins/context/skills.py) 按 Web 账号和配置范围提供技能。部署打包的技能另由 `skill-bundled` 提供。 |
| 11 | [`tool-skill`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/skill/tool-skill/src/index.ts) | `skill` 按名读取正文，区分找不到和禁止模型调用。 | **默认**　[`tool-skill`](../../../src/personal_agent/tools/load_skill.py) 提供 `load_skill`。两种情况在可见目录中都没有匹配项，详见下文。 |
| 12 | [`command-goal`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/goal/command-goal/src/index.ts) | 向用户提供 `/goal` 命令。 | **默认**　[`command-goal`](../../../src/personal_agent/plugins/interaction/goal.py) 依赖同一预设的 `tool-goal`，通过 [Web 会话入口](../../../src/personal_agent/adapters/web/routes/session_goal.py)操作目标。 |
| 13 | [`tool-goal`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/goal/tool-goal/src/index.ts) | 模型可读取、创建、更新目标。 | **默认**　[`tool-goal`](../../../src/personal_agent/application/conversation/session_goal_tools.py) 也提供 `get_goal`、`create_goal` 和 `update_goal`，限启用目标服务的 Web 主会话。 |
| 14 | [`plan-mode`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/plan/plan-mode/src/index.ts) | 提供计划模式、`/plan` 和 `exit_plan_mode` 审阅。 | **默认**　[`plan-mode`](../../../src/personal_agent/plugins/interaction/controls.py) 提供计划提交。模型按自然语言要求进入规划还涉及 `tool-restrict-execution`，审阅状态由[会话控制](../../../src/personal_agent/plugins/core/tools/control_tools.py)处理。 |
| 15 | [`compaction-basic`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/compaction/compaction-basic/src/index.ts) | 提供按上下文压力触发的历史压缩引擎。 | **默认**　[`history`](../../../src/personal_agent/application/conversation/history_compaction.py) 在启用该插件的主、子会话中分别处理历史压力，可先尝试裁剪工具结果，再做摘要。 |
| 16 | [`command-compact`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/compaction/command-compact/src/index.ts) | 用户通过 `/compact` 手动触发压缩。 | **缺少**　自动压缩已有实现，未见用户手动压缩命令。 |
| 17 | [`tool-result-pruner`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/compaction/compaction-tool-result-pruner/src/index.ts)（`compaction-tool-result-pruner`） | 将超过 8,192 字符的工具结果裁剪为首 4,096、尾 1,024 字符并加省略标记。 | **默认**　[`compaction-tool-result-pruner`](../../../src/personal_agent/plugins/context/compaction_tool_result_pruner/policy.py) 的三个数值相同，依赖 `history`。[达压或超窗时](../../context/context-management.md#1-历史压缩)扫描当前可见结果，包括最近步骤。 |

### 委派、交互和扩展

| 序号 | DSH 插件 | 标准预设行为 | personalAgent 对应情况 |
| ---: | --- | --- | --- |
| 18 | [`tool-subagent-control`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/subagent/tool-subagent-control/src/index.ts) | 列出成员、等待和发消息。标准预设用 `interrupt: false` 关闭中断工具。 | **默认**　[`agent-communication`](../../../src/personal_agent/plugins/subagent/agent_communication/plugin.py) 和 [`delegation`](../../../src/personal_agent/plugins/subagent/delegation/controls.py) 支持成员发现、等待和追问。`close_agent` 会关闭直接子会话并请求取消活动任务。 |
| 19 | [`tool-subagent`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/subagent/tool-subagent/src/index.ts) | `spawn` 创建子任务，开启模型发现与选择。 | **默认**　[`delegation`](../../../src/personal_agent/plugins/subagent/delegation/plugin.py) 通过 `start_agent` 选择已授权成员，未提供按次选择模型和提供方的参数。 |
| 20 | [`tool-subagent-fork`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/subagent/tool-subagent/src/index.ts)（`tool-subagent`） | `fork` 用[父会话已完成的轮次](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/subagent/subagent-fork-in-process/src/index.ts)启动子会话。 | **缺少**　成员可以继承预设、接收输入引用或继续自己的会话，未见复制父会话历史的入口。 |
| 21 | [`workflow-ptc`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/workflow/workflow-ptc/src/index.ts) | 在受限的 Node 环境中运行工作流，使用 `spawn` 后端。 | **缺少**　未见对应的 JavaScript 工作流执行引擎。 |
| 22 | [`tool-workflow`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/workflow/tool-workflow/src/index.ts) | 模型提交脚本和元数据给 `workflow`，可转后台执行。 | **缺少**　可委派子任务，但未提供接收工作流脚本的模型工具。与上一行合起来是一套工作流机制。 |
| 23 | [`tool-ask-user`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/interaction/tool-ask-user/src/index.ts) | `ask_user_question` 一次可提交多个问题，可带选项并支持多选。 | **默认**　[`tool-ask-user`](../../../src/personal_agent/plugins/core/tools/control_tools.py) 用 `control_request_clarification` 提交一个问题。渠道不支持答复时返回不可用反馈。 |
| 24 | [`tool-todo`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/todo/tool-todo/src/index.ts) | `allowParallelInProgress: true` 允许多项同时进行。 | **默认**　[`tool-todo`](../../../src/personal_agent/application/conversation/todo.py) 的 `replace_todos` 拒绝同时存在多个 `in_progress` 项。 |
| 25 | [`tool-web`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/web/tool-web/src/index.ts) | 一个插件注册搜索和网页抓取，搜索超时设为 60 秒。 | **默认**　[`web-search` 和 `web-read`](../../../src/personal_agent/plugins/workspace/content.py) 可以分开选择，搜索还受提供方配置约束。 |
| 26 | [`tool-cordis`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/extensions/tool-cordis/src/index.ts) | `cordis_inspect` 只读查询宿主和客户端的运行时接口。 | **缺少**　未见向模型开放的同类插件接口查询工具。 |
| 27 | [`present`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/deliverables/tool-present/src/index.ts)（`tool-present`） | 把现有文件声明为最终交付物，每次最多 4 个。 | **缺少**　[`artifacts`](../../../src/personal_agent/plugins/workspace/content.py) 能写入产物，未提供直接将现有工作区文件列为交付物的 `present` 操作。 |
| 28 | [`tool-document`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/document/tool-document/src/index.ts) | 渲染文档、转换格式和重算电子表格。 | **缺少**　文件读写与产物保存均未提供这三项专用操作。 |
| 29 | [`tool-plugin-manager`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/boot/plugin-manager/src/tools.ts)（`plugin-manager/tools`） | 存在 `profileContext` 时可挂载。列出、启停、安装和移除插件或组合包受权限或单次审批约束。 | **缺少**　[`install_host`](../../../src/personal_agent/orchestration/plugin_loader.py) 按部署配置加载受信任入口，未提供会话内修改部署插件的工具。 |
| 30 | [`tool-plugin-market`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/boot/plugin-market/src/tools.ts)（`plugin-market/tools`） | 查询市场索引、插件和版本。此行在 `standard` 中固定禁用。 | **缺少**　未见内置市场查询工具。此项只影响声明统计。 |

**平台会改变差异的数量。** 在提供 `profileContext` 的启动路径上，Windows 去掉第 4、30 行，剩余 15 条默认、3 条可选、10 条缺少。其他平台去掉第 5、30 行，剩余 16 条默认、3 条可选、9 条缺少。这个分类按声明逐行计数，例如第 21、22 行分别是引擎和调用工具，只对应一个工作流场景。

## 插件数量与实际可用功能

**同一任务的拆分位置不同。** DSH 把 [Team 服务和工具](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L387) 放在基础组合包，Web 还在[宿主层配置 MCP 管理](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/web-app/cordis.patch.yml#L171)。personalAgent 的默认名单直接列出 [`agent-team`](../../../src/personal_agent/plugins/team/agent_team/plugin.py) 和 [`tool-agent-team`](../../../src/personal_agent/plugins/team/tool_agent_team/plugin.py)、`mcp`、外部研究助手 `gpt-researcher` 和[实验插件 `experiment`](../../../src/personal_agent/plugins/execution/experiment.py)。自定义组合还可选用 [`budget`](../../../src/personal_agent/plugins/interaction/budget.py) 限制用量，或用 [`dynamic-role`](../../../src/personal_agent/plugins/subagent/dynamic_role/plugin.py) 在既有成员授权内设定角色。仅凭 DSH 的 `standard` 列表，无法判断宿主是否具有同类机制。

**声明也不保证工具可用。** DSH 由 [`agent-preset`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/preset/agent-preset/src/index.ts) 向注册表提交定义，在隔离作用域挂载插件。即使两条委派声明都在，[`tool-subagent`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/subagent/tool-subagent/src/index.ts#L361) 也要等对应提供方注册才发布工具，提供方移除时撤销工具。personalAgent 在 [`build_container`](../../../src/personal_agent/orchestration/providers.py) 中为各预设创建独立的 Dishka 组件。[`install_preset`](../../../src/personal_agent/orchestration/plugin_loader.py) 检查同预设依赖及配置，缺少显式依赖时拒绝装配。[`tools` 插件](../../../src/personal_agent/plugins/core/tools/plugin.py) 保留静态名称并支持可撤销挂载。插件工厂可以在缺少运行条件时不贡献工具。

### 走读一次按名加载技能

1. **发现来源。** DSH 的 [`skill-filesystem`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/skill/skill-filesystem/src/index.ts#L163) 向 `ctx.skills` 注册提供方。personalAgent 的[装配工厂](../../../src/personal_agent/plugins/context/skills.py)将多个 `SkillProvider` 汇入 `SkillCatalog`。没有技能库时，`skill_service` 返回空值，`skill_tools` 不注册工具。
2. **取回正文。** DSH 的 [`skill`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/skill/tool-skill/src/index.ts#L174) 先查摘要再取正文，返回提供方、资源位置和内容。personalAgent 的 [`load_skill`](../../../src/personal_agent/tools/load_skill.py) 把网关给出的身份、会话和渠道交给 [`SkillCatalog.load`](../../../src/personal_agent/application/conversation/skills.py)，由结果契约呈现正文。[`SkillToolContribution.present`](../../../src/personal_agent/application/conversation/skill_tool.py) 复核来源，按条件提供脚本资源。
3. **拒绝调用。** DSH 分别返回 `SKILL_NOT_FOUND` 和 `SKILL_NOT_MODEL_INVOCABLE`。personalAgent 先由 `SkillCatalog.visible` 过滤范围及模型调用许可。若请求到达加载工具，但名称已不存在或不可调用，工具统一返回 `skills.unknown` 对应的失败。调整技能发现目录时，两边都可以保留按名加载入口。调整拒绝反馈时，则要分别检查 DSH 的工具校验和 personalAgent 的目录过滤与结果转换。

## 源码范围与复核

2026-12-17 核对本地 `evals/agents/deepseek-harness`，对应[提交 `5cbf6b8d61`](https://github.com/deepseek-ai/deepseek-harness/commit/5cbf6b8d614020bb10f4c1343b0f26c61a40767f)，子仓库工作树干净。2026-12-18 复核 personalAgent 默认装配，以 `1701b38d` 为基点，**包含未提交改动**。`git hash-object` 得到的 `plugins.py` 和 `config_models.py` 文件对象前缀分别为 `3d72d79248` 和 `cf46d451b5`。[ADR 0087](../../adr/0087-plugin-runtime.md#standard-对照与本轮验证) 的 29 项是当时的内置声明数，本次注册表还包含 `budget`、`dynamic-role` 和[八个固定插件](../../../src/personal_agent/kernel/config_models.py)。

复核时解析两份 `standard.patch.yml`，对 `group: true` 递归读取 `config`，其余行按 `id` 计数、按 `name` 去重。分别代入两种平台和两种 `profileContext` 条件。personalAgent 侧读取 `BUILTINS` 的键与 `CORE_PLUGINS`、`DEFAULT_MODEL_PLUGINS`、`DEFAULT_TOOL_PLUGINS`、`Profile.session_persistence`、`DEFAULT_PLUGINS` 的元素，核对差集。本文仅报告源码和默认配置，未启动实例、采集模型工具列表或评测任务表现。
