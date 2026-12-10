# Knowledge Delete / Restore Workflow

> 历史记录。相关应用内能力已退役，本文保留当时的设计和证据。[退役决定](../adr/0061-remove-local-knowledge-management.md)

知识删除不是开放式 Agent 规划问题。调用方必须先给出 canonical `note_id`；
系统只负责确认、幂等执行、恢复和审计，因此使用固定 Application Use Case。

## 生产主链

```text
POST /api/notes/{note_id}/delete-commands
  -> KnowledgeLifecycleService.prepare_delete
  -> knowledge_lifecycle_operations(awaiting_confirmation)

POST /api/knowledge-delete-commands/{command_id}/decision
  -> path command_id + identity/scope + confirmation_ref 校验
  -> 服务端读取 immutable Command 与内部 command_digest
  -> one transaction:
       KnowledgeItem/Claim state transition
       Personal Knowledge KnowledgeStateEvent
       knowledge_lifecycle_receipts
  -> KnowledgeDeleteOperationView(executed, receipt)
```

准备阶段只保存 Command 和待确认操作，不修改知识项或 Claim。进程重启后，客户端可查询操作并继续确认；重复确认返回同一 Receipt，不重复状态迁移。

## 恢复主链

```text
executed delete command
  -> prepare restore command
  -> independent confirmation
  -> read previous states from delete receipt
  -> restore KnowledgeItem/Claim + state events + restore receipt
```

Restore 使用独立 Command/Receipt，因为 payload、前置条件和执行结果与 Delete
不同；两者共享 operation/receipt 表，不创建通用 Workflow、Planner 或 lifecycle
Event 体系。

## 安全边界

- HTTP 入口解析 authenticated user；body 中的 user 不能扩大 scope；
- 一个服务端 `command_digest` 绑定 canonical Command、Operation 与 Receipt，不能代替身份或 Policy，
  也不由客户端回传；
- command owner、personal knowledge、状态或 confirmation 不匹配时 fail closed；
- reject 后不能 confirm；
- delete receipt 是恢复 previous states 的唯一依据；
- Personal Knowledge aggregate 拥有 Item/Claim 状态，Lifecycle Service 不能复制事实；
- Conversation 可准备同一种删除 Command，确认与执行仍经过本流程；旧直接 DELETE、snapshot restore 和直接执行删除的 Tool/Procedure 路径不可达。

## 为什么不用 Agent Workflow

模型可在上游帮助寻找候选知识。选定 `note_id` 后，后续只有准备、确认、执行与恢复等确定性迁移，由 `KnowledgeLifecycleService` 统一完成；候选选择本身不执行删除。

## E2E

`E04/E10` 是直接业务入口的 Application Integration，`E22` 验收自然语言删除的 Product E2E；分类和实际结果见[评测盘点](../evals/02-current-case-inventory.md)，不将直接 API 用例计入产品发布分母。相关检查点包括：

- prepare 零副作用；
- scope、错误 command id、缺失确认和 reject 反事实；
- prepare/confirm 与 delete/restore 之间的进程重启；
- 相同 Command 重放返回同一 Receipt，且不重复状态事件；
- Item/Claim previous states 精确恢复；
- 旧路径不可达。

详细架构理由见 [ADR 0001](https://github.com/SkyLiberation/personalAgent/blob/eaa7639bdbc4c9fe6ea2a0dd7d4c6883597e2108/docs/adr/0001-governed-knowledge-delete-command.md)。
