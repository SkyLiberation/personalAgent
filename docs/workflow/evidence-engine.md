# 历史研究简报的证据核验

已退役的 Research 简报流程曾通过 `verify_digest()` 核对来源与论断，按判据收窄出处或移除条目。组件和调用链随应用内 Research 退役。[历史流程](research-once-workflow.md) · [ADR 0062](../adr/0062-remove-research-tools.md)

## 源文与论断

`research_sources_to_evidence()` 将真实取得的 `ResearchSource` 转为 `EvidenceItem`，保留来源 ID、地址、标题、摘录和已获取的正文。

`ClaimGrounder.verify_claims()` 将论断与来源片段对齐。默认判据使用词项重合、数值和极性，输出支持程度、片段以及支持来源 ID。Research 将这些 ID 与实际来源和检索决策绑定。

## 验证职责

证据核验标签属于 Research 简报的来源检查。Conversation 的回答核验使用自己的目标、来源和验收条件。[核验与交付](../topics/verification-and-completion.md)
