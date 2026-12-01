# Retrieval 与证据推理

本文说明检索资源如何为 Conversation 答复提供证据。Conversation 拥有最终答复，各工具返回实际取得的内容和来源。

## 当前产品路径

```text
中文用户目标
  -> Conversation 模型选择所需资料
  -> 读取获准附件或调用受治理的外部检索工具
  -> 按身份与作用域执行读取
  -> bounded Observation 与可引用原文
  -> 主模型使用结果与可见来源，提交完整 FinalMessage 候选
  -> 各自适用的单次语义核验与 Completion
  -> 交付确切通过的 FinalMessage
```

外部资料由模型选择 `web_search` 发现、`web_read` 读取，长正文通过 Artifact 搜索和重读。搜索摘要、已返回正文、未读部分及查询执行条件分别物化；坐标和读取覆盖由 [Context](context-engineering.md#查询执行事实与来源证据)拥有。

## 检索资源契约

| 资源 | 执行结果与消费者 |
| --- | --- |
| 会话附件与工具原件 | Artifact 保存原件，Conversation 按授权路径读取实际窗口并保留来源坐标。 |
| Web | 检索发现摘要和指定 URL 的实际提取正文由 Gateway 返回。 |
| MCP | 获准来源通过工具回执返回内容，长结果按会话文件规则重读。 |

## Graph 边界

应用内知识图谱已经退役。旧图谱证据契约及退役范围见 [ADR 0012](../adr/0012-graph-retrieval-evidence-only-boundary.md) 和 [ADR 0061](../adr/0061-remove-local-knowledge-management.md)。

## Evidence Engine 与离线策略

Open RAGBench、MultiHopRAG 等评测检索、融合、重排及证据选择；离线策略的 `ContextPack` 或 scorer 结果只证明其组件边界。

独立 Ask 在 `61ffadb` 退役时，结构检索器失去最后一个生产调用方。旧实现、导出和 Runtime 装配已移除。源码对照确认生产引用归零，其余装配保持一致，CLI 与 Web 入口导入通过。Open RAGBench 在评测 runner 内构建自己的章节图。

当前 Conversation 不运行独立 Ask workflow，也不把多源候选自动串成第二个答案服务。历史 `current_runtime_ask` 结果保留原代码和配置身份；运行方式与证据分类见[评测索引](../evals/README.md)，不得用历史组件得分推导当前产品结果。

## 失败与完成

服务未配置、不可达或读取失败形成明确失败事实；过滤后没有候选就是空候选。模型依据实际资料判断补证、修订、澄清或限制，有范围的未知按原用户结果契约验收。无据声明由来源支持核验处理；来源、坐标或身份越界由确定性准入拒绝。

检索命中、工具成功和非空 `ContextPack` 都不表示用户目标完成。Verification 和 Completion 的当前实例见[核验专题](verification-and-completion.md)，实际用户结果由[评测盘点](../evals/02-current-case-inventory.md)维护。
