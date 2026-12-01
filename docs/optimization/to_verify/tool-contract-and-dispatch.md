# Tool 与 MCP 统一调用剩余验收

> 历史记录。相关应用内能力已退役，本文保留当时的设计和证据。[退役决定](../../adr/0061-remove-local-knowledge-management.md)

问题编号 `CONVERSATION-TOOL-CONTRACT-001`。步骤绑定、派发、回执与 MCP 连接恢复已接入。已关闭问题及决定性证据见[实施记录](../completed/tool-binding-and-mcp-runtime.md)。现行行为见[工具专题](../../topics/tools.md)和 [ADR 0060](../../adr/0060-tool-binding-and-mcp-source.md)。准入状态由 [Future 队列](../../future/design-optimization-backlog.md)维护。

## 知识检索补证

首轮正式 Web 双评审基线只检索到标题和出处。搜索随即从模型工具面撤下，答复误把原文第四列当作支持结论。现行方案允许针对缺失事实或出处继续查询。相同查询只有在同任务原回执完整可见且当前知识版本一致时才复用。PostgreSQL 用属主的现有事实推导版本，无独立写入。真实回执的范围、版本变化及相同请求回指均已回放。[基线](../../../.tmp/tool-contract-knowledge-baseline/review.json) · [作用域及版本回放](../../../.tmp/tool-contract-t4/report.json)

首轮目标取回了两份评审的正文片段，仍误解第四列。基线和首轮目标的入库夹具都缺少原表标题。一次有界修正补齐列名，并在已有知识原文后提示直接使用已覆盖事实。修正后，正文使用三次检索，正确关联两份出处，并明确审计失败不足以证明整体通过。答复仍把乙方已列出的设计项目写成欠缺。该样本未达到两个评审事实准确归属的整题判据。两份评审来自 [Baseline-first 审计](../../evals/03-baseline-first-audit.md)和[评测用例设计](../../interview/09-e2e-case-design-review.md)。[首轮目标](../../../.tmp/tool-contract-knowledge-target/review.json) · [修正后的结果](../../../.tmp/tool-contract-knowledge-target-final/review.json)

L01 单事实基线、首轮目标、修正后各运行一次。三次均答对随机码且另一主体的值未进入追踪。知识检索次数依次为 1、2、1，总 token 为 24,061、33,157、31,529。历史 20,000 门槛未通过。修正组在第一次检索前有一次 Goal 核验驳回并重提，主循环 24,837 tokens，Goal 核验 4,568 tokens，交付核验 2,124 tokens。该轮的用量差不能归给重复检索。[单事实基线](../../../.tmp/tool-contract-knowledge-baseline/l01.json) · [首轮目标](../../../.tmp/tool-contract-knowledge-target/l01.json) · [修正后的结果](../../../.tmp/tool-contract-knowledge-target-final/l01.json) · [原始用量分解](../../../.tmp/tool-contract-t4/l01-token-breakdown.json)

## 条件实验

程序化调用只作为独立候选。用相同邮件任务比较原生调用与程序仅传递搜索产出的真实 ID，检验唯一匹配、空匹配和零外部副作用。只有获得可归因的总成本或时延收益才改变运行时。已接入的 MCP 原生调用独立运行。[DeepSeek Harness 参考](../../vsDSH/2026-11-23-programmatic-tool-calling.md)
