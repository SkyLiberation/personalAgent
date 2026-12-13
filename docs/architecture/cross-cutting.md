# 横切机制与 AOP

横切关注点是多个调用边界共同需要的技术职责，例如追踪、用量、限流和协议内重试。本工程优先通过 typed Port 包装器、中间件和上下文管理器显式组合这些职责，使业务代码围绕目标、事实与合法迁移组织。

本文拥有现有组合、装配与证据；通用机制选择由[编码质量 skill](../../.agents/skills/write-quality-code/SKILL.md#2-隔离切面保持业务主流程清楚)拥有，强制边界由 [COD](../devSpec/code-structure.md#51-横切关注点与显式组合)拥有。当前组合复用既有包装器；新机制仍须满足 [ARC 框架准入](../devSpec/architecture-ownership.md#4-framework-capability-准入与边界)和 [EVD 复杂度准入](../devSpec/change-evidence.md#5-复杂度说明complexity-justification)。

**调用边界可以独立观测。** 工具、模型和工作区文件在各自入口报告 Capability 事件，主循环报告 Agent 事件，已提交的 Session 事件由 Conversation 投影。[三域接入](hooks.md#按用途选择入口)说明订阅、失败与释放。下表列出各调用边界保留的控制和审计职责。

## 1. 现有实现与责任

| 关注点 | 当前实现与装配 | 责任边界 |
| --- | --- | --- |
| HTTP 认证与入口限流 | [AuthMiddleware](../../src/personal_agent/adapters/web/auth.py)，由 Web 应用装配 | 认证身份与传输限流；不替代业务资源和工具授权 |
| 模型调用准入 | [会话模型目录](../../src/personal_agent/infra/session_model_catalog.py)在派发时核对目的地。固定模型工厂装配 [`GovernedModelClient`](../../src/personal_agent/capabilities/model_resolution.py) | 授权范围限于当前模型请求。业务结果由调用方解释 |
| 模型 Provider 参数 | [策略契约](../../src/personal_agent/kernel/model_provider.py)及[配置工厂与独立实现](../../src/personal_agent/infra/model_providers/)，在构造时选择并注入 | 公共编码与厂商规则分别拥有；不持有 SDK Client，不接管业务、重试或恢复 |
| 模型重试 | [ModelDispatchExecutor](../../src/personal_agent/infra/model_retry.py) | 按单次物理派发的失败分类、剩余额度和截止时间决定重试。SDK 自带重试由 Adapter 禁用。 |
| 模型用量 | [用量契约](../../src/personal_agent/capabilities/contracts/model_usage.py) | 适配器从每次完整响应提取输入、缓存、输出和推理 token。预算、诊断和 LongDS 读取同一口径，缺失字段保留为空 |
| 模型 HTTP 诊断 | [HTTPX 回调](../../src/personal_agent/infra/model_transport.py)由 `OpenAIModelClient` 装配 | 按尝试记录传输阶段、响应进度和对端。诊断随故障上报，不参与计费 |
| 外部模型追踪 | [`ObservedStructuredModelClient`](../../src/personal_agent/infra/structured_model.py) | 按配置导出追踪及已知用量 |
| 工具治理 | [`ToolExecutor`](../../src/personal_agent/governance/registry.py)查找工具并交给 [`ToolGateway`](../../src/personal_agent/governance/gateway.py) | 网关检查许可与审批绑定，负责重试和审计。[工具管线](../../src/personal_agent/governance/tool_pipeline.py)负责时限、限流、单次委托和结果校验 |
| 策略观测 | [`PolicyDecisionRecorder`](../../src/personal_agent/kernel/observability.py)接收[策略事件](../../src/personal_agent/kernel/contracts/policy.py) | 记录策略已作出的决定。[错误隔离](#4-横切实现的强制边界) |
| 业务确认与迁移 | [工作区变更用例](../../src/personal_agent/application/conversation/workspace_changes.py) | 业务 owner 拥有 Command、确认绑定、合法迁移和恢复，通用切面不接管这些判断 |

这些实现共享横切分离的设计思路，尚未形成统一 AOP 引擎。工具网关包含其协议内的执行策略，不能与模型重试合并成自动重跑任意操作的全局切面。

## 2. 模型调用的实际组合

`AgentService` 从 typed `Settings.prompt_language` 取得不可变 `PromptCatalog`，显式装配到 Runtime、Conversation、工具及模型工厂。默认中文，英文资源由 `kernel.prompts.create_prompt_catalog` 注册；Application 拥有业务指令，Adapter 拥有结构化包装和修复指令。Schema 说明／标题在 Adapter 发出前投影，原校验模型、字段和历史事实不变。语言与 Provider 分别配置，不通过全局变量或模型品牌选择语言。资源、版本及拒绝规则由 [Prompt 模块规范](../../src/personal_agent/kernel/prompt_templates/AGENTS.md)拥有。

工程自有长指令以 Markdown 标题和原段落组织，短反馈可直接为正文。主循环通过同一 Catalog 呈现附件、原生工具回执和 Runtime 反馈。内部事实仍由原有 typed 契约维护。第三方独立提示由其原契约拥有。[主循环上下文](../context/agent-loop.md) · [历史表达迁移](../optimization/completed/prompt-markdown-presentation.md)

工程生成的读取、搜索、截断和拒绝反馈使用本实例的 `PromptCatalog`。用户原话、来源正文和捕获输出保留原文。Pydantic 校验可通过 `ValidationInfo.context` 取得同一份目录。`CaptureService` 接收显式目录，未提供时按自身配置创建。

### 会话主决策和固定模型调用

[Dishka 提供方](../../src/personal_agent/orchestration/providers.py)分别装配会话模型目录和固定的结构化模型客户端。判断一次调用在哪里取得授权，先看调用方拿到哪一种句柄。

| 路径 | 调用与准入顺序 |
| --- | --- |
| [会话主决策](../../src/personal_agent/application/conversation/model_decision.py) | [`DeployedSessionModelCatalog.prepare()`](../../src/personal_agent/infra/session_model_catalog.py)为步骤已选定的模型创建一次性调用句柄。首轮容量测量和发送共用注册版本。`generate()` 校验请求及续接身份，经可选追踪后派发。实际发送前重新核对主体、已发布路线、目的地和凭据并申请许可 |
| [固定客户端工厂](../../src/personal_agent/infra/structured_model.py) | `build_structured_model_client()` 选择结构化适配器，`build_chat_model_client()` 构造文本和原生工具适配器。调用从 `GovernedModelClient` 进入，经可选追踪到达协议适配器 |

两条路径都通过适配器处理协议编码、响应解码和请求允许的输出修复。[`ModelDispatchExecutor`](../../src/personal_agent/infra/model_retry.py)负责物理派发与可重试故障。提供方策略解释服务方差异。外部追踪开关不改变授权责任。[步骤绑定](../adr/0072-session-model-selection.md)

### 请求、响应与恢复

[`ModelCalls`](../../src/personal_agent/application/conversation/model_calls.py)组织模型调用，和[调用记录组件](../../src/personal_agent/application/conversation/model_invocations.py)协作。下列参数属于模型调用协议，独立于会话事件的订阅。

| 参数 | 职责 |
| --- | --- |
| `before_send` | 在新增物理发送前检查预算 |
| `response_sink` | 在业务解码前接收完整响应，保存原件。Journal 按尝试身份登记引用和用量 |
| `continuation` | 恢复已登记调用，优先消费已有响应，校验接续身份 |

Web 主会话把待重试交回 Journal，由宿主到期接续。停止与获取派发权在同一轮次修订裁决。摘要和其他独立调用共用传输执行器，在各自调用期限内等待。明确的主步骤窗口拒绝只交给 Conversation，只有提交的历史替换能让拟发送输入严格下降时，才在原 Step 登记一份替换调用。[恢复决策](../adr/0073-model-request-recovery.md)

模型适配器在一次调用内合并 SDK 流式增量，记录首个有效增量，并从完整响应提取用量。调用参数收齐后才进行解码。工具调用和正文并存时由主决策优先处理工具。[传输诊断](hooks.md#模型传输-hook) · [原生决策与恢复](../adr/0045-native-intent-loop-and-recorded-model-output.md)

原生工具续接使用 typed exchange。Adapter 按同一传输身份及模型验证原生回放，跨路线时成对编码公开调用与回执，目标协议无法表达时在发送前拒绝。完整响应、实际模型名及源专用字段保留在不可变原件。Conversation Journal 记录实际响应和费用，业务结果、拒绝及控制接纳由各自 owner 产生。[原生工具与压缩](../adr/0042-native-model-tool-continuation.md) · [跨模型接续](../adr/0072-session-model-selection.md)

会话运行期间和交付后的页面变化由 [Web 会话观察](../api.md#sse-响应)提供。外部子智能体的事件由 [`AgentGateway`](../../src/personal_agent/agents/gateway.py) 从对应适配器消费并写入子运行记录。排查会话步骤时用[轮次和调用坐标](core-architecture-current-state.md#8-持久化恢复与观测)关联这些记录。

### 提供方参数

生成式 Provider 在构造时由配置与[唯一策略工厂](../../src/personal_agent/infra/model_providers/__init__.py)选定，SDK 请求过程只调用注入的 `ModelProviderPolicy.prepare_chat_parameters()`。未显式声明时识别已知官方 hostname；自定义服务可以使用注册 ID。未注册 ID 在装配时明确拒绝，不能静默降为通用服务。配置加载器只向相同实际 provider/endpoint/model 的消费者继承 canonical 附加参数；独立绑定、显式空对象和非法 JSON 仍分别表示独立配置、清空与拒绝。`model_override` 选择不同模型时使用该模型的服务方默认值，环境契约由[环境说明](../env.md#provider-选择与参数绑定)拥有。

| 职责 | 唯一实现与直接协作者 |
| --- | --- |
| 共享 typed 契约 | [`kernel/model_provider.py`](../../src/personal_agent/kernel/model_provider.py)：provider ID、官方端点识别、`ChatModelCapabilities` 和 `ModelProviderPolicy` Protocol |
| 公共编码 | [`OpenAICompatiblePolicy`](../../src/personal_agent/infra/model_providers/openai_compatible.py)：合并默认值、校验受管字段/effort、按能力投影 token 和采样字段；`ChatParameters` 仅持有单次请求的外部 SDK 载荷 |
| 服务方规则 | [`MiniMaxPolicy`](../../src/personal_agent/infra/model_providers/minimax.py)、[`MiMoPolicy`](../../src/personal_agent/infra/model_providers/mimo.py)、[`DeepSeekPolicy`](../../src/personal_agent/infra/model_providers/deepseek.py)：分别处理实际模型的 thinking/effort 和工具传输差异 |
| 选择与装配 | [`ProviderFactory` 注册表](../../src/personal_agent/infra/model_providers/__init__.py)绑定参数工厂及可选的失败解释规则。`build_provider_policy()` 构造本次使用的策略 |

公共编码器先建立请求内载荷，调用 `configure()` 确定允许的参数，再按能力编码并通过 `prepare_tools()` 处理工具协议。以 MiMo 为例，携带工具时采用 `tool_choice=auto`，按约束投影工具参数中的局部引用。模型调用、容量测量、重试及计量仍由各自的组件处理。[引用投影依据](../optimization/completed/tool-schema-reference-projection.md)

新增提供方时，在 `infra/model_providers/` 实现策略，使用 `ProviderFactory` 绑定构造器并在注册表登记标识。只需调整静态能力时可复用 `OpenAICompatiblePolicy`。动态协议差异由对应策略实现。应用层继续依赖共享的策略契约。

外部协议适配、追踪和重试的职责分别由策略和上述包装器承担。服务方策略接入的验证范围见[策略重构记录](../optimization/completed/model-provider-extensibility.md)。结构化解析器通过 [`log_llm_parse`](../../src/personal_agent/kernel/llm_trace.py) 记录解析结果。

## 3. 选择最小隔离机制

| 需要隔离的变化 | 现行机制 |
| --- | --- |
| HTTP 身份、请求限流 | Web 中间件 |
| 单次模型调用准入、追踪与传输诊断 | 准备句柄、显式包装器与请求级回调 |
| 轮次事实采集、决策反馈、终答前通知 | [Conversation 事件与同步扩展](hooks.md#按用途选择入口) |
| 业务对象能否迁移、是否获准执行、能否交付 | 业务用例显式检查，消费相应的授权和回执 |

## 4. 横切实现的强制边界

通用约束见 [COD](../devSpec/code-structure.md#51-横切关注点与显式组合)。

[`CoreProvider`](../../src/personal_agent/orchestration/providers.py)按部署装配策略记录器，入口准入、工具策略筛选、网关派发和会话作用域检查等路径共用该实例。`PolicyDecisionEvent` 描述已作出的策略判断。可选持久化写入失败时，[记录器](../../src/personal_agent/kernel/observability.py)记录异常。执行许可仍由策略和网关判断，业务回执由执行方提交。[审计隔离](../adr/0034-runtime-policy-audit-isolation.md) · [身份与工具投影](../mcpDesign/README.md#522-身份入口与能力可见性)

## 5. 变更时如何验收

变更说明、行为保持对照、验证升级和退出要求统一执行 [COD 横切约束](../devSpec/code-structure.md#51-横切关注点与显式组合)，证据类别由 [EVD](../devSpec/change-evidence.md#12-按实际影响选择证据)判断。通过后同步本页的现有实现、装配与顺序。

## 6. 外部机制依据

以下为 A 级官方文档，复核日期为 2026-10-16；动态页面不绑定本工程依赖版本，外部机制不能证明本工程效果。

| 来源 | 可确认机制 | 本工程取舍 |
| --- | --- | --- |
| [Spring Framework：AOP Concepts](https://docs.spring.io/spring-framework/reference/core/aop/introduction-defn.html) | 横切关注点、切入点、advice；建议选用满足目标的最小能力 advice | 借鉴职责隔离与最小拦截，使用现有 typed Port 显式组合；不引入 Java 代理和自动织入 |
| [Spring Framework：Advice Ordering](https://docs.spring.io/spring-framework/reference/core/aop/ataspectj/advice.html#advice-ordering) | 多个 advice 的执行次序需要明确约束 | 本工程顺序由工厂代码显式表达，不依赖隐含优先级 |
