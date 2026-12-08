# Context 工程

本文拥有当前模型上下文收集、过滤和物化规则。Context 是一次模型调用的受控输入。会话记录和 Artifact 分别由各自的业务入口维护。

## Visibility 的定义与分层

Application 在检索前根据 `AuthenticatedPrincipal`、资源归属和当前执行授权计算可见集合。Conversation、Execution、Project 和 Task 用于关联上下文或执行，资源跨主体访问仍受原归属和权限约束。

资源侧只有四类边界；每类只控制自己的事实，不能向下游转让决策权：

| 层 | 控制什么 | 不控制什么 | 当前实现状态 |
| --- | --- | --- | --- |
| Tenant | 顶层组织隔离、租户级身份与策略边界 | 资源归属由具体主体和业务契约持有 | `AuthenticatedPrincipal.tenant_id` 是 typed 边界；Application 校验 tenant 一致性 |
| Principal / User | 操作者身份以及 Artifact 的资源归属 | 不拥有另一 principal 的资源，也不等于一次 Conversation | API key 解析为 `AuthenticatedPrincipal(tenant_id,user_id)`；资源 owner 使用同一 typed principal |
| Thread / Conversation | 本次会话的 committed messages、Observation 和会话内引用 | 资源归属和授权保持在各自业务边界 | Interaction Journal 按主体与会话恢复 |
| Execution / Project / Task | 当前运行可使用的资源、Tool、预算和父级关联 | 不成为资源 owner，也不能扩大 principal 原有权限 | `ExecutionScope` 绑定 principal、execution 与可选 project/thread/task；授权只能保持或缩小 |

存储中的内部 owner key 由认证 principal 确定性派生。HTTP 请求中的 `owner_id` 或其他分区 ID 不能改写资源归属。

能力侧是另一条正交链，禁止和资源归属混为一个 `visibility` 字段：

| 阶段 | 回答的问题 | Owner |
| --- | --- | --- |
| Definition / Availability | 能力是否注册、远端是否 discovery、Provider 当前是否可用 | Application capability owner / Runtime observation |
| Exposure | 这种 Agent 是否应该看到 schema，例如 `public_agent`、`scoped_agent`、`workflow_activity` | Tool/Application definition |
| Authorization | 当前 Principal 在当前 scope 是否允许调用 | Policy / Admission / Gateway |
| Requirement Retrieval | 已授权能力中哪些与当前目标相关 | Application retrieval；只能缩小集合 |
| Budget Materialization | 哪些摘要、schema 和事实真正进入本轮 LLM Context | Context builder |

`exposure=public_agent` 不等于所有用户获权，Provider available 不等于获权，retrieval 排名也不等于
获权。原文“visibility 必须先于 retrieval”具体指：**先由前三类权威事实产生 authorized set，再在
集合内按需求检索；不能先全局召回后过滤。**

工具注册表按认证主体、来源平台和 Policy 筛选可见工具。Conversation 再按部署、任务、目标和执行控制生成本步声明。Admission 和 Gateway 在实际调用时继续检查工具绑定与适用授权。[工具投影与策略筛选](../../src/personal_agent/governance/registry.py)

## 四阶段协议

```text
1. Visibility
2. Requirement Retrieval
3. Semantic Selection
4. Budget Materialization
```

### Visibility

入口先解析 authenticated principal；Application 再从 canonical ownership 和 policy 得到可见资源集合，并用
`ExecutionScope` 表达本次运行的关联与缩权。Repository、Tool、Artifact 和 Retrieval Adapter 必须先在
这个授权集合内过滤；禁止相信请求体中的裸 owner key，也禁止先取回全部内容再让 Prompt 隐藏不可见数据。

### Requirement Retrieval

Application 根据当前用户目标调用明确能力：

- Conversation 历史：读取 committed message/observation；
- 会话附件及工具原件可按现有资源引用读取。
- Web/Tool：只经过 Policy/Gateway 获取当前执行结果；

该阶段只产生候选和执行事实，不生成业务答案。

### Semantic Selection

开放世界的相关性、冲突表达和回答重点由模型或领域语义组件判断。确定性 Admission 只检查候选是否
来自本次可见集合、ref 是否存在、scope 是否一致和预算是否满足，不补造 evidence 或改写用户目标。

### Budget Materialization

候选统一为 typed context item，经去重、排序、压缩和字符/token 预算形成 ContextPack。大对象以
ArtifactRef 或 source span 读取必要片段，不复制进 runtime state。最终 Prompt 只包含本次模型调用
真正可见的内容。

这是预算物化的通用职责，不代表所有 Conversation 路径已经接入统一 token 装箱器。当前的单条限制、请求级投影与整体窗口缺口分别见下文，不能用 ContextPack 类型存在证明整条调用链已受容量保护。

## Conversation 上下文

主模型读取本轮输入、同一认证会话冻结前驱及原生工具回执。自动轮带服务器登记的目标身份和系统续跑指令。[上下文](../context/agent-loop.md)


Conversation 的短期事实由 Interaction journal 持有：

```text
committed user/assistant messages
+ applicable working interpretations (no extracted criteria in standalone direct analysis)
+ accepted ActionObservation / DecisionFeedback
+ current usage and action order
-> 经单条限制及请求级投影的 model context
```

历史 assistant reply 只用于指代和会话连续性，不能作为事实证据。Tool/Agent observation 必须保留
typed status、artifact/receipt ref 和错误分类；不能只压成一段无法区分来源的自然语言。

2026-10-30 当前独立 Python 的 direct 分析合并理解与作答，不调用前置 Intent，也不向主循环传入上轮 criteria 或辅助条件区。完整原问答、执行事实、实际模型／工具交换与适用摘要继续滚动累积，由 Journal 与 Artifact 恢复，主模型在正常决策中解释当前目标。跨轮工具观察按同一分析授权、实际接纳请求及原生 call ID 归属恢复，包括读取和失败状态，不再只继承成功 Python／写入；旧观察不产生再次执行权限。已有提取消费者继续使用当前／历史 user 的 Markdown 标识及上轮真实条件匹配；助手解释与旧条件均不升级为用户要求。两种实际入口的范围及新六轮由 [SEM §7.5](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/longtask-semantic-consistency.md#L274)拥有，旧六轮原件保持。

用户输入与自动轮使用不同消息来源。历史和压缩保留已执行的工具与配对结果。[会话 Goal](../adr/0066-session-goal.md)

原生工具历史由 [model_history.py](../../src/personal_agent/application/conversation/model_history.py)从 Journal 决策及已物化、可见的事实派生。完整 assistant／思考字段和 ID 配对的结果共同进入同一 Model Port，工具产物路径随原回执提供。后续轮次匹配同一任务的原用户前缀和实际终答，将历史交换插入对应最终答复之前。当前轮继续在末尾续接。布局只由请求中的 `before_message_index` 表达，Adapter 校验范围、顺序及 host／model。工具引用按 `evidence_id|原文` 单份展示，完整 typed 记录和引用绑定保持，文件 owner 由 Runtime 恢复。控制接纳有独立 canonical 事实，反馈按决策轮归属，后轮复用 ID 不改写旧成功。压缩可见集控制结果重放，原件由 Journal／Artifact 保存。契约见 [ADR 0042](../adr/0042-native-model-tool-continuation.md)，当前布局见[主循环上下文](../context/agent-loop.md#33-移除主请求的前置执行输入)。

早期曾从冻结 `ReviewCriteria.criteria` 派生“用户要求的辅助理解”，相关证据见 [SEM 首批记录](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/longtask-semantic-consistency.md#L378)。现行主循环从用户原话和当前有效目标恢复任务要求。[主循环输入责任](../context/agent-loop.md#1-目标与输入责任)

### 整体窗口与历史增长的当前边界


`LoopBudgetPolicy.max_total_tokens` 约束已提交的累计用量。[Provider 末端检查](../../src/personal_agent/infra/model_capacity.py)则按显式 host／model 配置估算本轮完整文本请求，加上输出和协议预留后接受或拒绝。两者分别控制总消费与单次容量；单条字符数、主循环原消息长度或输出 `max_tokens` 不能替代完整请求检查。

主请求达到[压缩压力阈值](../context/context-management.md#1-历史压缩)时，先尝试裁剪可重读的旧回执并重测。仍达压时，[HistoryCompactor](../../src/personal_agent/application/conversation/history_compaction.py)对按 run 绑定的完整旧交互前缀生成摘要，保留用户原话、当前目标、未决反馈及近期配对尾部。Python 执行层已外置全文、限制预览；旧预览随已覆盖完整交互退出请求，原 stdout/stderr 引用仍可读取；已覆盖的模型交换和旧答复正文不再被历史重建恢复。纯请求构造同时服务候选和正式调用，经模型 Port 测量完整 wire 输入，严格缩小才激活。主决策最多尝试两次摘要，末端仍按输出和协议预留执行硬容量检查。原件快照及 lineage 只用于工作恢复，不取得业务证据资格。摘要沿用部署参数，当前实施和验收状态见[目标维护 Spec §9.20](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/analysis-goal-maintenance.md#L1354)，参数归属见[环境说明](../env.md#provider-选择与参数绑定)。

LongDS 的 direct／none 流程已实际触发本地估算容量拒绝，完成摘要激活、后继消费和多次续跑；完整交付与答案正确性分别计分。本地估算压力不代表 Provider 实际 token 达到窗口极限，也不证明全文语义保真或净成本收益。较早的进程恢复不能证明压缩后检查点的跨进程复用。实际身份、分数及未覆盖项由 [Loop Schema §16](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/conversation-loop-schema.md#L494)和[当前评测盘点](../evals/02-current-case-inventory.md)维护。

Intent 与主循环均在实际发送前使用同一容量门禁；因上下文容量拒绝时复用已有压缩器，重新物化适用摘要后继续。提取前先提交实际恢复输入，压缩仍绑定原 Journal 与 Artifact。原用户要求、当前条件和必要引用不由摘要改写；是否在某次运行触发压缩按实际记录报告，不以配置存在替代验证。

### 单次 Observation 的体积边界

单次工具回执的容量检查与外置契约统一见[工具输出超限的处理](../context/tool.md#1-触发条件)。

### 网页来源正文保留与重读

**已取得的提取文本先保留，再由 Observation 边界限制模型输入；搜索摘要不能冒充网页正文。** `CaptureService.capture_url()` 返回 typed `UrlCaptureResult(url, text, provider)`，抓取 Provider 不再把返回文本静默截成 12,000 字符。完整仅指保留 Provider 实际交付的提取文本，不保证动态网页、图片或 Provider 未返回内容也已取得。

内置 HTML 提取的唯一 owner 是 `application/capture/utils.py`：页面有唯一外层 `main` 或 `role="main"` 时选择该区域，并移除其中明确的 `nav`／`role="navigation"`；位于 `script/style/noscript` 祖先中的区域不参与选择。无主区域或多个外层主区域时保留原全文范围，不按题目关键词、长度或站点规则猜测正文。正文内的 `header`、`footer` 不额外过滤。

选定范围后，原解析器按原文顺序连接内联文本，以块、表格单元格和定义项为边界输出，普通段落只折叠 HTML 空白，`pre` 保留换行和缩进；不全局去重文本节点、词语或段落。`script/style/noscript` 仍排除。该实现不运行 JavaScript、不计算 CSS 可见性，不承担来源权威判断或事实校验。新正文使用自身 Artifact 身份和行坐标，不重写历史版本。确定性反事实、最终代码的正式 Capture 消费与精确读取检查点已成立；完整研究仍有修订、预算和成文解析阻塞，不能将局部验收写成 Product E2E 通过。验证与保留边界见[正文提取第 110 节](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/source-extraction.md#L87)。

`web_search(query, limit)` 的 `results/evidence` 只保存发现摘要，`WebSearchOutput` 同时保存执行使用的 `query/limit`，不再接受 `scrape` 或隐式抓取前两个结果。`web_read(url)` 由模型直接选择来源，经同一 `CaptureService` 返回 `WebReadOutput(source_url, provider, source_text)`；失败由 `ToolArtifact` 表达，不返回伪成功正文。

成功正文由 `application/capture/web_source.py` 原样保存在 `source_text`，URL 与服务方由外层 `WebReadOutput` 拥有；不把 JSON 元数据混入正文搜索。网页格式为 `web-source-text-v2`。网络响应上限仍为 4 MiB，提取正文上限为 16 MiB；超限显式失败，不宣称全局容量。

目标代码的搜索与读取共同使用正文行号，分别返回命中位置和连续窗口。只搜索到局部不能视为全文已读；超长行按 `next_read.start_column` 续读，代码累计实际范围，覆盖一整行才计入完整行。正文及参数共同受 20,000 字符 Observation 上限约束。Artifact 的 UTF-8 字节读写保持换行，不让宿主操作系统转换原文。旧读取实现保留但不投影且准入拒绝，无回退；试接入范围、证据与风险见 [ADR 0024](../adr/0024-plain-source-tools-and-inline-citations.md)。

正文保留与重读的历史缺陷证据，以及搜索/读取分离候选的当前结果，分别由[当前评测用例盘点](../evals/02-current-case-inventory.md)维护。既有保真修复闭环不能替代新候选准入，也不证明通用事实合成正确率、网络稳定性或成本下降。

### Artifact-backed Observation 的请求级物化

超限回执的模型输入、原件续读和验证记录统一见[工具输出超限的处理](../context/tool.md#2-外置原件并返回限长回执)。

### 拒稿后的完整基稿交接

最新完整提交以 `SubmittedFinal` 保存在原交互日志中，后继请求展示其完整 `segments` 和带作用域的版本引用；旧提交保留供审计，不重复进入模型上下文。该提交是待核验数据，不是来源支持事实；完整稿及局部修订的消费边界见 [ADR 0031](../adr/0031-complete-final-revisions.md)。交接检查点及证据范围见[固化记录](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/completed/complete-rejected-draft-handoff.md)，不据此声称模型修订稳定。

### 可见证据的随文引用编号

Conversation 的普通 Markdown 答复可链接工具实际取得的 URL。读搜工具继续返回授权范围内的原文、文件位置和续读参数，主模型从成功回执和工作区执行事实获得证据。答复契约由 [ADR 0055](../adr/0055-unified-conversation-answer.md)维护，旧行坐标机制见 [ADR 0030](../adr/0030-document-line-citation-identity.md)。

### 查询执行事实与来源证据

当前接入代码由原搜索执行函数提供实际查询参数：网页为 `query/limit`，本地为 `keyword/regex/result_offset/resource_id`。文件选择只提交现有 ID，Runtime 从当前获准集合绑定完整 ResourceRef，见 [工具契约](tools.md#搜索读取与内部核验)。零命中保留这些条件，不按相同结果、URL 或 Plan 自述合并查询。`ProjectedInteractionInput.executed_query` 是请求内的执行说明，原回执保持查询与命中的对应关系。网页搜索卸载时，完整发现结果保存为可读 JSON，查询留在有界元数据，重读不会把查询词变成来源证据。

查询说明由 `project_interaction_inputs` 提取，随原生工具回执交给主模型。局部交接成果见[完成文档](../optimization/completed/query-execution-handoff.md)，历史取舍及限制见 [ADR 0026](../adr/0026-separate-query-facts-from-cited-evidence.md)。

### 上下文构成度量

`TurnContextComposition` 逐轮记录**四个互不重叠且加总等于该轮实际发出输入**的字符分段——
capability 投影、system prompt 其余部分、committed messages、typed inputs——以及独立的原生 action definitions 分段，外加 Provider
报告的 `input_tokens` 与 `turn_index`，随 `InteractionTrace` 生命周期存在。

该记录在 `generate` 调用后生成，可从已提交输入重算。字符直接来自发出的字符串，不另用 tokenizer 估算；它不参与 Context 选择、预算、Admission 或终止判断，也不改变 `context_projection_ref`。

Conversation 从原 Interaction Journal 恢复消息、工作清单和已提交执行资料。[持久执行契约](runtime.md#durable-execution)

## 有证据的对话上下文

附件、网页和获准的 MCP 工具结果通过各自的读取边界进入 Context。模型使用当前可见的正文和来源引用提交答复。[检索与证据推理](retrieval-reasoning.md)

## 上下文腐化防护

- assistant 历史、provider answer、trace text 和 model self-report 不成为 evidence；
- visibility 在 retrieval 前执行；
- ContextPack 的 item 必须能回指 canonical source 或 execution fact；
- verifier 只能引用本次 admitted evidence；
- repair 使用原 Goal、当前候选和 typed verification feedback，不修改权限或 Command；
- summary 只能是非权威的上下文压缩视图，原消息及工具回执仍由 Journal 持有；
- Prompt 不承担授权、唯一性、幂等和状态迁移。

## 持久化规则

只在恢复、审计、重放、授权边界或长生命周期一致性要求下持久化上下文来源。可从 canonical facts
确定性重建的 ContextPack、排序分数和压缩文本默认不持久化为第二事实源。

| 数据 | 是否持久化 | 原因 |
| --- | --- | --- |
| Interaction committed input | 是 | Conversation 恢复与审计 |
| 被卸载的 Observation 正文 | 是，作为 Artifact | 本次交互内需可重读；`producer_key` 幂等，身份是 `ResourceRef` |
| Artifact-backed Observation 的紧凑模型投影 | 否 | 可从 committed Observation 确定性重建；只用于本次调用 |
| `TurnContextComposition` | 是，随 `InteractionTrace` | 与 committed inputs 同生命周期，可由其重算 |
| Retrieval candidate pool | 默认否 | 可重建的单次运行视图 |
| LLM Context/Prompt | 默认否 | 临时物化；必要时只保存 digest/ref |

最终答复的验收条件见 [Verification 与 Completion](verification-and-completion.md)。
