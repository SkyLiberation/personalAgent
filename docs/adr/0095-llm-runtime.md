# ADR 0095　由 llm 统一准备模型调用并按实际派发检查容量

2026-12-17 接受设计。提供方装配和重试决策已由 [ADR 0096](0096-llm-plugins.md) 更新。替换 [ADR 0094](0094-core-runtime-plugins.md) 中的模型装配。沿用 [ADR 0072](0072-session-model-selection.md) 的主体授权和恢复边界。[ADR 0109](0109-llm-bindings.md) 调整目录、调用准备和驱动绑定。

## 问题与验收

[改前工作树](../../.tmp/llm-1217/before/src/personal_agent/)基于 `e48b149a`。在 [东仓任务](../../.tmp/plugin-boundaries-1215/live/)上绑定正式 Bash 执行授权，重放入队、模型准备和派发到隔离 HTTP 端点，记录请求是否到达，端点固定拒绝，不伪造模型决定。[基线](../../.tmp/llm-1217/capacity-before-cap.log)的三组实测如下。

| 部署与实际选择 | 基线收到请求 | 目标收到请求 |
| --- | --- | --- |
| 有效默认路线，未使用的 OPENAI 容量缺失 | 否 | 是 |
| 两项全局配置完整，已选附加路线缺容量 | 是 | 否，报告 `capacity_profile_mismatch` |
| 默认路线与两项配置完整 | 是 | 是 |

根因是启动时把两套配置折叠成一个布尔值，执行策略没有本次派发的容量事实。只删除全局检查会漏掉第二组。另在改前及目标的 `src/personal_agent` 比较以下依赖。

```powershell
rg -n 'capacity_valid|ModelCalls|calls\.' orchestration/tools_plugin.py application/conversation/tool_batch.py application/conversation/execution_resources.py orchestration/llm_plugin.py
rg -n 'session_model_catalog|model_client|\.prepare\(' application/conversation/model_calls.py
```

旧模型插件直接创建会话选择、记录器与两种客户端，工具装配依赖整个模型协调对象。新增提供方要修改默认表，流式契约仅通知首次增量。目标是插件可独立准备调用，业务调用方复用同一路径，工具只接收结算检查点。

## 采用决定

核对本地 DeepSeek Harness 固定提交 [5cbf6b8d61 的装配](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L34)。按以下顺序替换，不保留兼容入口或执行旧数据迁移。

| 顺序 | 参照机制与落地 |
| --- | --- |
| 1 容量 | [调用准备](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm/src/index.ts#L955)捕获实际模型能力。本工程仍在最终编码后检查容量，Bash 或实验绑定缺失容量时在网络请求前拒绝。普通任务保留可选容量。 |
| 2 能力 | [一次性句柄](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm/src/index.ts#L151)绑定模型、能力和默认值。公开无密钥的 `ModelInfo`，同一准备结果可测量多次、发起一次逻辑调用。 |
| 3 调用 | [主循环](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L432)和[压缩](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/compaction/compaction-basic/src/summarizer.ts#L140)复用模型服务。会话主步骤持有选择与目的地身份，子会话和摘要用固定部署配置，同经准备、授权、追踪与派发。会话恢复优先本地解码完整原件。 |
| 4 适配器 | [注册](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm/src/index.ts#L383)先校验名称冲突。用部署组件收集内置及受信插件贡献，适配器决定参数、故障解释与传输实现。沿用现有 OpenAI 兼容协议和结构化输出。 |
| 5 解耦 | [主循环依赖](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L182)经服务协作。日志、会话选择和步骤预留留给会话侧，模型运行时不读轮次。工具获取日志、模板、资源策略和核账回调，移除对 `ModelCalls` 的依赖。 |
| 6 流 | [流协议](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm/src/types.ts#L496)和[组合入口](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm/src/index.ts#L1169)分开。沿用同步派发，用单次调用的回调接收增量和终态。显式订阅才交付内容。公共 Agent 事件只传首次增量位置，原件与最终解码仍由既有路径保存。 |
| 7 重试 | [策略来源](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm/src/index.ts#L419)与[重试执行](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm-retry/src/index.ts#L192)分开。本工程保留单一派发入口和持久化计划。是否重试及退避由 [ADR 0096](0096-llm-plugins.md) 的失败处理器决定。 |
| 8 发现与更新 | 参考[发现](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm/src/index.ts#L551)与[整批替换](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm/src/index.ts#L450)。由受信适配器发现路线，宿主显式刷新，失败保留原目录。禁止借同一 ID 更换目的地。新增能力限部署端，用户只读获准选项，不开放任意地址探测。 |

## 整体验证与停止条件

验收对照实际输入、发送次数、拒绝位置和交付，另核对路由刷新、撤权、流式分片和恢复。出现跨主体可见、错误派发、重复计费、输入漂移或原件恢复退化时停止切换。沿用单一派发路径，不增加事件存储或轮询任务。

## 2026-12-17 验证结果

[本轮差异](../../.tmp/llm-1217/target.patch)相对改前工作树涉及 22 个 Python 文件，增加 747 行，删除 410 行。新增代码主要用于一次性调用、适配器契约、流协议和目录发布。上文两条 `rg` 命令的匹配行分别由 19 降至 1、11 降至 0。第一条仅余工具批次读取 `decision.calls.index`。删除了全局容量标志、旧目录工厂、未使用的聊天客户端工厂和记录器上的增量回调。

以下命令从仓库根使用 `.venv` 的 Python 执行，脚本与结果保存在[本地工作目录](../../.tmp/llm-1217/)。`PYTHONPATH` 包含 `src;.;.tmp/llm-1217`。产品验证使用独立数据目录与临时数据库。HTTP 故障和流回放只验证相应边界。

| 脚本和参数 | 结果 |
| --- | --- |
| `capacity.py final-cap` | [三组](../../.tmp/llm-1217/capacity-final-cap.log)依次发送、拒绝、发送。第二组在 HTTP 前报告 `capacity_profile_mismatch`。另两组在端点收到预设的 400 |
| `sessions.py final-sessions` | [两个会话](../../.tmp/llm-1217/sessions-final-sessions.log)重启后的首请求各 5,234 字节，分别与基线一致。验证修订冲突、未知模型拒绝、子会话隔离、修订持久化与观察游标 |
| `adapter.py final-extension` | [部署插件](../../.tmp/llm-1217/adapter-final-extension.log)用已有模型请求与响应回放。重复路线导致刷新失败，旧快照仍可用。一次 503 后成功，收到工具增量、用量及唯一终态。句柄二次提交和撤回后派发均被拒绝，原件恢复未增加发送 |
| `retry.py durable503` | [主会话](../../.tmp/llm-1217/retry-durable503.log)收到 503，持久保存计划，重建宿主后按期发送相同请求。第二次返回 400，停止重试，两次尝试有前驱关联 |
| `current.py final-web` 与 `audit.py final-web` | [真实 Web 结果](../../.tmp/llm-1217/final-web/checked.json)为 2/2，MiniMax-M3.1-Flash 分别回答东仓 731、西仓 286。每题主会话 4 次调用、子会话 2 次调用、授权查询 1 次。[输入检查](../../.tmp/llm-1217/audit-final-web.log)核对 12 份请求的角色工具声明及隔离，未将随机回答文字作为等价条件 |

[收件箱](../../.tmp/llm-1217/inbox-delivery.log)、[静态角色](../../.tmp/llm-1217/projection0-ordinary.log)与[动态角色](../../.tmp/llm-1217/projection1-dynamic.log)的阶段回放覆盖步骤绑定和撤权。`scripts/check_layers.py`、`ruff check --select F401,F811,F821 src scripts`、`scripts/check_dev_spec.py` 和改动文件空白检查通过。未触发真实长历史压缩，未实测其他服务商、独立传输协议或发布数据集。未实现任意远端探测、运行中安装卸载插件或 Web 增量展示。
