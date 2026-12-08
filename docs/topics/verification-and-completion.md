# Verification 与 Completion

本文是 Agent 内部 Verification 架构、决策所有权和当前生产实例的 canonical 文档。产品用例和
Workflow 文档只引用这里，不复制另一套通用 Verifier 定义。

## 定位

由业务结果契约决定需要哪些检查。普通问答在提交正文并满足执行边界后直接交付。会话 Goal 的完成或阻塞由主模型报告，Goal 服务校验作用域、版本和阶段迁移。[会话 Goal 决定](../adr/0066-session-goal.md)

## 当前核验覆盖与适用边界

检索实验从本轮实际提交恢复原稿，核对原执行事实、冻结配置及文件，缺件时将具体差距送回原 Turn。当前普通 Conversation 没有独立的目标或答复语义核验模型。[领域交付入口](../../src/personal_agent/application/conversation/research_delivery.py)

## 决策所有权

```text
Goal / Required Result
  -> Candidate Result
  -> Execution Facts + Evidence
  -> Domain Verifier
  -> Verification Assessment
  -> Repair or Completion Gate
```

| 决策 | Owner | 禁止越界 |
| --- | --- | --- |
| Tool/Command 实际执行了什么 | Gateway / Executor | Verifier 不得改写 Receipt |
| 候选结果是否语义满足 | 领域 Verifier | 不得授权、执行或宣告完成 |
| Evidence ref 是否属于本次可见集合 | 确定性 Admission | 不得补造 Evidence |
| required result contract 是否齐全 | Domain Completion Gate | Receipt 或 verifier verdict 不能替代 |
| 何时触发、预算和修复次数 | Application Runtime | 模型不能自行跳过必需验证 |

Verifier 的开放语义输出由模型或外部权威拥有；引用集合、digest、scope 和状态迁移由确定性代码
拥有。模型不可用时只能返回 `insufficient_evidence`、暂停或请求缺失能力，不能用 fixture、
关键词或回答组装器生成替代“通过”。

## 当前生产实例

普通交付与检索实验的边界见上文。历史通用语义核验的接入与证据保留在[旧版规格](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/analysis-goal-maintenance.md#L112)。

## Conversation Grounded Answer

Conversation 根据任务使用已读取的附件、网页和获准工具结果写成完整候选。工具读取证明实际取得的内容及其来源。主模型依据实际读取结果引用材料。交付由同一 Conversation 结果契约验收。[检索与证据推理](retrieval-reasoning.md)

## Verification 与 Completion

**Verification 通过表示判断主体对当前候选给出了允许交付的判断，不能当作语义必然正确的证明。** Completion 检查任务契约所需的执行事实、适用判断及产物是否成立，并绑定当前交付；它不独立解释任意自然语言目标。普通直接回答使用 Conversation 的结果契约。

当前门禁分布在 [ConversationService](../../src/personal_agent/application/conversation/service.py) 和[检索实验交付](../../src/personal_agent/application/conversation/research_delivery.py)等责任入口。下列关系分别证明各自边界：

- 外置结果是否补读由模型依据任务决定。实际返回的窗口提供可定位证据，逐份检查是否已读的交付条件已退役。[会话文件契约](../context/tool.md#会话文件替换决定)
- 目标的确定性准入校验作用域、版本和结构，启用时由语义核验判断候选定义与用户要求是否一致。[目标维护决定](../adr/0048-conversation-goal-maintenance.md)

核验消费适用的用户原话、生效目标、完整候选及其实际引用证据。提取出的条件列表和 Plan 完成状态都不能单独作为交付依据。

## 执行证据

检索实验完成按 [ADR 0037](../adr/0037-experiment-submission-first-delivery.md)检查实际候选、引用、原开发／最终执行、冻结及权限。缺口交回模型；检查通过后直接提交并返回同一 Final。Python 原件仍由 Artifact 保存，恢复和已完成返回消费同一完成契约。入口为 [research_delivery.py](../../src/personal_agent/application/conversation/research_delivery.py)。

退役前的 `ASK-001A/B` 记录了当时的知识检索契约。[退役决定](../adr/0061-remove-local-knowledge-management.md)

- `ASK-001A`：Conversation 逐项引用互斥个人资料并明确冲突，禁止 web、跨 principal 泄漏和知识写入；
- `ASK-001B`：同一 FinalMessage 同时消费 personal knowledge 与官方 web Observation；

旧版独立分析核验结果见[历史记录](../optimization/to_verify/verify_results/analysis-correctness.md)。
