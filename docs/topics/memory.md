# Memory 与知识事实边界

本文是当前 Memory 事实、生命周期和读写边界的 canonical 文档。Conversation、个人知识、周期研究、Artifact 和检索投影按各自事实责任主体保存数据，在 Application 用例中通过 typed ref 协作。

## 事实分类

| 事实 | Canonical owner | 生命周期 | 是否可作为回答证据 |
| --- | --- | --- | --- |
| Conversation message | Interaction journal | 单次或连续 Conversation | 用户原文可作为本人陈述的来源；历史 assistant 回答只帮助理解指代 |
| committed Observation | Interaction journal | 当前执行及恢复 | 按实际来源、引用绑定和读取范围提供证据；工具成功本身不证明内容满足目标 |
| Personal Knowledge Artifact / EvidenceSpan / Claim / Relation | Personal Knowledge Store | 长期知识生命周期 | 经过 visibility 和 retrieval 后可以 |
| 大文本、文件和生成产物 | Artifact Store | 由 ArtifactRef 生命周期管理 | 只有可见且有 source binding 时可以 |
| Graphiti node / edge / episode | Graph retrieval projection | 可从 Personal Knowledge/Note 重建 | 只作为 retrieval fact/ref，不是权威写源 |
| Embedding / search index | Retrieval projection | 可失效并重建 | 只能定位 canonical source |
| 当前 LLM Context | Model invocation input | 单次调用 | 不是持久化事实 |

历史 LangGraph checkpoint 表可能仍存在于数据库或运维清理范围；当前 Conversation 由 Interaction Journal 恢复，个人知识由其业务存储维护。已撤回后台调查的边界见 [ADR 0015](../adr/0015-withdraw-investigation-project.md)。

`AgentRuntime` 装配 `MemoryFacade` 供长期记忆读写使用。用户标识和 episode 查询的可选会话标识由调用方传入。参见 [Runtime 装配](../../src/personal_agent/orchestration/runtime.py)与[长期记忆入口](../../src/personal_agent/memory/facade.py)。

## 唯一写入口

长期知识只能通过明确的 Capture、Personal Knowledge ingest 或 governed Conversation save 进入：

```text
User-authored source
  -> visibility / scope validation
  -> Artifact and EvidenceSpan
  -> semantic extraction proposal
  -> deterministic admission
  -> Claim / Relation transaction
  -> optional graph and embedding projection
```

Conversation save 只允许模型选择用户消息中的逐字 `text_span`。Application 机械校验来源并冻结
Command；用户确认后复用 `KnowledgeService.solidify_conversation()`。模型回答、assistant message、
保存控制语义和检索结果都不能直接写成 Claim。

Knowledge delete/restore 由 `KnowledgeLifecycleService` 的 immutable Command、单一
`command_digest`、Operation 和 Receipt 管理。Graph/index 的删除只是随 canonical 状态变化更新
投影，不能反向删除或覆盖 Personal Knowledge facts。

### 纠错与默认回答

用户纠错不覆盖旧来源，也不把旧 EvidenceSpan 改绑给新 Claim：

```text
exact corrected statement
  -> new Artifact(source_type=user_correction)
  -> new EvidenceBlock / EvidenceSpan
  -> new active + user_asserted Claim
  -> supersede Relation -> old superseded Claim（旧 evidence/backlink 不变）
```

默认 `KnowledgeService.select_evidence()` 是 Claim-first read boundary：先按 owner、query relevance、lifecycle、support status
和 quality gate 选可回答 Claim，再沿该 Claim 的 valid EvidenceRef 读取 citation。`superseded`、`deleted`、
`rejected`、`uncertain` 以及没有可回答 Claim 的 raw EvidenceSpan 都不能独立进入答案；`conflicted` 只用于同时
展示未解决的双方。citation 的 `claim_ids` 只列出本次实际入选的 Claim，不复制 span 的历史 backlink 全集。
纠正入口按 authenticated owner 限定目标；它允许用户用新权威证据替换被自动判为 `rejected` 的候选 Claim，
但拒绝修改已 `superseded`、`deprecated` 或 `deleted` 的历史对象。

跨 owner、缺失或终态 Claim 均拒绝纠错。E10 的具体入口、用户结果及旧 evidence 保留检查由[评测盘点](../evals/02-current-case-inventory.md)维护。

## 读取与上下文

读取严格按以下阶段执行：

```text
Visibility
  -> Requirement Retrieval
  -> Semantic Selection
  -> Budget Materialization
  -> LLM Context
```

权限和 tenant/personal knowledge/user scope 必须先过滤。检索只产生候选 source/evidence；模型可以在可见
候选中做开放语义选择，但不能扩大 visibility。最终注入 Prompt 的 ContextPack 是临时只读视图，
不写回 Memory。

Conversation 历史只帮助解析追问、用户选择和当前义务。历史 assistant answer 不是事实证据；
如果它与本轮 canonical evidence 冲突，以本轮证据和领域状态为准。

## Graph 与 grounded read 的位置

Graph 与 Retrieval Index 是可重建读投影，不是长期事实 owner。Personal Knowledge 的 Claim、EvidenceSpan、conflict 和 scope 仍由 `KnowledgeService` 管理。

`GraphitiStore` 为图谱写入和查询装配嵌入适配器。单条嵌入沿用 Graphiti SDK 的 `OpenAIEmbedder.create()`。本地适配器负责批量分片，默认每批最多 10 条，按请求顺序合并结果。参见 [Graphiti 装配](../../src/personal_agent/memory/graphiti/store.py)和[嵌入适配器](../../src/personal_agent/memory/graphiti/dashscope_compatible_embedder.py)。

原适配器的 `create()` 只向 SDK 转发，造成两处签名需要维护。移除覆写后，方法绑定和源码对照确认单条调用继承本地 Graphiti SDK 0.29.0 的同签名异步方法，构造器和批量方法的语法树与变更前一致。

Capture 生成的 Note 由 `GraphitiStore` 转为 `GraphIngestDocument`，正文转换模块负责生成 `add_episode` 的 `episode_body`。原流程为非 Markdown 正文拆行，随后丢弃这些行并返回截断后的原文。正文转换先判定格式，非 Markdown 直接截断，Markdown 再拆行、处理上传标题和格式。参见 [Graphiti 正文转换](../../src/personal_agent/memory/graphiti/documents.py)。

本次重构以变更前后的正文 UTF-8 字节和异常类型、消息一致为验收条件。工程对照覆盖 9 种输入和 3 种截断长度，其中 12 个非 Markdown 组合须跳过拆行和换行替换。出现内容或异常差异时撤回处理顺序变更。

本地对照中，27 个组合的结果全部一致。12 个非 Markdown 组合的换行替换和拆行调用合计由 24 次降至 0 次。验证止于正文转换，未调用 Graphiti 服务。

`GraphitiStore` 为图谱写入装配模型响应适配器。Graphiti SDK 的实体摘要和实体消歧都消费条目中的 `name`。适配器分别转换两类响应的容器，再用同一条规则处理缺少 `name` 的字典条目，沿用 `entity_name` 和 `entity` 的优先级及空值处理。两类响应的字段兼容只需维护一处。参见 [Graphiti 模型响应适配器](../../src/personal_agent/memory/graphiti/llm_strategies.py)。

源码对照确认名称规则由两处减到一处。将私有函数的语句内联回两处调用点后，整模块语法树与改前一致，覆盖调用顺序、字段清理和异常路径。验证范围限于适配器源码与 Graphiti SDK 0.29.0 的消费契约。

面向用户的 grounded answer 只有一条链：

```text
Conversation turn
  -> model selects search_personal_knowledge when current goal needs saved facts
  -> visibility/scope-filtered personal evidence tool_result
  -> model may call admitted read-only tools such as web_search
  -> bounded Observations
  -> one Conversation FinalMessage
```

当前不存在平行的 runtime answer chain 或独立 knowledge Ask HTTP 入口。离线 retrieval benchmark 只评估候选与排序机制，不是隐藏 Router、Planner、Answer owner 或产品发布证据。

## 恢复边界

| 运行形态 | 恢复 owner | 恢复依据 |
| --- | --- | --- |
| Conversation | Interaction journal | committed messages、Observation、Feedback、usage、action order |
| Governed save | Interaction journal + Personal Knowledge | frozen Command、confirmation、Receipt |
| Knowledge lifecycle | Knowledge lifecycle store | Command、Operation、Receipt、Personal Knowledge state events |
| Research | Research store + worker queue | ResearchRun、event、delivery/limitation |

恢复只能重放已冻结事实或继续合法状态迁移，不能重新调用模型生成 Command，也不能重复外部副作用。

## 不变量

- 同一业务事实只有一个 owner、canonical model 和写入口；
- State 优先保存 ArtifactRef，不复制大型 Artifact；
- Retrieval Index 可重建，不是事实权威源；
- Conversation context、model output 和 trace 不自动升级为长期知识；
- Graph fact、Receipt、Verifier verdict 和 Completion 各自只证明自己的事实；
- 没有 source binding 的 provider answer 不进入 Evidence；
- 没有实际 E2E 缺口时，不新增统一 Memory Agent、Summary Store 或通用 checkpoint。

Verification 和 Completion 的决策边界见
[Verification 与 Completion](verification-and-completion.md)，当前顶层运行形态见
[核心架构当前状态](../architecture/core-architecture-current-state.md)。
