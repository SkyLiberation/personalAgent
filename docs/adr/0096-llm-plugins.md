# ADR 0096　将模型失败恢复与提供方独立装配

2026-12-17 接受。替换 [ADR 0095](0095-llm-runtime.md) 中的内置提供方列表和重试决策归属，保留步骤身份、授权、原件和持久化重试计划。无旧数据迁移或双入口。后续部署装配和驱动绑定见 [ADR 0109](0109-llm-bindings.md)。

## 问题和依据

[改前工作树](../../.tmp/llm-split-1217/before/)基于 `e48b149a`，含未提交改动。`rg -n 'ModelDispatchExecutor|BUILTIN_ADAPTERS' src/personal_agent` 可定位协议客户端直接构造重试执行器、模型工厂固定加入四个提供方。因而仅改部署清单不能移除重试处理器或移除一个内置提供方。`max_retries=0` 只能限制次数，无法替换决策者。[已有主会话](../../.tmp/llm-1217/retry-durable503.log)给出 503、重启、400 的续接基准。

核对 DeepSeek Harness `5cbf6b8d614020bb10f4c1343b0f26c61a40767f` 的[基础装配](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L99)。[循环](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L531)交出失败、提供方和准备时捕获的策略。[恢复插件](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm-retry/src/index.ts#L191)决定处理、退避或交给后续处理器。[通用适配器](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm-pi-ai/src/index.ts#L391)与 [DeepSeek](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm-deepseek/src/host.ts#L84)按提供方注册，冲突由模型服务拒绝。

## 决定和保护

1. `agent-loop` 装配有序的请求失败处理器，按声明顺序查询，首个明确决定生效。无人处理时结束。该同步决策与面向观察者的 `agent/request-error` 通知分开，避免重放通知产生额外派发。处理器只接收不可变的调用身份、失败、策略、次数与期限，不接收请求正文或密钥。
2. 重试插件决定错误是否可重试及退避，尊重 Retry-After。执行层复核前驱、额度、期限和当前许可。Web 将计划写入原 Journal 后释放写锁，重启按原计划接续。非持久调用在调用内等待。恢复插件不得突破部署上限或使永久拒绝可重试。输出协议修复与历史压缩仍有各自契约。去掉插件后，已有计划也不能单独触发重发。
3. 提供方插件分为 `llm-openai-compatible`、`llm-deepseek`、`llm-minimax`、`llm-mimo`。每个部署插件提供一个 `ModelAdapter`，可共享编码器。`llm` 只使用已注入的适配器。缺少已配置提供方或名称冲突时拒绝装配，未设置模型时允许空目录。已存原件可在无网络时本地解码。独立评测显式装配同一组默认实现。
4. `Profile.model_plugins` 默认启用以上五项，整组替换。与角色插件分列，避免模型部署选项改变角色权限和步骤工具摘要。重建宿主后生效。沿用既有插件加载和资源关闭边界，不增加运行时卸载器或重试日志。

## 验收与撤回条件

用[已归档的东仓输入](../../.tmp/plugin-boundaries-1215/live/)在隔离端点对照启用、禁用和重启后移除重试处理器时的发送次数。逐一装配提供方，检查请求字节与缺失依赖时的拒绝。真实 Web 另查双仓交付及授权。出现越权、重复派发、重试预算扩大或请求漂移则停止切换。

## 2026-12-17 验证结果

相对本轮改前工作树，[代码差异](../../.tmp/llm-split-1217/target.patch)涉及 22 个 Python 文件，增加 536 行、删除 275 行。原 `ModelDispatchExecutor` 和 `BUILTIN_ADAPTERS` 的源码引用均已清除。新增成本包括有序的失败决策契约、独立工厂及部署清单校验。原派发逻辑移到 [dispatch.py](../../src/personal_agent/plugins/llm/llm/infra/dispatch.py)。模型协议客户端不再导入重试插件或具体提供方。[分层检查](../../scripts/check_layers.py)约束这些依赖。

从仓库根用 `.venv` 的 Python 执行[本地验证脚本](../../.tmp/llm-split-1217/)，`PYTHONPATH` 为 `src;.;.tmp/llm-split-1217`。各脚本参数区分运行目录，使用独立数据目录和临时 PostgreSQL。[校验和清单](../../.tmp/llm-split-1217/checksums.json)仅覆盖本轮本地证据。

| 运行与输入 | 结果 |
| --- | --- |
| `retry.py before-retry` 与 `retry.py durable` | [改前](../../.tmp/llm-split-1217/retry-before-retry.log)和[改后](../../.tmp/llm-split-1217/retry-durable.log)均在 503 后写入计划、重启保留原时间，按期重发一次相同请求，400 后停止 |
| `disabled.py off`、`removed.py removed` | [首次禁用](../../.tmp/llm-split-1217/disabled-off.log)和[重启时移除](../../.tmp/llm-split-1217/removed-removed.log)均只发送一次，未留下待重试计划 |
| `chain.py order` 与 `adapter.py final-ext` | [两个外部处理器](../../.tmp/llm-split-1217/chain-order.log)依次放行、终止，后续重试插件不能再发。[外部提供方](../../.tmp/llm-split-1217/adapter-final-ext.log)用原件回放，验证发现冲突、撤权、503 后成功、单次提交、增量和原件恢复 |
| `providers.py before-wires` 与 `providers.py final-wires` | [四个提供方](../../.tmp/llm-split-1217/providers-final-wires.log)分别单独启用时，与[改前](../../.tmp/llm-split-1217/providers-before-wires.log)请求逐字节相同。按拆分顺序分别为 5,227、5,222、5,234、5,252 字节。四次缺少必需提供方均在发送前失败。隔离端点返回 400，只验证装配和编码 |
| `capacity.py cap`、`sessions.py session` | [容量三组](../../.tmp/llm-split-1217/capacity-cap.log)依次发送、拒绝、发送。[两个会话](../../.tmp/llm-split-1217/sessions-session.log)重启首请求与历史基线一致，修订、游标和主体隔离均符合预期 |
| `current.py web`、`audit.py web` | [实际部署](../../.tmp/llm-split-1217/web/inventory.json)只启用 `llm-retry`、`llm-minimax` 两项模型插件。[真实 Web 任务](../../.tmp/llm-split-1217/web/checked.json)通过 2/2，东仓 731、西仓 286。每题主会话调用 4 次、子会话 2 次、授权查询 1 次。[请求核对](../../.tmp/llm-split-1217/audit-web.log)覆盖 12 份实发输入 |

另检查空模型目录、默认部署、四个提供方各两种结构化输出装配，以及三个独立评测入口的导入。工具预设维持 26 项，默认部署从 34 项变为 39 项，注册表从 39 项变为 44 项。`scripts/check_layers.py`、`scripts/check_dev_spec.py`、Ruff 的 `F401,F811,F821` 和改动文件空白检查通过。真实模型只使用 MiniMax-M3.1-Flash，未执行公开数据集发布评测。
