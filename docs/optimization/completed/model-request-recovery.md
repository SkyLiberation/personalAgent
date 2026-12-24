# 模型请求失败后的重试、结束与上下文恢复

**实施结果。** 模型请求失败已有三条正式处置路径。明确拒绝结束当前调用，临时失败交由单次派发执行器安排普通重试，主请求窗口溢出可在同一步按压缩后的上下文重建一次。Web 等待可停止，重启先对账原件。部署使用新数据目录，现行装配见[模型调用组合](../../architecture/cross-cutting.md)。

## 1. 原问题与设计依据

2026-11-30 的 personalAgent 归档版本为 `4328e0b7`。同一笔 `agent_interaction_turn` 先后收到 3 次 HTTP 429，候选请求体 SHA-256 相同，每次传输的尝试 ID 不同。三次诊断的 `error_type` 均为 `rate_limit_error`，消息均明确指出 Token Plan 用量上限并附 `(2056)`。日志记录两次计划等待，分别为 2 秒和 4 秒。Web 最后返回 `provider_rejected`、`retryable=true` 和“上游模型服务暂时过载”。这是一轮调用的三次尝试。该批次前 14 轮已有交付，第 15 轮中断，整题未评分。[三次请求与等待](../../../.tmp/ld-rem-1130/t22/personal-volume/personal/server.log) · [首次拒绝](../../../.tmp/ld-rem-1130/t22/personal-volume/personal/sdk/3eda8df69f7f4cf1893ee0229811ab71.candidate.response.json) · [第二次拒绝](../../../.tmp/ld-rem-1130/t22/personal-volume/personal/sdk/db64c3c7101e4379b5f108fae7141b30.candidate.response.json) · [第三次拒绝](../../../.tmp/ld-rem-1130/t22/personal-volume/personal/sdk/ef19c46d6a7a4f83b0d8939035f41862.candidate.response.json) · [Web 响应](../../../.tmp/ld-rem-1130/t22/personal-volume/personal/turn-15.response.json) · [批次结果](../../../.tmp/ld-rem-1130/t22/outcome.json)

当前工作树的生产源码为 `904f3644`。同一个 `retryable` 标志先由适配器按 HTTP 状态设置，随后被普通重试、调用结算、宿主恢复和 Web 错误投影分别解读。重试次数又分散在路由恢复和请求包装器中计算。业务后果是一次误判可以同时导致重复派发和错误提示。依据是上述额度样本。重启、取消竞态和远端超限属于接下来要验证的边界。[适配器和重试循环](../../../src/personal_agent/infra/structured_model.py) · [路由恢复计数](../../../src/personal_agent/infra/session_model_catalog.py) · [调用结算](../../../src/personal_agent/application/conversation/model_invocations.py) · [会话宿主](../../../src/personal_agent/orchestration/session_drive.py) · [Web 错误投影](../../../src/personal_agent/adapters/web/routes/conversation_errors.py)

DeepSeek Harness 固定版本 `841f76d3` 提供三处参考。提供方适配器先识别额度与窗口拒绝，普通重试依据路由策略决定等待，压缩器依据会话的实际替换进展申请重新请求。默认 Loop 执行下一次尝试。personalAgent 用已有模型 Port、显式装配和 Conversation Journal 实现这三处交接。单给 Web 增加额度文案会保留两次多余请求；只给适配器增加布尔分支仍会把恢复和宿主终态绑在同一个标志上。通用错误事件总线则要求订阅者协商决定权，当前只有普通重试和上下文重建两个明确消费者。[拒绝分类](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/llm/llm-deepseek/src/transport.ts#L28-L52) · [路由重试](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/llm/llm-retry/src/index.ts#L185-L237) · [压缩生效判据](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/compaction/compaction-basic/src/index.ts#L240-L283)

## 2. 谁决定什么

每次物理派发只有一个入口，每个决定都有唯一消费者。

| 职责与权威事实 | 输入、输出与代码落点 |
| --- | --- |
| **Provider 适配器解释一次服务响应** | 在 `infra/model_providers/` 的协议实现中将 SDK 异常、状态、错误体及响应头归一为 `ProviderFailure`。公共契约放在 `capabilities/contracts/`，携带原因、上游状态、可选的规范化等待提示，并关联本次 `attempt_id`；脱敏诊断另外保留。公共 HTTP 解释器处理缺少厂商特征的情况，MiniMax 实现优先识别该路由的明确额度拒绝。消息中的额度说明及末尾 `(2056)` 是实样格式。相同数字出现在其他厂商或普通文本中不能得出同一结论。 |
| **模型调用执行器拥有同一请求的普通重试** | `infra/model_retry.py` 根据失败原因、绑定路由的策略、已派发尝试和调用时限，决定结束或在指定时间重试。协议层委托它发送当前拟发请求，底层适配器每次只做一次 SDK 派发。结构化调用、会话主决策和独立辅助调用的工厂共用这一实现，各自提供预算、截止与记录接口。会话路由目录负责选路、准备一次性句柄和复核出站授权，把历史尝试交给执行器统一计数。 |
| **Conversation 拥有主步骤和可见历史** | 主决策消费执行器交回的结果。只有主请求出现明确的远端窗口超限，才交给现有历史压缩能力；成功缩短后重新构造请求。独立摘要或子会话按自己的调用边界结算，摘要调用失败不能递归启动主步骤溢出恢复。完整响应的解码与有界协议修复仍由原生动作或结构输出模块决定；真实工具参数的业务校验由工具执行方负责。 |
| **Journal 和原件库存事实，宿主及 Web 消费结果** | 用现有调用记录保存派发、失败、完整响应引用、未知用量及步骤处置。宿主读取已经提交的步骤状态决定是否接续；存在未结算的工具副作用时先走原有恢复路径。REST、会话流、刷新回看及诊断面板从同一已归类原因和步骤结果派生展示。原始厂商消息只进入有权限的诊断。 |

正式路径为 Web／SessionDrive → Conversation → 准备好的模型调用 → 协议编码与解码 → 单次派发及其重试执行器 → 选定 Provider。各层通过模型 Port 和注入的调用记录接口交接，`infra` 既不读取会话数据库，也不调用压缩器。现有装配分别在会话路由目录、独立模型工厂和 Conversation 组合根。修改 MiniMax 错误格式只涉及 MiniMax 协议实现；调整等待上限只涉及路由策略；调整摘要选区只涉及历史压缩。[代码地图](../../architecture/code-map.md) · [Provider 工厂](../../../src/personal_agent/infra/model_providers/__init__.py) · [会话模型装配](../../../src/personal_agent/infra/session_model_catalog.py) · [请求准备协作者](../../../src/personal_agent/application/conversation/request_hooks.py)

**依赖与装配。** 错误解释器是 Provider 实现的私有协作者。现有 Provider 工厂按同一注册项组装参数策略和错误解释器，SDK 异常只在 `infra` 内流转。位于 `kernel` 的参数接口继续只表达参数能力，避免从底层反向导入模型 Port。会话路径和独立模型工厂向协议处理传入同一个执行器实现；实际发送时沿用当前授权句柄。调用侧只处理三个有明确消费者的结果：完整响应交给解码器；待重试携带失败尝试引用和最早派发时间，交给等待方；结束携带失败引用及停止原因，交给调用方。会话拥有持久等待，独立调用在自身期限内本地等待。恢复普通失败的决定始终由执行器作出。

## 3. 从一次失败走到用户结果

| 实际输入 | 恢复动作 | 用户及观察者能核对的结果 |
| --- | --- | --- |
| 明确套餐耗尽或鉴权失败 | Provider 返回 `quota_exhausted` 或 `authentication`，执行器结束自动派发。Conversation 记录原因并在可以安全结算时结束该轮。 | 额度样本首次拒绝即提示“模型服务的套餐额度已用尽，请检查提供方账户额度”。上游 HTTP 429 可以作为独立诊断字段保留。应用自己的 token 预算仍有独立原因。 |
| 普通临时限流、超时、连接中断或明确的暂时服务错误 | 执行器对可恢复原因使用当前路由的有界次数。有效 `Retry-After` 指定最早重发时间；发送端解析秒数或 HTTP 日期，无有效提示时使用本地有上限的指数退避。超过路由允许等待或 Turn 剩余时限时交回限流或时限结果。未知的普通 400 和其他不可分类拒绝结束本次调用。 | 延迟 5 秒的服务提示对应一次到期后才允许的重发。已结束、取消、路由撤权、预算耗尽的调用都不能取得派发权。 |
| 本地预检放行，服务方明确报告窗口溢出 | 执行器把 `context_overflow` 交回主决策。Conversation 在相同主体、路由、工具绑定和本步已接纳输入下尝试安全裁剪或摘要，确认历史替换已提交且拟发输入估算严格下降后，最多重建一次。无法缩小、普通参数错误、再次溢出均结算对应失败。 | 用户留在原 Turn，先前工具结果保持配对，工具执行次数不随重建增加。等待 Step 的新输入在后续 Step 领取。[既有溢出对照与样本](../../vsDSH/2026-11-21-context-overflow-recovery.md) |
| 有完整回包，但动作 JSON 不合协议，或已派发工具返回业务错误 | 协议修复消费已归档的响应和原修复额度；工具层把业务拒绝作为对应调用的反馈交回模型。若发修复请求时又遇到瞬时传输故障，重试的是这份修复请求，并计入原调用的技术重试额度。 | 相同的完整响应只解码或结算一次；模型继续拥有修正动作和决定后续步骤的权力。[动作修复](../completed/conversation-action-protocol-recovery.md) · [用量依据](../completed/model-retry-usage.md) |

**等待与取消。** 主会话宿主在独占会话写入边界里驱动轮次。计划等待时将失败尝试及允许再发的时间写入同一 Journal，交还执行权并释放会话和轮次写锁。宿主按到期时间接续，重启读取同一计划。直接恢复遇到等待时返回 202，调用者可在写锁外观察原轮。服务端停止命令绑定到认证主体和 Turn，与获得派发权在同一轮次修订裁决。取消先提交时新增派发为零，派发先获准时按真实结果结算。浏览器断线只停止订阅。[宿主驱动](../../../src/personal_agent/orchestration/session_drive.py) · [前端请求](../../../frontend/src/api.ts)

**终态和对外契约。** 失败分类回答“发生了什么”，步骤处置另行回答“系统下一步做什么”。同一临时限流可以产生待重试，也可以因重试次数耗尽而结束。对服务端已接纳的 Turn，Conversation 在现有结算入口写入终态及失败尝试引用；宿主得到该终态即可结束驱动。REST 错误与会话终态复用同一只读投影，输出稳定的 `reason_code`、用户提示及可选的上游状态，移除供调用方自行推断自动重试的 `retryable`。额度样本的同步 REST 设计为 HTTP 503、`reason_code=provider_quota_exhausted`、`provider_status_code=429`；异步提交仍返回受理回执，最终失败从该 Turn 读取。HTTP 状态只表达访问结果，持续订阅、读历史和重新提交新任务有各自的语义。登记或归档失败交给持久化恢复，已发生且结果未决的工具操作继续受原执行边界保护。

## 4. 原件、重启与计量

| 身份 | 如何延续 |
| --- | --- |
| Step | 用 `turn_id + step_no` 标识一次主决策，固定模型选择、出站目标、工具与已接纳输入。所有普通重试沿用该 Step。 |
| 一份冻结的逻辑请求 | `invocation_id` 只指向一份原始请求，绑定 `request_digest` 和 `context_projection_ref`。普通技术重试复用此身份。发送后溢出恢复可在同一 Step 持有前后两份冻结请求，新 `invocation_id` 引用被替代请求。Journal 保留两份原件及失败记录，只有当前请求可派发。 |
| 一次物理派发 | 每次发送分配独立 `attempt_id`。记录它属于哪份冻结请求、当前是原始发送还是某次协议修复，以及技术重试所接续的尝试。协议修复变更实际发送内容，实发原件／摘要标识必须可以还原该次修复。等待计划不消耗一次派发额度。 |

普通重试预算在主 Step 的已派发记录上统一扣减，压缩换请求不能重置余额。辅助调用按自己的调用身份计数。路由热更新后的剩余次数取首次绑定上限与当前路由上限的较小值，扣除实际消耗。每次真正发送前重新验证主体授权、目的地、预算、取消及期限。完成的响应先归档再解码；迟到响应按原 `attempt_id` 归档和计量，只有当前有效请求中被接纳的响应才能生成新的工具动作。缺少用量保持未知。重复唤醒和重复投递以已有修订及尝试身份去重。[步骤绑定 ADR](../../adr/0072-session-model-selection.md) · [现有原件与调用结算](../../../src/personal_agent/application/conversation/model_invocations.py)

重启先从原件库对账，再由执行器和 Conversation 分别接续普通重试或上下文重建。有完整响应就读取原件；有明确额度拒绝就重放失败结果；有等待计划就检查到期与取消；只有派发记录而无回包或失败原因时标记结果未知，若仍获准且有剩余额度，按原模型调用的技术重试资格执行。系统只承诺本地结算和工具提交去重，远端已处理但本地未收到的模型请求可能再次产生费用。溢出替换的“旧请求失效、新请求生效、恢复额度已用”在一次 Journal 修订中提交。新原件预写后才登记，孤立未登记原件不能触发发送；恢复者从已绑定的历史替换检查点重建。[现有恢复校验](../../../src/personal_agent/capabilities/contracts/model.py) · [原件存储](../../../src/personal_agent/plugins/session/session_persistence_jsonl/infra/model_originals.py)

**并发与晚到结果。** 待重试以失败尝试引用为唯一前驱，宿主、恢复入口和重复唤醒通过原 Journal 的版本检查领取同一个后继。已登记但未获派发权的后继不计物理派发；一旦派发状态已提交而服务端结果未知，按保守口径扣减额度。某次超时响应在重发前到达时先对账，能完成本次解码则撤销待重试。多个尝试均有完整回包时，每份原件按 ID 计量；协议层只允许当前请求的一个有效决策进入工具准入，其余回包保留为尝试证据。历史依据见[已有调用原件和已知用量归集](../completed/model-retry-usage.md)。

## 5. 按切片替换与删除

| 切片 | 一次切换的生产者、消费者与删除项 |
| --- | --- |
| **A　正确结束额度失败** | 更换模型失败契约，同轮迁移 Provider 客户端、普通重试、调用结算、宿主和 Web。移除上游模型失败中独立可写的 `retryable`、`_is_retryable_model_error` 对异常类名／正文的关键词猜测，以及 Web 从“可重试 + 429”推导用户原因的分支。有穷失败原因由适配器拥有；普通重试策略按原因及额度作决定；宿主以调用已结算／仍有待恢复工作作决定。持久化到已有尝试记录，覆盖“错误已归档、宿主尚未完成收尾”的重启窗口。鉴权、内容拒绝、超时、未知传输结果和应用自身预算各有归属。 |
| **B　普通重试只由一个执行器驱动** | 将包裹整次 typed 操作的 `RetryingStructuredModelClient` 替换成第 2 节的派发执行器，迁移结构输出、原生工具和会话路由三个组装位置。移走 `_PreparedSessionCall.generate` 对剩余次数的第二套解释，删除不可中断的 `sleep`。保留每次派发授权、完整响应优先本地解码及已消耗次数恢复。会话宿主执行持久等待和停止，独立消费者用同一策略在其截止时间内执行。 |
| **C　窗口溢出后同一步重建** | 替换“一步只有一个调用身份”的主决策写入和读取假设。步骤查询按 Step 分组，原件读取按精确调用身份；关联迁移请求准备、恢复、工具来源、历史追溯、步骤计数、指标与前端诊断。模型输出修复和工具执行协议继续按原职责处理。只有该切片需要引入同一步的第二份冻结请求。[历史追溯读者](../../../src/personal_agent/application/conversation/observation/invocation_history.py) · [现行模型](../../../src/personal_agent/application/conversation/models.py) |

各切片直接发布新契约，相关生产者、REST／会话流、前端和评测采集器同版本切换。废弃字段、读取旧步骤形状的专属分支及相应旧入口在替代切片删除。新库和新原件目录启动，旧运行作为只读证据单独保存。回退使用原版本和独立数据目录。跨模块恢复和持久化决定在实施切片时记录 ADR，并同步 API、代码地图和模型调用组合的现行描述。

## 6. 验收与设计复审

| 用例与证据身份 | 判据 |
| --- | --- |
| **A1　真实额度拒绝。** t22 第 15 轮冻结用户输入、主请求和首次 MiniMax 拒绝，以隔离上游回放正式 Web 路径。 | 用户第一次就看到额度原因。物理请求 1 次、计划退避 0 次、工具新增派发 0 次。直接 REST 的失败详情、托管 Turn 的最终消息及刷新回看原因一致，刷新或宿主重启不会重发。迟到原件和未知用量各按实际计量。 |
| **A2　相邻限流。** 同一路由保留 HTTP 429 和 `rate_limit_error`，改成普通临时限流，随后返回合法响应；另一提供方使用相似数字。 | 临时限流在已有额度内可继续并向用户交付；只有符合 MiniMax 额度契约的样本提前结束。若误伤普通限流，收窄厂商分类。 |
| **B1　等待与恢复。** 在上述临时限流分支分别提供 5 秒等待、超出时限的等待和取消；在计划提交后、派发登记后、完整回包后各中断一次。 | 到期前零重发，取消先于派发时零重发，超长提示不提前发送。重启只消费剩余额度，已归档的完整响应零次新增付费调用，未知尝试和晚到回包可按 ID 对账。复用已有协议修复用量样本，核对修复请求也适用同一计数。 |
| **C1　远端窗口拒绝。** 沿用 [LongDS 第 11 轮的来源与最小验证](../../vsDSH/2026-11-21-context-overflow-recovery.md#差距与最小验证)，上游替身分别给出明确窗口溢出和普通 400。 | 仅在有安全旧区间且实发输入确已缩短时重建一次。同一 Step 出现两份各自可查的请求，原问题与工具结果配对可核对；先前工具执行次数不增加。无进展或再次溢出即结束。 |

**复审结论。** A 的直接收益是改正额度结论并减少两次无效请求。B 的用户可见结果是等待期间可停止，宿主重启可继续同一个 Turn。C 只在明确窗口拒绝且拟发输入可缩短的场景改变同一步的调用数量。历史第 11 轮的三次真实调用均为 HTTP 200，支持发送前压缩及其消费。远端拒绝通过隔离反事实验证，任务答案正确率需单独取得真实用户结果。

## 7. 实施约定

按 A1/A2、B1、C1 核对隔离上游的物理发送和真实 Journal 修订。基线为 `904f3644`。验证环境使用新数据目录，Web/API 验收走正式装配。

- Provider 先写入尝试的分类和时间。重试执行器从该时间计算最早派发时刻，故进程在失败登记和等待计划写入之间中断也可恢复。主会话 Web 交回等待计划，其他调用在各自边界内等待。普通重试计入指定 Step 的已派发记录。
- 等待计划归当前冻结调用。`POST /api/conversation/sessions/{session_id}/turns/{turn_id}/stop` 只停止仍待重试的轮次，重复停止返回同一结果。停止与派发使用同一 Journal 修订的写入裁决；派发已取得权利时返回冲突，保留实际结果。同步 REST 遇到持久等待返回 `202` 和续读标识，失败仍使用已提交的原因。本地网络断开只结束读取。
- 窗口溢出沿用 HistoryCompactor 的安全前缀和目标路由测算。旧冻结调用保持当前身份直至原件和缩短后的请求都准备好，注册新调用的同一提交消耗该步的重建额度。已提交的历史替换可在重启后复用，基准以旧请求记载的实发估算为准。恢复期间不接纳新的输入，不重新选择模型或工具，历史读取和费用按原件身份归集。

## 8. 实际验收

| 用例 | 正式装配的隔离回放结果 |
| --- | --- |
| A1 额度拒绝 | Web 基线使用归档用户输入、8 份同字节附件和首次 MiniMax 429 错误体，发出 3 次请求。改动后 1 次请求、零等待、零工具派发。托管状态、刷新和同步恢复均读取 `provider_quota_exhausted`。恢复 HTTP 503，独立上游状态 429。历史任务的前 14 轮保留在原归档，本轮隔离回放只验证错误链路。[基线](../../../.tmp/model-request-recovery-20261205/baseline-07/quota.json) · [候选](../../../.tmp/model-request-recovery-20261205/target-02/quota.json) |
| A2 普通限流 | MiniMax 普通 429 在 5.892 秒后用同一请求正文重试并交付。另一 Provider 返回同一 `(2056)` 文本仍按普通限流处理。`Retry-After` 为 86,400 秒时只派发一次。[普通限流](../../../.tmp/model-request-recovery-20261205/target-02/transient.json) · [其他 Provider](../../../.tmp/model-request-recovery-20261205/target-02/other-provider.json) · [过长等待](../../../.tmp/model-request-recovery-20261205/target-02/long-wait.json) |
| B1 等待、停止与重启 | Chromium 停止等待中重试，刷新保持 `turn_stopped`，到期后仍为一次派发。派发先获准时停止返回 409，真实结果结束原轮。冷重启覆盖等待计划、在途结果未知、响应原件已落盘、额度失败已登记四个切点。已归档完整响应、已登记额度失败均不重发。修复阶段的临时错误重试使用同一修复请求。管理员诊断返回与实际 HTTP 正文 JSON 值一致的规范化原件。[浏览器停止](../../../.tmp/model-request-recovery-20261205/browser-stop/2ddf03da/result.json) · [派发竞态与原件](../../../.tmp/model-request-recovery-20261205/browser-stop/dispatch-race.json) · [等待后重启](../../../.tmp/model-request-recovery-20261205/restart-03/planned.json) · [在途重启](../../../.tmp/model-request-recovery-20261205/restart-03/unknown.json) · [响应原件](../../../.tmp/model-request-recovery-20261205/restart-03/archive.json) · [已登记额度](../../../.tmp/model-request-recovery-20261205/restart-quota-01/quota-failure.json) · [协议修复](../../../.tmp/model-request-recovery-20261205/repair-03/result.json) |
| B1 迟到回包 | 完整响应先到时取消等待重试，1 次物理发送，交付原响应并计 1,211 tokens。第二次派发先发生时，原响应只归档计量，用户收到重试响应，两份原件共计 2,560 tokens，两个样本均无新增工具派发。[响应先到](../../../.tmp/model-request-recovery-20261205/late-final-01/late-before-retry.json) · [派发先到](../../../.tmp/model-request-recovery-20261205/late-final-01/late-after-retry.json) |
| C1 远端窗口拒绝 | 通过正式 Web 回放 LongDS 前 10 轮与第 11 轮原话。步骤 2 的原请求估算 21,006 tokens，明确窗口拒绝后提交摘要，替换请求降至 9,198 tokens。两个调用 ID 属于同一步，配对回执保持，`get_goal` 实际派发一次，替换请求完成原轮。普通 400 和没有安全历史前缀时均零压缩、零重建，连续窗口拒绝只重建一次。四组均满足预期。[隔离回放](../../../.tmp/model-recovery-c1-transport/report.json) |

在途切点复跑确认，原尝试的 `unknown_result` 已持久化，后继保留原 ID，实际已知用量为 1,349 tokens。原尝试缺失的用量仍为空。[在途结果未知](../../../.tmp/model-request-recovery-20261205/restart-unknown-final/unknown.json)

工程检查通过 `ruff check --select F401,F811,F821 src scripts evals/conversation_http.py`、`python -m compileall -q src scripts evals/conversation_http.py`、`python scripts/check_layers.py`、`python scripts/check_dev_spec.py`、前端 `npm run build` 和 `git diff --check`。隔离回放使用仓库内的正式装配与本地替身，运行入口随归档保存。[Web 回放入口](../../../.tmp/model-request-recovery-20261205/run.sh) · [冷重启回放](../../../.tmp/model-request-recovery-20261205/restart_cuts.py) · [LongDS 回放入口](../../../.tmp/model-recovery-c1-transport/run.sh)

本轮覆盖确定性恢复、可观察状态和配对原件。真实上游答题质量及公开数据集发布验证按独立流程验收。[正式发布验证](../../evals/04-running-and-release.md#正式发布验证)
