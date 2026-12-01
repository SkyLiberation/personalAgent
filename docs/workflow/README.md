# Workflow 文档索引

本目录说明 Application 用例和外部智能体委派的信息流。普通目标由 [Conversation Runtime](../topics/runtime.md)处理。

## 当前链路

| 阅读目标 | 文档 |
| --- | --- |
| 外部研究智能体的提交、Artifact 与父级综合 | [GPT Researcher A2A](gpt-researcher-a2a-workflow.md) |

## 责任与证据

Conversation 拥有当前用户目标和最终答复。Tool Gateway 和 Agent Gateway 产生实际执行记录，Conversation 按结果契约核验并交付。

系统级边界见[当前核心架构](../architecture/core-architecture-current-state.md)，工具协议见[工具专题](../topics/tools.md)，产品和发布证据见[评测盘点](../evals/02-current-case-inventory.md)。
