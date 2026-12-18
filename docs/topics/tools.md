# 工具声明与受治理执行

本文拥有当前工具声明、曝光、执行和结果契约。Conversation 的决策相位与最终交付由[Runtime](runtime.md)拥有；工具返回执行事实，业务状态由对应 Application 或领域服务维护。

## 当前生产链路

```text
Application Service
  -> 工具来源声明 ToolDefinition、业务入参和结果契约
  -> ToolRegistry 注册，ToolExecutor 读取当前定义
  -> Conversation 冻结本步可见动作及绑定
  -> 模型提出工具调用
  -> Application 校验本步声明、参数与预算
  -> ToolGateway 校验 Policy 并执行
  -> ToolArtifact -> 有界 ActionObservation
  -> Conversation 继续决策或提交最终结果
```

工具定义拥有参数、执行绑定、治理属性以及结果校验和渲染。Application 服务拥有业务写入、确认及领域不变量。组合根在 [orchestration/runtime.py](../../src/personal_agent/orchestration/runtime.py)装配真实服务、注册表、Policy 和持久化适配器。

[模块装配](../architecture/code-map.md#受信任模块装配)期间，普通工具工厂返回 [PluginContribution](../../src/personal_agent/orchestration/plugin_api.py)，只需在 `ToolGroup.definitions` 中声明工具。需要步骤处理、模型指引或持久执行时，在同一处登记相应行为。父子会话分开绑定，装配本身不授予权限。子会话访问本地工具还要满足该定义的委派规则。例如 [Bash 授权](../../src/personal_agent/application/conversation/bash_authorization.py)只允许获授权的前台操作。结果轮只接受显式登记的只读工具，包括文件读取、作业列表和输出。会话在生成步骤声明和派发前核对当前授权。步骤保存处理器版本与物理绑定，缺原版本时按原调用 ID 拒绝。MCP 加载器按会话当前目录装配，工作区确认和控制操作使用各自的本地入口。[步骤契约](../../src/personal_agent/plugins/core/tools/step.py) · [装配决定](../adr/0087-plugin-runtime.md)

[持久策略](../../src/personal_agent/application/conversation/tools/)构造 Bash、Artifact 写入、工作区编辑和检索实验的类型化请求，按各自规则处理期限和恢复。[通用受理](../../src/personal_agent/plugins/core/tools/admission.py)在同一次日志更新中核对原决定、作用域、操作绑定和接手区间。首次受理时调用策略冻结输入，重复受理核对已存请求。[受理记录](../../src/personal_agent/application/conversation/records/)保留受理身份和该操作的执行事实。会话读取各记录提供的未结清、预占、资源和压缩保留范围。已有执行是否未决独立于当前工具是否可见。恢复时找不到原策略会拒绝继续。

[Bash 工厂](../../src/personal_agent/tools/bash.py)按作业提交端口生成参数。[会话投影](../../src/personal_agent/application/conversation/tools/bash.py)核对执行器可用性、权限与预算，再附上当前读写范围。沙箱不可用时不向模型声明 Bash，也不发布 Skill 脚本输入目录。仍按原定义和命令核对已派发操作。作业控制独立于新进程启动，配置了作业服务时仍可查询和取消已有作业。

[作业工具](../../src/personal_agent/tools/jobs.py)使用查询、取回和取消端口。显式取回的版本保存在 `consumed_notice`，推送给会话的版本保存在 `deferred_notice`。两者均沿原投递标识结清，内部通知不进入模型结果。[执行边界决定](../adr/0086-capability-records.md)

[Web 装配](../../src/personal_agent/plugins/workspace/web.py)分别选择一个正文读取实现和一个可选的搜索实现。关闭搜索后仍可按授权读取指定网址。

模型原生动作由 `model_actions.py` 投影和解码。[会话工具](../../src/personal_agent/plugins/core/tools/session_tools.py)为新步骤筛选可用声明，恢复时从封存请求原样重建[步骤索引](../../src/personal_agent/plugins/core/tools/step.py)。解码按原步骤绑定业务分支和控制调用，已结算控制保留调用身份，避免重新绑定参数。Plan Mode 用 `exit_plan_mode` 提交完整方案给用户审阅，Todo 用 `todo_write` 更新任务进度。派发时可记录当前活动项的固定版本引用。组合根分别装配每项本地控制。声明和处理方式绑定本步，控制结果由 Conversation 提交。主循环也接受合法的 assistant 正文，回答模块统一生成 `FinalMessage`。[动作源码](../../src/personal_agent/application/conversation/model_actions.py) · [Plan 与 Todo 契约](../adr/0075-plan-mode-and-todo.md) · [原生交互协议](../adr/0045-native-intent-loop-and-recorded-model-output.md)

原生 `function.parameters` 直接表达业务参数。模型可见调用名来自本步 `ModelActionDefinition.name`。解码器从同一已存定义取得绑定身份和合法分支，并形成内部 `Proposal`。Artifact 与 `/tmp` 的分支按本步许可和实际路径单选。过期绑定按原调用 ID 返回拒绝。检索工具保留 `action`。`tool_edit` 使用 `strict=false` 保留可选的 `replace_all`，本地声明仍校验字段形状。参数类型、权限、接受摘要与恢复由原责任主体校验。[参数协议](../adr/0043-direct-code-agent-tool-parameters.md)

## 注册与曝光

组合根注册本地工具定义和每个启用的 MCP 来源。MCP 客户端握手后完整读取分页目录，来源校验全部候选后发布允许列表。收到目录变更时，暂停该来源的新派发，刷新成功后恢复。断线后重新握手。必需来源首次失败停止装配，可选来源先撤下自身目录。默认直接曝光。按需配置将简短目录放入 Step Context，已提交流水中的选择从下一步生效。[连接与目录决定](../adr/0060-tool-binding-and-mcp-source.md) · [部署配置](../env.md#mcp-工具接入)

[原生注册表](../../src/personal_agent/governance/native_registry.py)为每个预设单独维护定义、动态来源和限制。可信宿主使用 `AgentRuntime.tool_registry(preset_id)` 获取[契约](../../src/personal_agent/governance/tool_registry.py)。`register`、`register_source` 和 `restrict` 返回只撤销本次操作的函数，可交给 `ExitStack.callback`。多条允许清单取交集，拒绝项优先。静态名称在装配后保留，动态重挂产生新绑定。`subscribe` 通知本预设的注册、挂载和限制变动。来源内部刷新仍按实时目录读取，实际发给模型的声明变化见[即时通知](../architecture/hooks.md#agent-与-capability-的即时通知)。

[执行器](../../src/personal_agent/governance/registry.py)按入口生成定义。网关进入执行前再次核对当前绑定。[结果投影](../../src/personal_agent/plugins/core/tools/results.py)按工具契约控制内联大小，超限时由[原文保存插件](../../src/personal_agent/application/conversation/tool_result_spill.py)按原调用作用域写入。关闭保存或写入失败时保留截断提示和不可读取原因。`dispatch_settled=false` 必须保留，供批次决定是否停止补位。

`ToolGovernance.exposure` 区分四种声明：

| 声明 | 当前消费边界 |
| --- | --- |
| `public_agent` | 可以进入普通 Conversation 工具投影；调用时仍须通过参数、预算及 Policy 检查 |
| `scoped_agent` | 不进入普通 Conversation；存在明确受限调用入口时由该入口约束工具集合 |
| `workflow_activity` | 排除在会话模型工具和 Web 直接执行范围外 |
| `admin` | 不进入普通 Conversation；由管理入口承担适用权限检查 |

`list_interaction_tools()` 和 `validate_interaction_call()` 都只接受 `public_agent`。准入和派发分别按步骤绑定查找当前定义，[派发结果](../adr/0116-tool-dispatch.md)携带该定义的结果契约。工具注册、模型可见与获准执行是三个不同事实。资源可见性与能力投影的现行实现边界见 [Context](context-engineering.md#visibility-的定义与分层)。

[部署清单](../api.md#get-apicapabilitiesinventory)由 Web 经 `AgentService` 按预设读取各自根注册表的可见条目。MCP 操作按服务标识和远端原名归类，清单还包括未发现的部署映射。会话专用工具标记 `conversation_only`。`mcp_sources` 显示各服务的连接状态、映射数量、刷新方式、脱敏诊断和回收状态。业务工具的实际可用性仍以每次执行为准。[清单投影](../../src/personal_agent/orchestration/capability_inventory.py)

HTTP 直接执行通过 `invoke_direct()` 复用 Gateway；它有独立的身份及作用域入口，接口见 [API](../api.md#post-apitoolsnameexecute)。注册工具清单不等于普通模型可选工具清单。

Conversation 按部署和当轮权限筛选定义，将适用的业务确认动作交给原用例。Runtime 从初始材料、已提交回执及外置结果恢复当前可读范围。主请求还接收适用的控制动作及已配置的 Agent 委托动作。现行调用名及其可见条件见[本地工具列表](../context/tool.md#当前本地工具列表)。

`TurnContextComposition.model_action_definition_chars` 记录每轮动作定义的字符量。模型实际收到的菜单取决于该轮投影，不能从注册总数推导输入体积、误选率或用户结果。

## 输入、结果与错误

内建工具使用 Pydantic `ArgsSchema`，MCP 工具沿用 Server 的 `inputSchema`。Conversation 在执行前校验工具名和参数。原生工具调用的形状合法后，仍须通过 Application 准入。[MCP 输入契约](../mcpDesign/README.md#524-沿用上游输入-schema)

模型用 `tool_create_artifact` 新建草稿，提交 `filename`、`content_type` 和 `content`。用 `tool_edit` 编辑现有文件，提交 `file_path`、`old_string`、`new_string` 和可选 `replace_all`。

当前可编辑草稿返回新 Artifact 快照。任务容器的 `/tmp` 文件须先用 `tool_read_file` 读取，通过版本校验后原地写回。默认要求唯一命中，空替换文本表示删除。字面匹配将 CRLF 和 LF 视作等价。工具结果用原调用 ID 回给模型。[编辑契约](../optimization/to_verify/program-artifact-contract.md#模型编辑工具)

原生动作协议拒绝记录首个拒绝对象、字段诊断和同批原提议。整批均未执行。模型查看配对的原调用，或反馈中保留的未配对提议。未声明动作的反馈以当次可用工具和维护状态为依据，重复未知名共用原修复额度。参见[主循环拒绝反馈约定](../context/agent-loop.md#23-动作拒绝的重试上下文)和[名称反馈保真](../optimization/completed/unknown-action-name-feedback.md)。

工具契约的类型源是 [kernel/contracts/tool.py](../../src/personal_agent/kernel/contracts/tool.py)，包装函数由 [tools/base.py](../../src/personal_agent/tools/base.py)拥有。

| 契约 | 责任 |
| --- | --- |
| `ToolGovernance` | 分别声明业务效果、并发及重试安全性，并维护曝光、风险、确认、出网、限流和截止 |
| `ToolArtifact` | 表达 `ok`、业务 `data`、`error`、`error_kind` 与 `evidence` |
| `ToolErrorKind` | 区分未派发、参数或权限拒绝、执行错误、写结果未知和结果校验失败 |
| `ToolResultContract` | 校验成功数据并决定已提交结果如何供模型阅读和保存原件 |
| `ToolInvocationEvent` | 记录调用归属、输入输出、治理属性、执行耗时和策略结果 |

服务返回领域对象或用例结果，工具将其包装为 `content_and_artifact`。Gateway 使用 typed `ToolArtifact`，跨 HTTP、日志或交互输入边界时序列化。`ok=true` 说明工具执行成功；来源支持与用户结果继续由 [Verification 与 Completion](verification-and-completion.md)验收。

## Gateway、幂等与审计

[governance/gateway.py](../../src/personal_agent/governance/gateway.py)消费 `ToolGatewayContext.execution_scope`、执行模式、调用 ID 和来源平台，统一处理 Policy、直接 URL 域名限制、限流、截止、分类重试及审计。Gateway 在物理尝试前原子预留限流名额。Conversation 按相邻的并发组与独占调用派发，原调用顺序保持。超时后物理尝试尚未结清时停止本步剩余组。`allowed_domains` 约束直接 URL 的域名后缀，网络重定向和地址安全仍按实际执行边界判断。

**TOOLS-DISPATCH-01**　会话准入与实际派发分别维护 Policy 先于访问限制的短路顺序。由 `ToolGateway` 内部的一处检查维护该顺序，两处调用各自传入确认和审计参数。实际派发先检查适用的执行 grant。会话准入只记录 Policy 拒绝，实际派发按既有审计配置记录，技术重试只重新判定 Policy。

验收以源码为对照，检查重复顺序由两处减为一处，并将私有方法内联后对照完整模块语法树。复用[技能重复加载](../context/skill.md#6-实发请求示例)中同批的两个工具输入，通过 `ToolExecutor` 的准入及执行入口核对返回和审计。对相同输入启用既有部署拒绝规则时，准入与执行返回对应拒绝，实际工具尝试为零。若顺序、回执或审计有差异，撤回本次提取。源码对照和回放均通过。两条放行、两条拒绝的准入结果、回执、审计及尝试次数在改动前后相同。

Gateway 将 `ToolGatewayContext` 交给 LangChain 适配器。适配器经 `RunnableConfig.configurable` 传给工具，其中的 scope、合法资源及已接受请求摘要不进入模型参数。读取方只接受 `ToolGatewayContext` 实例，缺值或类型不匹配时抛出 `PermissionError`。[适配器和读取方](../../src/personal_agent/tools/base.py)

**TOOLS-CONTEXT-01**　调用配置的键名原有两处字面量。写入与读取在同一适配模块内共用一个私有常量，保留原配置键值和校验。`rg -n '__personal_agent_gateway_context' src` 确认字面量由两处减为一处。通过 `ToolExecutor.invoke_interaction` 回放[技能重复加载](../context/skill.md#6-实发请求示例)的两个同批调用，改前和改后回执逐字段一致。缺少上下文和字典上下文两种输入在改动前后均以同样的异常类型与消息拒绝。验证限于工具执行边界。

`write_artifact`、`retrieval_experiment` 和 `execute_python` 在派发前由原 Conversation Journal 保存确切请求，原 owner 保存回执后才形成 Observation。它们声明 `write_local`，不作为规划安全操作，也不由通用超时线程或自动重试启动第二次执行；恢复消费原请求和回执，未知实验先对账。各业务的幂等和恢复沿原 Command 与 Receipt 处理。

Gateway 通过 `PolicyEvaluator` 获取并审计决定。只有 `allow` 才进入执行，`require_confirmation` 与 `require_escalation` 在通用入口均产生权限失败。业务参数 `confirmed` 不构成确认凭据。待确认状态、确认后的恢复与幂等属于具体 Application。已有通用幂等记录仍可通过原审计入口查阅。[派发边界 ADR](../adr/0052-tool-policy-dispatch-gate.md)

[PolicyEngine](../../src/personal_agent/governance/policy/engine.py)先检查部署拒绝规则，再对 ReAct 工具检查允许名单和自主执行限制。到达调用确认分支时，工具和子 Agent 均按策略请求中的 `requires_confirmation` 判断；高风险配置字段仍可读取，在该分支中不影响现行结果。

内部分支简化以清理前源码为对照：在确认声明、部署配置、风险级别是否为高及是否含禁止副作用的 16 种布尔组合中，确认条件均等价；其余策略方法、ReAct 判断和审计规则值保持。已清理无调用方的旧规划校验，分层、导入及 diff 检查均通过。

**TOOLS-POLICY-TYPES-01**　工具网关从 `ToolGovernance` 读取风险级别和副作用，再通过 `PolicyInput` 交给组合根装配的策略引擎。ReAct 谓词曾在内部将两种类型放宽为 `str`，使谓词参数和禁止集合的声明失去同一组字面量约束。移除两份本地类型别名，直接复用工具契约的 `RiskLevel` 和 `SideEffectType`。策略模块继续负责禁止集合及判定顺序。[策略请求](../../src/personal_agent/kernel/contracts/policy.py) · [ReAct 谓词](../../src/personal_agent/governance/policy/invariants.py)

用 `typing.get_type_hints` 核对四处谓词参数从 0/4 提升到 4/4 使用工具契约，并检查禁止集合的元素类型。对照改动前后的语法树，除类型别名导入和集合注解外须完全一致。入口加载和分层检查用于发现导入回归。若发现判断逻辑或加载差异，撤回本次注解调整并复核依赖方向。类型对照、完整语法树对照和分层检查均通过。CLI 帮助可加载，Web 应用工厂和 Runtime 组合根可导入。

工作区变更用例准备命令、接收确认并记录回执。Conversation 在确认前暂停派发，在恢复时读取原操作状态并继续处理。[工作区变更用例](../../src/personal_agent/application/conversation/workspace_changes.py)

工具审计写入 `tool_audit_events`，查询和脱敏规则由[可观测与治理](observability-governance.md)拥有。[依赖图](../mermaid/tools-model-layer-dependencies.md)只展示现行责任关系。

## 搜索、读取与内部核验

`web_search(query, limit)` 返回发现摘要；`web_read(url)` 返回指定来源正文。长结果保存为会话文件，模型用回执给出的路径调用 `grep_file` 定位正文、用 `read_file` 按行读取。Runtime 检查路径对应本任务的已授权来源。搜索后端固定调用 `rg`；正文和引用契约见 [Context](context-engineering.md#网页来源正文保留与重读)及 [ADR 0024](../adr/0024-plain-source-tools-and-inline-citations.md)。

检索实验在领域交付入口核对原执行事实、冻结配置及文件。当前会话没有注册整稿核验工具。适用范围见[核验专题](verification-and-completion.md)。

研究实验用不可变 Artifact 程序和配置快照。模型可创建草稿或从确切快照编辑派生新版本，并通过 `retrieval_experiment` 执行开发实验、冻结结果或评测冻结方案。结果摘要从同一不可变原件投影 publication，组合和冻结消费原业务结果引用。模型按真实指标和原件选择工作，代码负责权限、输入绑定、评分、隔离、状态和交付不变量。[研究设计](../optimization/to_verify/research-experiment-protocol.md#2-受限实验能力)

读取、搜索和编辑 Artifact 使用材料或回执提供的 `file_path`。检查 Artifact 使用 `resource_id`。Runtime 从当前获准集合恢复唯一完整引用和不可变字节，未知、歧义及跨主体引用会被拒绝。续读参数由文件路径和正文坐标组成。[文件路径契约](../context/tool.md#会话文件替换决定)

分析脚本由获准的 Bash 执行，文件操作和进程各自检查会话目录授权。受限检索实验使用独立部署及实验回执。[会话沙箱](../adr/0076-session-workspace-sandbox.md) · [实验执行协议](../optimization/to_verify/research-experiment-protocol.md)

## 证据入口

工具选择、参数、曝光、授权和错误恢复分别按 [QLT](../devSpec/quality-security.md#1-测试职责与覆盖)选择真实 E2E 检查点或 Offline Eval；历史单元测试只读保留。待验证方案见[候选索引](../optimization/to_verify/README.md)。
