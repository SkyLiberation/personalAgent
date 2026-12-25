# 可观测与治理边界

**可观测数据解释系统发生了什么，不能反向成为业务事实、授权或 Completion 结论。** 当前工程按用途分别保存运行追踪记录、工具审计、子智能体的运行记录和评测归档，不使用一份通用事件流镜像全部状态。

## 1. 事实归属

| 记录 | 责任主体 | 可以证明 | 不能证明 |
| --- | --- | --- | --- |
| `InteractionTrace` | Conversation | 本轮输入、上下文组成、执行顺序、用量和最终消息 | Artifact 字节或子 Agent 运行状态 |
| 会话变更索引 | [共用 SQLite 会话追加事务](../adr/0074-session-append-transaction.md) | 用户可见提交的顺序、类型及来源引用 | 模型请求派发、网关尝试或业务完成 |
| 任务交付查询 | 已接纳的原用户轮及各领域 | 原任务收到的轮次、作业回执与交付物来源 | 浏览器实际展示及逐项验收 |
| 调用历史来源 | Journal 的历史激活与调用登记 | 某次冻结调用的节点版本、请求区块和直接替换 | 模型采用哪个事实及交付是否正确 |
| 工具审计与历史通用幂等记录 | 工具网关记录派发，持久化 Adapter 保留历史查询 | 调用是否获准和执行。旧账本保留已记录的重复与副作用引用，其中的确认字段来自当时的调用参数 | 用户目标已经完成 |
| 子智能体运行记录 | `AgentGateway` | 委托、provider task 和执行事实 | 父级目标是否完成 |
| E2E archive | 评测系统 | 冻结代码与配置下的用户结果、指标和校验和 | 其他版本或未覆盖场景的质量 |
| LangSmith trace | 观测 Adapter | 模型和运行阶段的诊断投影 | canonical 审计、权限或发布资格 |

日志、追踪记录和归档可以通过稳定身份互相定位，但禁止用 listener 或 converter 在它们之间同步第二份业务状态。

会话活动从主模型登记、实际派发、调度接手与结算派生。快照和增量读取会话提交引用的同一轮次修订。普通聊天只展示当前活动、有效审批和后台等待。网关尝试、外部副作用与模型原件继续从独立授权入口核对。[Web 活动契约](../api.md#sse-响应) · [职责决定](../adr/0071-session-activity.md)

会话选模查询区分下步选择、当前步骤绑定和最近派发。配置在每次物理尝试上记录逻辑路线、版本、有效档位及其来源。准备或本地拒绝不更新最近派发。[查询协议](../api.md#会话模型选择)

策略观测通过 immutable `PolicyDecisionEvent` 交给所属 Runtime 的 `PolicyDecisionRecorder`。组合根将同一实例注入工具网关、MCP 来源管理与 Conversation，存储目的地保持本实例绑定；管理员查询消费所属应用的既有存储。可选持久化失败仍记录异常并隔离，不提升为必需审计原子提交保证。决定及证据见 [ADR 0034](../adr/0034-runtime-policy-audit-isolation.md)，当前组合见[横切机制](../architecture/cross-cutting.md#4-横切实现的强制边界)。

入口并发访问空库时，两个策略事件可能同时初始化审计表。工具治理存储以数据库事务锁串行化该 Schema 初始化。锁只覆盖首次初始化事务，日常审计写入沿既有路径。

### 1.1 工具审计入库的 NUL 处理

**AUD-NUL-1** 要求成功返回的工具结果含 NUL（U+0000）时，正式工具入口仍返回结果并保存审计。Toolathlon `imagenet` 中，PDF MCP 搜索回包里的 NUL 导致 PostgreSQL 拒绝写入 `JSONB`，对话随即返回 HTTP 500。[原始运行](../../.tmp/ta3-1111-122140/run/imagenet/report.json) · [数据库复现](../../.tmp/imagenet-pdf-replay-20261111/report.json)

[PostgreSQL 工具审计存储](../../src/personal_agent/infra/storage/postgres_tool_governance_store.py)在序列化前直接移除入库副本的 NUL，覆盖嵌套字符串、对象键及同源文本列。对象键在移除 NUL 后重名时保留最后一项。其他字符和 JSON 的 `null` 值照常保存。运行时继续消费工具原始结果，存储继续使用既有表和事务。此转换沿用目标数据库写入前清理字符的做法。[Airbyte PostgreSQL 写入实现](https://github.com/airbytehq/airbyte/blob/1b74767395bfd2e13c4c632a640eb4811fab950b/airbyte-integrations/connectors/destination-postgres/src/main/kotlin/io/airbyte/integrations/destination/postgres/write/transform/PostgresValueCoercer.kt#L57-L78)

验收从正式工具 HTTP 入口回放已归档的两条搜索请求，复用相同 PDF、MCP 镜像和真实 PostgreSQL。含 NUL 的搜索须返回 HTTP 200，响应保留工具原文，数据库新增一条移除 NUL 的成功审计。无 NUL 的搜索须保持成功，响应与存入的工具结果相同。该验证覆盖工具派发和审计写入。

2026-11-11 的基线在审计插入时返回 HTTP 500。修复后的两个回放均返回 HTTP 200，各存入一条成功审计。第一条响应仍含原始 NUL，审计副本已移除。第二条审计与响应的工具结果一致。[基线日志](../../.tmp/audit-nul-20261111/baseline/web.log#L91) · [回放报告](../../.tmp/audit-nul-20261111/verified/report.json)

### 1.2 工具审计查询脱敏

工具网关把同一份证据写入 `payload.evidence` 和 `payload.output.evidence`。工具审计列表和幂等追踪共用存储适配器的读取投影。两个字段分别按自身条数生成占位符，共用同一条格式规则，修改占位符时只需改一处。Web 入口只允许显式选择 `reveal` 的管理员读取原始载荷。默认查询对载荷副本处理，保留空证据，对非空证据返回 `<redacted:N items>`。[审计查询投影](../../src/personal_agent/infra/storage/audit_redaction.py)

验收对照改动前后的查询投影，使用 2026-11-17 `canvas-arrange-exam` 归档工具审计日志第 303 行的非空证据记录，以及 §1.1 入库回放的 `call-10.json` 和 `call-11.json` 两条空证据记录。默认查询和显式显示原文时，完整载荷须与改动前一致，原载荷保持原值。三条记录的六项对照均通过，源码只保留一处证据计数和格式化。

### 1.3 按模型步骤查看工具调用

工具审计的 `origin` 为 `runtime` 或 `model`，后者携带原模型 `invocation_id`。管理员列表与结构化日志使用同一格式。跨进程确需派发时沿用原来源。现行数据库关联使用完整主体、会话、Turn、模型调用和工具调用 ID。[ADR 0063](../adr/0063-conversation-step-tool-observability.md)

步骤诊断固定已授权的 Turn 修订。`calls` 按原助手消息返回调用 ID。工具分类依据冻结声明，`conversation` 读取原步骤的结果及显式拒绝阶段和范围。`next_request` 复用历史下钻的区块解析，分别表示原结果或剪枝版、反馈、摘要来源、确定未携带、无下一步、证据不足和冲突。字符数取实发的结果区块，缺失原件或绑定时保留未知。`gateway` 区分无权限、无记录、审计不可用、本地处理、已记录及来源不能核对。可独立证明的执行次数与仍未结算的尝试分别返回。[Web 入口](../api.md#turn-查询与恢复) · [应用投影](../../src/personal_agent/application/conversation/observation/step_tool_view.py)

整轮查询中的工具详情位于 `snapshot.tool_steps`。`gateway.audit_ids` 对应一次批读封存的 `audit_rows`，步骤诊断和指标只关联一次。`audit_sample` 记录独立于 Journal 修订的采集时间及行摘要。晚到结算可在同一 Journal 修订内形成新的审计样本。每行保存执行进入、退出、时长和调用方超时。缺失退出时间时执行结果仍未知。`snapshot.model_calls` 保留逻辑调用的用途与步骤归属，压缩、核验等轮次级调用的 `step_no` 为空。每次模型派发使用独立身份，并按引用摘要检查原件。HTTP 首字节、首个有效模型增量和完整响应分别计时。[运行快照](../../src/personal_agent/application/conversation/observation/runtime_metrics.py) · [模型原件读写](../../src/personal_agent/plugins/core/session_data/model_invocations.py)

运行指标返回数值、单位、已观测样本数和适用样本数。工具执行总时长还标出有多少逻辑调用的执行次数未知。按工具名统计的超时按网关调用计数，包含排队期间到期且执行次数为零的调用。输入缓存命中率使用同批有效样本的缓存读取总量除以输入总量。提供方缺失字段时分别显示已知小计和完整总量。生产组合根装配纯函数，Web、CLI、LongDS 共用同一套计算。[指标定义](../../src/personal_agent/application/conversation/observation/metric_definitions.py) · [运行指标协议决定](../adr/0065-conversation-runtime-metrics.md)

用 `python scripts/read_conversation_metrics.py --snapshot <metrics.json>` 可从封存的 Web 响应离线重算。用 `--trace <turn.json> --originals <conversation_journal> --revisions <revision.json> ...` 可以从已授权的轮次修订和原件重新解释历史，用 `--step` 选择主步骤，用 `--audit-from <metrics.json>` 复用同主体、会话、轮次、修订和步骤的封存审计。[离线读取](../../scripts/read_conversation_metrics.py)

**AUD-DISPATCH-1**　[工具网关](../../src/personal_agent/governance/gateway.py)在结果校验后把同一次派发的 [Dispatch](../../src/personal_agent/governance/tool_pipeline.py) 交给 `_record_invocation`。审计从中读取原始回执、超时标志、调用方超时记录和限流标志。即使调用方收到 `invalid_result`，审计仍保留原始回执并单独记录校验错误。网关另行传入审批确认状态。

网关原先将四个字段分开传入，超时和限流标志还各有默认值。合并后，唯一调用点的实参从 12 个减到 9 个。将实参代入私有方法并消除局部别名后，两版模块的语法树一致。用 `.tmp/tools-split-1217` 下 `web/web.log`、`scopes-deploy.log` 和 `retry-read.log` 中的 6 条 `stock_lookup` 记录复核审计组装，涵盖成功、限流、调用方超时和瞬时失败。改动前后生成的事件与归档逐字段一致。此次回放未重新派发工具或写入 PostgreSQL。

### 1.4 会话、步骤与尝试的统计口径

在对话页展开「运行指标」，范围可选整段会话、整轮或主步骤。会话查询按主体读取完整 Journal 时间线，返回参与统计的轮次、修订号及各轮网关审计状态。离线用 `python scripts/read_conversation_metrics.py --session turn-1.json turn-2.json` 重算同一会话从第一轮起连续提供的整轮快照。跨轮先汇总适用样本，再求比率。历史轨迹中的核验、压缩及付费重试进入模型总用量，原生主步骤另有独立口径。[API](../api.md#turn-查询与恢复) · [组合查询](../../src/personal_agent/application/conversation/observation/runtime_metrics.py)

| 开发者要查什么 | DeepSeek Harness 与本工程的对应关系 |
| --- | --- |
| 一共跑了几轮、几步 | `sessionStats.turns/steps` 分别计有已关闭主步骤的轮数及关闭的步骤数。Journal 以当前主调用被消费作为步骤关闭点。步骤内的普通重试及窗口重建仍归同一步。运行指标按调用列出全部原件、实发尝试和可用用量。 |
| 模型等待与生成各用了多久 | `llmMs` 对应主步骤开始至助手消息组装完成的累计时间。`ttftMs/ttftSteps` 给出首个有效增量的累计等待和样本数。平均等待除以有观测值的步数。吞吐率用同一组步骤的 `decodeTokens / (decodeMs / 1000)`。物理尝试另按发送至首增量、首末增量计时。 |
| 工具并行时怎样算时间 | `toolMs` 对应原生工具调用至结果交回的逐项耗时之和。`tool.wall_ms` 在同一步内合并相交区间，`tool.executor_elapsed_ms` 累加实际进入执行器的尝试。按工具名可查调用次数、调用方超时，另有错误数、未配对调用及工具结果实际进入下一请求的 UTF-16 长度。 |
| 步骤之间的时间花在哪里 | `step.wall_ms` 累加已关闭步骤的起止间隔，`step.inter_step_idle_ms` 表示轮内相邻步骤间的空档，`turn.main_span_ms` 从第一主步开始到末步关闭。整轮受理至终答另见 `turn.elapsed_ms`。并行工具的累计时间可超过单步经过时间。 |
| 缓存、上下文和压缩如何比较 | 计费输入含缓存。命中率只对同时报出缓存读取和完整输入的样本加权。另列含缓存写入的未命中输入，以及读写均可核对时的净输入。上下文区分末主步实测输入、发送前估算和含输出及协议预留的容量预算。系统、工具和消息的组成按字符计量。按请求路由可查已知 token 和样本覆盖。缺少可核验的价格时不推算金额。 |

固定版本的默认会话统计与可选检查器各有自己的范围。本工程报告已组装请求，DeepSeek 的 `projectedTokens` 还能估计距上次实测后经过表层增删的下一请求。其压缩器可按替换区块估算被移除的 token，本工程的摘要检查点和发送前容量采用自身的估算器。上游可选工具页按结果事件的文本计字符，展示列表最多取前 12 条，还可纳入 Code Mode 的内层错误。本工程按模型发起的原生调用计错，并按实际进入下一请求的所有配对结果计字符。[默认会话投影](../../evals/agents/deepseek-harness/packages/session/session-stats/src/types.ts) · [上下文投影](../../evals/agents/deepseek-harness/packages/llm/token-meter/src/usage-projection.ts) · [可选统计页](../../evals/agents/deepseek-harness/packages/experimental/client-ui-stats/src/client/stats-aggregate.ts)

## 2. LLM Trace 脱敏策略

**LangSmith 默认关闭；启用后也只接收观测投影。** `PERSONAL_AGENT_TRACE_UPLOAD_INPUTS=false` 时，模型调用只上传用途、模型参数、消息数量、字符数、延迟和 token 等摘要，不上传用户消息、模型正文、工具参数或工具结果正文。

显式设置 `PERSONAL_AGENT_TRACE_UPLOAD_INPUTS=true` 才允许上传完整输入输出。这个开关不替代采样、外部项目权限和数据保留策略，也不能保证第三方库自动生成的全部 trace 都经过同一个脱敏策略。敏感生产数据仍需在进入外部观测系统前执行最小化和权限审查。

配置字段和启用方式见 [环境变量说明](../env.md#langsmith-可观测性)。代码存在或配置加载成功只证明观测机制可构造；只有实际 trace 才能证明某条生产路径已经被观测。

## 3. 动作协议诊断只允许显示字段名

**动作解码日志可以按配置显示未知字段名，但不能记录字段值或完整服务提供方响应。** `PERSONAL_AGENT_ACTION_DIAGNOSTICS_REVEAL_FIELD_NAMES=false` 是默认值，此时未知字段统一显示为 `<unexpected>`。显式设置为 `true` 后，解码器只显示符合标识符格式的未知字段名；参数值、完整 `arguments`、用户文本和服务提供方原始响应仍保持脱敏。

该开关只改变诊断投影，不改变 Proposal Schema、Admission、重试或 Completion。生产环境应保持关闭；本地有界诊断结束后应恢复默认值。配置方法见[环境变量说明](../env.md#基础配置)。

## 4. 治理与执行

模型只能提出动作 `Proposal`。策略与 Admission 判断权限、风险、预算和确认要求，执行网关产生执行事实，Verifier 与 Completion Gate 分别判断语义满足和结果契约。观测组件只记录这些阶段的输入、输出和错误，不修改决策。

工具的曝光、授权、结果结构、审计和幂等边界见 [工具设计](tools.md)。运行装配与 `InteractionTrace` 见 [当前 Runtime](runtime.md)。全局权力边界见 [当前核心架构](../architecture/core-architecture-current-state.md)。

现行会话通过 `ToolExecutor.validate_interaction_call` 取得工具准入校验结果。拒绝由 Conversation 转为自己的 `DecisionFeedback`，沿原调用交回模型。[工具准入入口](../../src/personal_agent/governance/registry.py) · [会话反馈契约](../../src/personal_agent/application/conversation/models.py)

提交 `ba618980` 删除了旧阶段准入契约的最后一个引用方。清理范围为旧契约模块及仅含包声明的入口。验收要求是旧模块和专用类型在源码、工程脚本与评测入口的引用归零，CLI、Web 和 Runtime 可加载，现行工具准入结果与会话反馈的 Schema 前后一致。若发现实际消费者或 Schema 差异，撤回删除并复核边界。 引用检查、入口加载和两份 Schema 的前后对照均已通过。

## 5. 评测与发布

评测归档必须绑定代码身份、配置、样本、评测器和 checksum。中间事件、工具调用、Artifact 或状态为 success 只能用于定位失败阶段，不能替代用户可观察结果。

证据分类、当前用例和发布资格分别由以下文档维护：

- [当前评测体系](../evals/README.md)；
- [评测执行与发布](../evals/04-running-and-release.md)。
