# ADR 0117　统一模型生成与单次传输

2026-12-18。补充 [ADR 0109](0109-llm-bindings.md)。替换提供方的内部传输接口，不保留旧工厂适配层。保持模型可见参数、历史原件、发送许可、费用与重试约束。

## 现状与判据

在 1701b38d 加[改前工作树](../../.tmp/llm-core-1218/before/personal_agent/)和改后源码包下运行以下检索。

```powershell
rg -n 'ModelDispatch|RequestRecovery|replay_record|dispatch_adapter|_generate_chat|_generate_structured|traceable' infra/structured_model.py
rg -n 'dispatch_adapter|_take_adapter|StrictJsonSchemaAdapter|JsonObjectStructuredAdapter' infra/prepared_model_call.py infra/model_providers/__init__.py orchestration/standalone_models.py
```

1,447 行的 SDK 客户端模块同时选择重试、验证原件、修复输出、导出追踪并执行网络操作。部署把整次调用交给首个传输，再由它回调获取下一次传输。自定义传输若照搬此实现还要调用具体 SDK 类的私有方法。恢复原件依靠一个没有适配器的 SDK 客户端。独立评测另行选择具体协议子类。仅移动注册工厂会保留这些依赖。目标为两组检索归零，模型生成流程只有一套。

## 参考与取舍

本地 DeepSeek Harness 提交 `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。[基础装配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L35)安装运行时，另行登记重试和提供方。

| 源码机制 | 本工程采用方式 |
| --- | --- |
| [准备时固定注册项](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/llm/llm/src/index.ts#L955)、[循环准备调用](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L626) | `LlmRuntime` 从同一条路线绑定提供方参数、权限和重试策略。`PreparedCall` 只管理一次提交、原步骤身份和流的启闭。测量和首次发送使用同一传输。 |
| [运行时派发](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/llm/llm/src/index.ts#L1075)、[流入口](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/llm/llm/src/index.ts#L1165) | `ModelGeneration` 为每次生成建立一次 `ModelDispatch`，统一控制初次发送、传输重试与协议修复。只在需要新物理请求时更新路线。提供方只测量和发送一次，返回完整原件，不能取得重试调度器。独立评测复用同一生成流程，授权仍由独立入口提供。 |
| [响应组装](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/llm/llm/src/assembler.ts#L38)和[失败处理](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/llm/llm-retry/src/index.ts#L241) | SDK 负责物理流、时限、发送前授权和原件归档。`ChatProtocol` 从相同原件解码实发与恢复结果，负责结构化输出和工具调用修复。恢复不构造传输。追踪与用量观察独立。保留本工程的持久重试、原件优先及取消约束，策略仍由独立插件决定，循环保留恢复扩展顺序。 |

采用每次调用独立的记录列表和发送计数，避免可复用的评测客户端在请求间共享预算。一次新的协议修复必须重新过容量与许可检查。无原件或原件不足时只有恢复入口能请求继续派发，已完成的历史结果不得再次计费。

## 验收

对照四个内置提供方、主子隔离、会话选择、规划审阅、限流重启、提供方上下文溢出、结构化摘要修复及独立评测请求。检查目录刷新失败、撤权、单次提交、外部提供方 503 后重试、流结束、原件恢复、禁用及移除重试和插件顺序。真实 Web 中文委派要求东仓 A0 返回 731、西仓 A1 返回 286，各查一次，主会话不能直接使用库存工具。若出现请求漂移、重发、越权、预算或归档差异，先定位责任，撤回无法保持契约的变化。

## 验证结果

- [本轮生产源码差异](../../.tmp/llm-core-1218/production.patch)涉及 10 个文件，新增 1,068 行、删除 1,125 行。SDK 模块从 1,447 行降至 469 行。两组检索从 27、6 处降至 0。依赖检查禁止 SDK、协议和观测模块反向依赖生成与调度模块。
- [12 组离线对照](../../.tmp/llm-core-1218/compare.py)通过。25 对 HTTP 请求的原始字节一致，3 对独立评测请求的 JSON 规范化结果一致。18 份归档请求按组对比版本分布一致。[结构化摘要](../../.tmp/llm-core-1218/structured-final.log)覆盖四种输出方式，原生工具模式先回放错误工具再修复。四种模式再次解码原件均未增加发送。
- [外部提供方](../../.tmp/llm-core-1218/adapter-final.log)使用默认 SDK，503 后重试一次，撤权未发送，已有结果可恢复。自行实现传输的插件须通过 `connect(binding)` 返回实现 `measure_capacity(request, *, stream)` 和 `send(attempt)` 的传输，并负责授权、单次发送与原件记录。未联调第三方自建传输。
- 真实 Web 中文任务使用 MiniMax-M3.1-Flash 和本地库存插件。[两份答案与回执](../../.tmp/llm-core-1218/web/receipt-audit.json)一致，东仓 731、西仓 286，[各查询一次](../../.tmp/llm-core-1218/web/probe.log)。12 次模型调用中，四个主子角色的系统消息和工具定义均与改前同角色一致。其余提供方仅验证离线请求。

本地复核从仓库根用虚拟环境 Python 依次运行 `.tmp/llm-core-1218/audit.py web`、`.tmp/llm-core-1218/receipts.py web` 和 `.tmp/llm-core-1218/compare.py`。上述工作树证据限本次开发验证。
