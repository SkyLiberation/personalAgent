# personalAgent 的会话事件与可恢复观测

**2026-12-03 已接入正式 Web，验收结果见本文末表。** 用户让 Agent 核对账单，途中补充“只看十一月”，又排入“单独核对十二月”。用户刷新页面时，需要知道补充进了哪一步、十二月是否仍在排队、眼下有没有审批待办。开发者点开这一步，则需要核对模型提议、工具实际尝试和下一份请求。前者需要会话范围内连续、可续读的进度，后者已有按步骤关联的事实。首期改造 Web 的会话观察入口，保留各业务模块的写入和恢复职责。

## 1. 采用依据与范围

上游依据为仓库内 DeepSeek Harness `841f76d3c51966375ebed9b25512ebce4ac02079`。本地依据为 personalAgent `6e8569a` 加当前工作树，包含已接入的后台结果、会话输入收件箱和被动插件上下文。以下结论按实际调用方划分。[上游观测场景](../../business/observation.md) · [本地架构](../../architecture/README.md) · [现行可观测与治理边界](../../topics/observability-governance.md)

| 对应上游场景 | 上游怎么做 | personalAgent 的现状与采用决定 |
| --- | --- | --- |
| §1、§5 看进度、断线续读 | Session 将事件按会话顺序提交，再发布通知。Web 的 `follow` 先注册监听，再读带游标的快照并过滤重叠增量。持久化另有刷新边界。 | 本地已有持久 Turn 修订、输入回执和 Goal 变更。Web 当前每 1.5 秒并行读取收件箱、轮次历史和 Goal，三份结果没有共同水位。新增一个从同一已提交位置出发的读取契约。 |
| §1、§2 看到半截回答或工具参数 | 助手一次尝试的实时帧有独立标识和帧序；提交后的终止帧关联会话事件。模型重试也有尝试身份。 | 本地 Turn SSE 在视图未就绪时每 0.5 秒重读，得到可交付视图后才调用 `chunk_answer`。首期直接发送已提交的进度和答复。今后如接提供方分片，另用尝试 ID 和帧序，明确中断、替换及最终提交归属；这些分片不能充当工具调用或首 token 时延的证据。 |
| §2、§3 模型实际看到什么，写文件是否执行 | 请求声明、模型提议、工具开始、结果及其来源各有身份；执行前控制和执行后通知各自在自己的阶段生效。 | 复用模型调用原件、Gateway 审计和 ADR 0063 的步骤投影。按 `turn_id + invocation_id + 原调用 ID` 关联实际尝试和回执。控制工具继续读 Journal。缺少外部写入证据时显示结果未知，观察或重连没有重做命令的权限。PTC 内层轨迹只有在执行器提供真实父子调用引用后才可展开。 |
| §4、§7 为什么慢、哪次压缩后丢了编号 | 统计由事件投影，区分已结束步骤、并发工具时间、累计消费及当前上下文；通过原始历史与替换范围定位压缩影响。 | 沿用 `runtime_metrics`、请求与响应原件、压缩检查点。用封存请求回答“该步可见什么”，用有使用记录的物理尝试核算消费。缺项保留未知。会话通知次数、SSE 到达时间均不能代替这些数据。 |
| §5、§6 历史导出和外部监控 | 支持人员按来源查询历史；会话遥测复制事件并按部署规则处理，交给后端和远端收到有独立的证据。 | 保留本地授权查询和可选 LangSmith。未来若要导出会话，在独立消费者上配置开关、字段白名单、限量和脱敏，脱敏失败丢弃该外发项。挂载聊天观察入口不会新增外发目的地。全文搜索、子会话打包及反馈触发上传按各自的产品需求立项。 |

源码入口为[上游 Session 提交](../../../evals/agents/deepseek-harness/packages/core/session/src/index.ts)、[带游标跟随](../../../evals/agents/deepseek-harness/packages/api/session-controller/src/web/controller.ts)、[助手实时帧](../../../evals/agents/deepseek-harness/packages/core/agent-loop/src/assistant-stream.ts)、[投影水位](../../../evals/agents/deepseek-harness/packages/session/session-projection/src/index.ts)、[遥测交接](../../../evals/agents/deepseek-harness/packages/session/session-telemetry/src/coordinator.ts)、[本地 Web 路由](../../../src/personal_agent/adapters/web/routes/conversation.py)、[聊天页](../../../frontend/src/App.tsx)、[步骤工具投影](../../../src/personal_agent/application/conversation/observation/step_tool_view.py)和[运行指标](../../../src/personal_agent/application/conversation/observation/runtime_metrics.py)。

## 2. 谁写事实，谁观察

把“十一月 240 元”的交付拆开。工具返回账单，Gateway 拥有执行尝试。Conversation 把工具回执和模型最终回答写入轮 A。写入事务同时留下“A 的某一修订可读”的位置。网页收到提示后，从已授权的视图读出 240。即使网页关闭，A 的回答、作业状态以及后续 B 的执行仍由各自模块决定。

```mermaid
flowchart TD
    Owners["Turn、Inbox、Goal 的合法写入口"] --> Commit["SQLite 同事务提交事实和会话变更引用"]
    Commit --> Read["会话观察用例按游标读取"]
    Hint["提交后的更新提示"] -. 提醒补读 .-> Read
    Read --> Web["Web 和评测客户端"]
    Journal["Turn 修订与模型原件"] --> Detail["步骤诊断与指标投影"]
    Gateway["Gateway 执行审计"] --> Detail
    Web -->|用户展开一步时查询| Detail
```

| 层与落点 | 拥有的决定及直接协作者 |
| --- | --- |
| Application 的 Conversation、SessionInbox、Goal | 分别决定轮次提交、用户输入状态和目标状态，给出对本会话可见的变更及来源引用。插件注入、作业等待、审批投票仍走各自的受理和授权入口。后台程序退出由作业源确认，只有结果被会话接收、被步骤领取或结果轮开立，才产生相应的会话观察记录。 |
| Application 的会话观察用例（`application/conversation/observation/session_observation.py`） | 定义有类型的变更引用、快照、增量和窄读端口；校验读取范围，按有效水位组织输出。应用层只依赖读取契约。现有 `step_tool_view.py` 和 `runtime_metrics.py` 继续各自组装详情。 |
| Infra 的 SQLite 适配器 | 在现有 Conversation 数据库里实现会话索引和一致读取。Turn、Inbox、Goal 共用事务助手，写入者仍各自提交事实。这里可以复用同一个数据库连接；把多个独立提交包在进程内回调里无法得到同等保证。 |
| Orchestration 与 Web | 在 `AgentRuntime` 按实例装配读取端口和可选的本地更新通知。Web 适配器掌握 HTTP、SSE 和连接生命周期；前端只归并有权看见的会话更新。打开观察页不会调用 `SessionDrive.advance`、`resume`、`inject` 或任何工具。 |

原有 `ConversationService` 同步分发 `turn/start`、`user/message` 和 `step/end`。现在纯采集者从会话变更和固定修订重建这些记录。需要先于下一次决策完成的核验走显式的决策前扩展，用 `loop_feedback` 提交意见。扩展先处理上一步的已提交事实，循环再领取等待中的用户补充。[决策前扩展](../../../src/personal_agent/application/conversation/service.py) · [评测装配](../../../evals/conversation_http.py) · [数据分析核验](../../../evals/data_analysis_loop_hook.py)

## 3. 写入、读取和断线契约

**R1　同一会话有可续读的提交位置。** 在现有 SQLite 库增加一个窄索引 `session_change`。作用域是认证的租户、用户、会话。每个有前台可见变化的事务分配一个单调的 `seq`，同一次提交中有序保存一组类型化引用。例如，同轮补充接入时，记录指向该输入的 `bound` 转换与目标 Turn 修订、步骤；作业结果轮开立时，指向结果轮、发起轮和已绑定的交付引用。一个提交整体曝光。事务回滚则事实和位置同时撤销；同一业务提交重试命中原身份时不增加位置。数据库索引失败属于这次写事务失败；提交后通知丢失只增加观察延迟。Turn 修订号、收件箱顺序号与 Goal 序号仍各有用途，不能互相比较。

索引只保存变化种类、合法来源键、转移类型及可定位的版本。输入状态目前在原表更新，须在原事务记下“已排队、已接入、已撤回”等当次转换，随后查到的最新状态不能冒充早先状态。答复、用户正文、工具参数与输出、模型原件继续由原记录拥有。尚未发生的步骤和不可见的插件正文不进入用户流。网关的 PostgreSQL 审计、Bash 源账本或文件原件不参与会话水位；详情按各来源独立返回缺失、不可用或当前权限可见的证据。[Turn 修订写入](../../../src/personal_agent/infra/storage/sqlite_conversation_journal.py) · [输入状态](../../../src/personal_agent/infra/storage/sqlite_session_inbox.py) · [Goal 存储](../../../src/personal_agent/infra/storage/sqlite_session_goal.py) · [模型原件](../../../src/personal_agent/application/conversation/model_invocations.py)

**R2　快照与后续变化连得上。** 只读入口为 `GET /api/conversation/sessions/{session_id}/observe`。首次打开先订阅本地更新提示，再用一个短读事务取会话水位和同版本下的轮次摘要、进展、用户回执、待审项、Goal；返回 `snapshot(as_of_seq)`，随后只读更高序号。增量用 `changes(after_seq, through_seq, items)` 表示连续覆盖的区间，消费成功后才推进客户端游标。当前态字段可按区间末端合并，一次性转换按记录保留。游标绑定主体、会话和读视图；重复批次忽略，覆盖断裂或历史已清理时显式重取快照。授权过滤后的空区间也能推进水位，不暴露隐藏对象的标识或内容；仅内部可见的变化不分配用户流位置。

连接仍持有已应用的页面状态时，用 SSE 的 `Last-Event-ID` 或显式 `after` 游标续读，两者同时提供且不一致则拒绝。新页面只有旧游标、没有对应状态时重新取快照。活跃连接只缓冲“有新提交”的信号，载荷从持久索引分页读取。通知合并、进程重启、跨进程未收到提示或慢客户端追不上时，用游标补读；空闲时定期轻量检查最高位置。单个读事务结束后才等待或发网络数据，慢连接没有持有业务写锁的机会。连接断开释放订阅，重新连接按当前身份授权。权限在跟随期间撤销，下一批输出前终止；其他主体的游标和原件引用不能用来读取该会话。

**R3　页面只呈现有依据的进度。** 首期覆盖输入排队／接入／撤回、轮次开始、模型步骤已关闭、已提交的进展、待审批／等结果以及最终回答／结果轮来源。请求已冻结或已登记，不能证明提供方已接收；工具已提议，不能证明已改文件。用户点开某一步时，在已授权范围内按显示的固定修订查询详情。普通用户不读管理审计，管理员只在获准的 Turn 范围内读取必要摘要。跨库审计稍晚出现时可独立刷新详情，并标出读取范围。会话的 `as_of_seq` 只保证本地会话投影一致。[步骤查询与权限决定](../../adr/0063-conversation-step-tool-observability.md) · [压缩来源绑定](../../../src/personal_agent/application/conversation/history_compaction_source.py)

当前工具详情已在 `GET /api/conversation/turns/{turn_id}/metrics?step=N` 的 `snapshot.tool_steps` 中。首期为该读入口增加可选的 `revision` 参数，由服务端在授权 Turn 内加载指定修订。页面把事件给出的修订与步骤一起传入；找不到指定版本时返回明确的不可用结果。已有按尝试核算时长和用量的规则继续由同一投影计算。[运行指标协议](../../adr/0065-conversation-runtime-metrics.md)

**R4　观察对执行无副作用。** 同一个只读订阅可以随时重连或建立两份。观察者的数量与延迟不能增加模型调用、授权、工具派发、结果轮或 Goal 轮。后台回报仍由作业策略和会话驱动决定；`quiet` 和被动汇率注入即使正有人观看也遵守原语义。可选外发若以后接入，只能拿到授权投影的副本，消费者分别记录读取到、交给后端和远端已确认的位置。[后台驱动](../../../src/personal_agent/orchestration/session_drive.py) · [收件箱现行决定](../../adr/0067-web-session-input-inbox.md) · [现有 LangSmith 适配](../../../src/personal_agent/kernel/langsmith_tracing.py)

## 4. 实施顺序与验收

每个作用域独立编号，游标签名包含主体、会话、读视图和新库身份。一个提交可包含多类引用，增量有界分页。回放历史状态时保留当次输入转换；排队原文已转交或已撤回时，早期事件只保留身份与转换。轮次投影从引用指向的修订重建，当前等待状态取同一引用记录的合法变更。SQLite 提交后以进程内通知缩短等待，未收到提示时只复查会话水位。

步骤详情按选中的 Turn 修订查询；已提交回复通过 `snapshot` 或 `changes` 整块发送。评测用自己的适配器等待收到目标轮的交付或待决定视图。核验意见在准备新模型决策之前由显式扩展按已提交事实计算，采集者从持久变化读取。

| 顺序、需求 | 实施与删除 | 验收用例及通过条件 |
| --- | --- | --- |
| 1．R1、R3，提交引用 | 先在 Turn、Inbox、Goal 的事务边界写入相同格式的会话索引，接入原轮恢复、结果轮和审批路径。按用户可见变化建索引，避免每次内部修订都唤醒客户端。 | 用归档两轮账单的真实输入和修订回放。用户补充接入 A 第 2 步，B 独立、C 已撤回。回滚、重复受理、重复完成通知均无多余位置；跨主体无可见行。逐项对照原事实。 |
| 2．R2、R3，正式跟随 | 替换聊天页 1.5 秒的三路轮询、按 Turn 轮询的 SSE 与成文切片。前端按会话及游标归并；评测按请求回执定位目标 Turn，只在该轮交付或进入待决定状态时返回，保留原超时和错误语义。其他会话列表、非会话页面的刷新各按自身需求保留。 | 在“订阅至首次快照”“已提交但未通知”“批次已送出但客户端未确认”三个窗口断开或重启。A 报告十一月 240，B 报告十二月 360，两个标签页最终呈现相同会话，无重复答复。计划样本中审批项仅出现一次，观察期间不能自行批准。记录首次快照大小、提交到可见时延、空闲读取和积压峰值，与同场景现行入口比较。 |
| 3．R3、R4，迁移监听者 | 将纯观察回调迁到读侧，显式反馈保留在决策路径，全部调用方切换后删除被取代的服务内监听分发。固定修订的步骤详情和指标作为下钻入口。 | 回放同一邮件步骤的三个调用及重试，按原 ID 对上原件、回执和审计；普通 owner 的审计调用数为零。缺审计仍显示会话证据，不把未知用量填零。核验扩展启用时核对下一份实发请求中的意见及步骤；禁用时有无慢订阅的请求内容、工具派发与结果均一致。 |
| 4．R2、R4，切换与故障核对 | 新库与同版前端、后端、评测一起切换。旧协议、旧 SSE 解析和聊天页轮询退役，无双写兼容期、无旧库回填。 | 显式后台样本只执行一次、只交付一个结果轮；`quiet` 样本和空闲插件注入均不开新轮。复制、丢失通知、订阅端抛错、撤权、打开已结束会话各自检查。业务结果、权限或反馈接入时序有差异时暂停切换，保留基线及原数据目录。 |

变更索引随会话生命周期保留。将来缩短保留期时，客户端按 R2 的重置快照处理截断窗口。[旧入口账单基线](../../../.tmp/session-input-20261203/v1-final-ui/checks.json) · [步骤诊断基线](../completed/conversation-step-tool-observability.md)

## 5. 落地验证

| 范围 | 结果 |
| --- | --- |
| R1、R2 事务与补读 | 用本轮真实账单和后台交付记录离线回放。索引写失败时已受理输入仍排队，Turn 和新位置一同回滚。重复受理及重复后台回执不产生新位置。通知未到时读者从新连接追加的提交补读。130 条积压按 64、64、2 分页，出现缺口返回重置快照，重启后保留游标签名，跨主体读不到来源。[索引回放](../../../.tmp/session-observation-20261203/offline-index.json) |
| R2、R3 账单与审批 | MiniMax 真实浏览器实跑两个账单轮次，结果分别为十一月 240、十二月 360。补充和被动事实均进入第 2 步，已撤回输入未开轮，关页重开可见两轮。两种续读方式返回同一批次，游标冲突返回 400。运行指标固定到选定修订，普通 owner 无审计权限，旧 SSE 路由返回 404。计划样本在同一快照只出现一个审批项，显式批准后按顺序完成三轮。[账单](../../../.tmp/session-observation-20261203/browser-final-ui/checks.json) · [计划](../../../.tmp/session-observation-20261203/observed-plan/checks.json) |
| R2 两个独立浏览器会话 | 同一账单样本复跑。持续跟随的页面和关闭后重开的页面各显示两个答复，每轮只出现一次。提交页面收到补充受理响应后，在 7 毫秒内确认另一页面已显示该补充。[双页面实跑](../../../.tmp/session-observation-20261203/two-view-main-ui/two-view.json) |
| R3、R4 评测反馈和观察者隔离 | 从一轮实发模型请求复查六组核验意见，每条意见在对应下一次请求出现一次。另用真实 Bash 样本交付净额及比例，纯采集者阻塞时原轮完成，抛错后独立消费者仍读取三个已关闭步骤。撤销浏览器会话使正在跟随的连接退出，重连返回 401，读取期间轮次修订未变化。[核验意见实发回查](../../../.tmp/session-observation-20261203/feedback-live-feedback-readback.json) · [采集隔离与撤权](../../../.tmp/session-observation-20261203/feedback-bash-authorized/checks.json) |
| R3 固定修订下钻 | 用历史邮件的三个原工具调用和回包在当前 Web 与 PostgreSQL 回放。三个 ID 都能定位原回执、对应网关尝试和下一次请求。普通 owner 发起零次审计查询，管理员一次批读，审计不可用时三个会话回执仍可读取且尝试数保持未知。[固定修订回放](../../../.tmp/session-observation-20261203/offline-current-mail.json) · [网关重试历史样本](../../../.tmp/obs-20261201/retry.json) |
| R2、R4 重启和后台 | 启动前已受理输入在重启后由同一 Turn 交付，已失效附件未开轮。显式后台回报样本只运行一次，关页后的结果由一个来源可追溯的新轮交付。quiet 样本只保留原轮。附加的同轮等待样本成功等待并报告净额、来源，但模型在等待期间没有交付所要求的字段说明，整题未通过。[启动恢复](../../../.tmp/session-observation-20261203/restart/checks.json) · [后台回报](../../../.tmp/bg_evidence/observation-v7/v2-explicit/grade.json) · [quiet](../../../.tmp/bg_evidence/observation-v7/v3-quiet/grade.json) · [等待](../../../.tmp/bg_evidence/observation-v7/v1-wait/grade.json) |

账单首次快照的归档 JSON 为 2,367 字节，恢复批次为 3,369 字节。聊天页原有三路轮询已删除，空闲连接每 3 秒检查一次会话水位。提交到页面可见的端到端延迟尚无同场景对照数据。

从原请求统一查看交付、作业回报和产物，或从指定调用核对历史替换，见[任务交付视图与模型历史追溯](task-outcome-evidence.md)。

步骤尚未关闭时的模型派发、并行工具进度和刷新语义，见[运行中的会话活动](../completed/session-activity.md)。它在此处已经验证的会话游标上扩展可见边界。

会话批次写入和提交后通知由[会话事件追加事务](../completed/session-append.md)统一管理。
