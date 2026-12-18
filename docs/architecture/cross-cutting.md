# 横切机制与调用顺序

本页说明认证、授权、追踪、重试与审计在调用链中的位置。[事件与宿主回调](hooks.md#按用途选择入口)说明观察者和同步扩展能收到哪些信息。设计约束见 [COD](../devSpec/code-structure.md#51-横切关注点与显式组合)。

## 1. 现有实现与责任

| 调用边界 | 装配与执行 | 发生拒绝或失败时 |
| --- | --- | --- |
| HTTP 入口 | [Web 应用](../../src/personal_agent/adapters/web/api.py)装配 [`AuthMiddleware`](../../src/personal_agent/adapters/web/auth.py)，处理身份和入口限流 | 未通过的请求在入口返回。进入应用后仍须校验资源权限 |
| 会话工具 | [`SessionTools`](../../src/personal_agent/plugins/core/tools/session_tools.py)检查本轮范围，[执行入口](../../src/personal_agent/plugins/core/tools/execution.py)处理准入与审批 | 需要用户决定时由相应用例保存请求，恢复时核对原绑定 |
| 工具网关 | [`ToolExecutor`](../../src/personal_agent/governance/registry.py)解析工具，[`ToolGateway`](../../src/personal_agent/governance/gateway.py)核对授权、审批和参数，再调用[工具管线](../../src/personal_agent/governance/tool_pipeline.py) | 默认由[独立策略](../../src/personal_agent/governance/default_tool_policies.py)选择超时、限流和退避。只读且允许安全重试的瞬时失败才可能重试。已确认的操作不进入网关重试。结果检查失败保留原始审计，详见[工具执行策略](hooks.md#工具执行策略) |
| 模型调用 | [llm 插件](../../src/personal_agent/plugins/llm/llm/plugin.py)为主会话、子会话和摘要提供统一的模型运行时 | [重试插件](../../src/personal_agent/plugins/llm/retry.py)决定是否重试及等待时间。[派发执行器](../../src/personal_agent/plugins/llm/llm/infra/dispatch.py)复核额度和期限。请求重建由会话层决定 |
| 策略记录 | [`PolicyDecisionRecorder`](../../src/personal_agent/kernel/observability.py)接收[策略事件](../../src/personal_agent/kernel/contracts/policy.py) | 可选记录失败的影响见[审计边界](#4-横切实现的强制边界) |

## 2. 模型调用的实际组合

[`AgentRuntime`](../../src/personal_agent/orchestration/runtime.py) 使用传入的 `PromptCatalog`，未传入时根据 `Settings.prompt_language` 创建。容器将目录注入会话、工具和模型工厂。应用层提供业务指令，适配器处理协议包装与修复。语言资源见 [Prompt 模块规范](../../src/personal_agent/kernel/prompt_templates/AGENTS.md)，模型输入顺序见[主循环上下文](../context/agent-loop.md)。

### 会话主决策和固定模型调用

[循环插件](../../src/personal_agent/plugins/core/agent_loop/plugin.py)按激活身份取得[驱动模型绑定](../../src/personal_agent/plugins/llm/llm/driver_models.py)，由绑定预留步骤、准备或恢复调用并连接流式事件。[调用协调器](../../src/personal_agent/plugins/core/agent_loop/model_calls.py)负责原件登记、资源检查和结算。[目录](../../src/personal_agent/plugins/llm/llm/infra/catalog.py)持有路线和派发授权，供[模型运行时](../../src/personal_agent/plugins/llm/llm/infra/runtime.py)准备调用和刷新连接。这两层均不读取会话日志。[ADR 0109](../adr/0109-llm-bindings.md)

| 消费者 | 调用准备 |
| --- | --- |
| 主会话决策 | `prepare_call` 按认证主体解析步骤选择，核对目的地。已存完整响应先由 `recover` 解码。每次新发送都复核发布状态、主体和凭据 |
| 本地子会话和历史摘要 | `prepare_fixed` 使用部署的 `STRUCTURED_*` 配置。保持各自的授权和资源约束，子会话不继承父会话的模型选择 |
| 会话外独立评测 | [独立工厂](../../src/personal_agent/orchestration/standalone_models.py)按评测配置使用内置提供方和重试处理器，装配 `GovernedModelClient`，不参与会话选择 |

[`ModelInfo`](../../src/personal_agent/capabilities/contracts/model.py)公开模型、可选和生效的推理档位、传输身份、容量及重试策略，省略密钥。[一次性句柄](../../src/personal_agent/plugins/llm/llm/infra/prepared_call.py)允许多次测量，首次发送复用测量时的适配器。`generate` 和 `stream` 共用一次提交机会。后续物理尝试按同一步选择重新解析。每次发送前校验最终编码的请求和派发许可。

`stream` 的同步回调按尝试收到文本、推理、工具调用增量和提供方返回的用量。提交结束时发送完成、重试待续、失败或中止通知。调用方用返回值取得完整解码结果。只有显式指定的消费者接收内容，公共 Agent 观察者只接收首次有效增量的位置。回调应及时返回。

[模型生成](../../src/personal_agent/plugins/llm/llm/infra/generation.py)为一次逻辑调用管理传输选择和重试预算。[协议层](../../src/personal_agent/plugins/llm/llm/infra/chat_protocol.py)构造结构化请求，从原件解码并按协议修复输出。[单次传输](../../src/personal_agent/plugins/llm/llm/infra/sdk.py)负责请求编码、SDK 调用和原件记录。SDK 自带重试关闭。[`ModelDispatch`](../../src/personal_agent/plugins/llm/llm/infra/dispatch.py) 负责物理派发。遇到有尝试身份的传输失败时，调用[循环插件](../../src/personal_agent/plugins/core/agent_loop/plugin.py)装配的 `RequestRecovery`，按 `model_plugins` 顺序询问处理器。返回 `None` 表示交给下一项，第一个明确决定生效。无人处理时终止。

[单次等待计时器](../../src/personal_agent/plugins/llm/llm/infra/timeout.py)在 SDK 派发与完成之间生效。流式只计算等待有效事件的时间，非流式限制整个调用。显式运行截止约束两者和重试。到期关闭本次客户端并上报失败，只有时限内完成的结果才进入原件归档和解码。[ADR 0098](../adr/0098-model-stream-idle.md)

[`llm-retry`](../../src/personal_agent/plugins/llm/retry.py)读取适配器声明的可重试错误、退避参数和本步骤已用次数，返回停止原因或重试计划。派发层禁止对永久错误重发，核对前驱、已存计划、等待上下限、剩余额度及期限。每次发送仍执行原检查点和授权。[步骤绑定](../adr/0072-session-model-selection.md)

### 请求、响应与恢复

会话通过以下参数把模型协议接到[调用记录组件](../../src/personal_agent/plugins/core/session_data/model_invocations.py)。

| 参数 | 职责 |
| --- | --- |
| `before_send` | 在新增物理发送前恢复回执，调用[预设资源策略](../adr/0088-budget-plugin.md)检查额度。绑定 Bash 执行配置时要求实际适配器提供容量检查结果 |
| `response_sink` | 在业务解码前接收完整响应，保存原件。Journal 按尝试身份登记引用和用量 |
| `continuation` | 恢复已登记调用，优先消费已有响应，校验接续身份 |

Web 主会话将待重试状态写入 Journal，由宿主到期接续。停止请求与派发许可在同一轮次修订上裁决。摘要等独立调用在各自期限内等待。服务方明确拒绝超窗时，由会话层决定能否在原步骤登记一次替换调用。替换后的预计输入量必须严格下降。[恢复决策](../adr/0073-model-request-recovery.md) · [窗口恢复条件](hooks.md#模型请求准备与历史压缩)

[响应解析](../../src/personal_agent/plugins/llm/llm/infra/response.py)合并流式增量，从完整响应提取[用量](../../src/personal_agent/capabilities/contracts/model_usage.py)。预算和诊断按原记录读取已知用量。首个有效增量可触发[即时通知](hooks.md#agent-与-capability-的即时通知)。[HTTPX 回调](hooks.md#模型传输-hook)记录传输进度，供故障诊断。

原生工具续接按传输身份和模型验证回放。跨路线时成对编码公开调用与回执，目标协议无法表达时在发送前拒绝。源专用字段与实际模型名留在原件中。[原生交换](../adr/0042-native-model-tool-continuation.md) · [跨模型接续](../adr/0072-session-model-selection.md)

### 提供方参数

提供方策略负责参数和工具协议。配置加载、官方端点识别、参数继承和显式覆盖见[环境说明](../env.md#provider-选择与参数绑定)。定位实现时按下表查找。

| 职责 | 唯一实现与直接协作者 |
| --- | --- |
| 共享契约 | [`kernel/model_provider.py`](../../src/personal_agent/kernel/model_provider.py) 定义提供方标识、官方端点识别规则、`ChatModelCapabilities` 和 `ModelProviderPolicy` |
| 公共编码 | [`OpenAICompatiblePolicy`](../../src/personal_agent/plugins/llm/providers/openai_compatible.py) 合并默认值，校验受管字段，按模型能力编码输出上限与采样参数。`ChatParameters` 保存单次请求的参数 |
| 提供方规则 | [`MiniMaxPolicy`](../../src/personal_agent/plugins/llm/providers/minimax.py)、[`MiMoPolicy`](../../src/personal_agent/plugins/llm/providers/mimo.py) 和 [`DeepSeekPolicy`](../../src/personal_agent/plugins/llm/providers/deepseek.py) 处理推理模式、推理强度和工具传输差异 |
| 选择与装配 | [`ModelAdapter`](../../src/personal_agent/infra/model_providers/__init__.py)声明参数工厂、失败分类、重试策略和可选的传输工厂及路线发现函数。部署内名称唯一 |

公共编码器先建立请求内载荷，调用 `configure()` 确定允许的参数，再按能力编码并通过 `prepare_tools()` 处理工具协议。以 MiMo 为例，携带工具时采用 `tool_choice=auto`，按约束投影工具参数中的局部引用。模型调用、容量测量、重试及计量仍由各自的组件处理。[引用投影依据](../optimization/completed/tool-schema-reference-projection.md)

新增提供方由受信插件通过 `host_services` 提供 `ModelAdapter`。可直接复用 `OpenAICompatiblePolicy` 和内置传输。自定义传输通过 `AdapterBinding` 取得当前配置，按 `ModelTransport` 提供容量测量和单次发送。每次收到 `ModelSend` 时，必须在实际发送前执行容量检查、检查点及授权，返回已归档的原件。重试和协议修复由[模型生成流程](../adr/0117-llm-generation.md)统一协调。[四个提供方工厂](../../src/personal_agent/plugins/llm/providers/__init__.py)分别由同名部署插件装配。运行时只根据已注册项解析提供方，历史原件的本地解码不构造提供方。[目录刷新](../env.md#会话主模型路线) · [策略重构记录](../optimization/completed/model-provider-extensibility.md)

## 3. 追踪与原件

[追踪包装器](../../src/personal_agent/plugins/llm/llm/infra/observation.py)按配置选择完整或脱敏载荷，导出调用及已知用量。[结构化解析器](../../src/personal_agent/kernel/structured_parse.py)通过 [`log_llm_parse()`](../../src/personal_agent/kernel/llm_trace.py) 记录解析结果。恢复已登记调用时读取[请求与响应原件](core-architecture-current-state.md#8-持久化恢复与观测)，无需依赖外部追踪。

## 4. 横切实现的强制边界

[`CoreProvider`](../../src/personal_agent/orchestration/providers.py) 按部署装配策略记录器，入口检查、工具筛选和网关派发共用该实例。`PolicyDecisionEvent` 描述已作出的判断。可选的持久化写入失败时，[记录器](../../src/personal_agent/kernel/observability.py)记录异常。授权仍由策略和网关决定，业务回执由执行方提交。[审计隔离](../adr/0034-runtime-policy-audit-isolation.md) · [身份与工具投影](../mcpDesign/README.md#522-身份入口与能力可见性)

[横切约束](../devSpec/code-structure.md#51-横切关注点与显式组合)规定通用机制的适用范围。显式组合的设计参考为 [Spring AOP 的职责划分](https://docs.spring.io/spring-framework/reference/core/aop/introduction-defn.html)与[执行顺序](https://docs.spring.io/spring-framework/reference/core/aop/ataspectj/advice.html#advice-ordering)（2026-10-16 核对）。本工程的调用顺序由上述工厂与包装器确定。
