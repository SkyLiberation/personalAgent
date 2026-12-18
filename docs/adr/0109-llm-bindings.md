# ADR 0109　模型目录、调用准备与驱动绑定

2026-12-18。[ADR 0117](0117-llm-generation.md) 更新生成与传输边界。调整 [模型运行时](0095-llm-runtime.md)、[模型扩展](0096-llm-plugins.md)与[循环插件](0107-agent-loop.md)的内部契约。沿用会话存储格式、模型选择权限、提供方参数、重试策略和外部接口。替换内部调用方，不保留旧接口。

## 问题与判据

在 1701b38d 加[改前工作树](../../.tmp/llm-1218/before/personal_agent/)和目标的 `src/personal_agent` 下执行以下命令。模型目录同时管理路线发布与请求连接，变更目录要理解模型传输、观测和原件解码。对话调用协调器在预留、准备、派发时分别判断主会话和固定模型，恢复时重写一遍准备规则。模型插件的装配入口也无法独立向会话选择服务提供目录。

```powershell
rg -n 'PreparedCall|AdapterBinding|connect_chat_adapter|recover_chat_model_response|TracePayloadPolicy|RequestRecovery' infra/session_model_catalog.py
rg -n 'route_mode|\.prepare_call\(|\.prepare_fixed\(|\.runtime\.|transport_identity' application/conversation/model_calls.py
```

## 固定源码与决定

本地 DeepSeek Harness 版本 `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。[基础清单](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L35)装配核心，另行启用[重试](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L100)和[提供方](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L566)。

| 职责 | 源码依据 | 在 personalAgent 中的分工 |
| --- | --- | --- |
| 提供方与路线 | [目录](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/llm/llm/src/index.ts#L465)按注册项列出提供方，[模型信息](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/llm/llm/src/index.ts#L755)按注册项解析 | `ModelRoutes` 独占注册、发现、目录发布和目的地约束，按主体过滤。更新失败仍可读上次成功目录。发送前在原锁内复查实时权限、凭据和目的地。 |
| 调用准备 | [适配器](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/llm/llm/src/index.ts#L272)准备单次调用。[运行时](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/llm/llm/src/index.ts#L955)从同一注册项求出配置、重试策略和派发函数，拒绝重用或变更配置 | `LlmRuntime` 按已解析路线准备 `PreparedCall`，统一连接适配器和恢复响应。首次使用已准备连接，后续物理发送按相同选择重新解析。已有调用不得转发到变化的目的地。 |
| 驱动 | [步前选择](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L291)与[请求准备](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L611)固定模型和推理强度，[派发](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L472)使用准备结果 | `DriverModels` 绑定主会话或部署固定模型。主决策预留时在原事务取得选择、修订与传输标识，恢复先检查原调用和原件。子会话和摘要沿用固定模型，不能继承主会话选择。 |
| 失败 | [循环请求错误](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L531)交给[独立策略](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/llm/llm-retry/src/index.ts#L241) | 保留循环插件的有序恢复扩展。提供方声明策略，重试插件决定是否再发，`ModelCalls` 协调登记、预算、事件、失败归类和重试落盘。 |

单纯转发旧运行时会保留跨层的重复路由决定。将目录复制给不同驱动又会分裂撤权和刷新状态。每个部署创建一个目录，每个驱动只保存已有端口的引用。模型插件统一声明部署收集项，供装配、来源校验和预设隔离共用。删除准备和发送间未读取的用量副本，测算仍使用构造请求时的用量，派发仍从会话读取最新用量。主会话和独立评测复用追踪策略选择。独立评测客户端有独立的调用授权与存活范围，不向其注入会话或宿主。

## 验收计划

用归档真实请求对照四个内置提供方、主子委派、规划控制和限流重启的实发字节。复核会话选择修订、未发布模型和子会话读拒绝。用现有外部提供方回放重复发布、刷新、撤权、一次派发、流结束和原件恢复，检验禁用、移除重试和扩展顺序。真实 Web 入口使用 MiniMax-M3.1-Flash 核对东仓 A0 为 731、西仓 A1 为 286，分别由对应成员查询一次。若派发、授权、恢复或调用次数偏离预期，定位最早责任，无法保持则撤回相应调整。

## 验收结果

与本轮开始时的工作树相比，[生产源码差异](../../.tmp/llm-1218/production.patch)涉及 18 个文件，增加 300 行、删除 241 行。新增单次调用运行时和驱动绑定，净增 59 行。上述两组检索的命中行数分别从 15 和 11 降为 0。[分层检查](../../scripts/check_layers.py)禁止目录反向依赖发送实现，也限制循环直接获取模型运行时。

| 范围 | 结果与限制 |
| --- | --- |
| [改前、改后请求对照](../../.tmp/llm-1218/compare.py) | 本地 HTTP 回放 15 对请求，逐字节一致。覆盖四个内置提供方各 1 对、会话模型选择 2 对、主子隔离 4 对、限流重启 4 对、规划审阅 1 对。主子隔离回放捕获请求后按脚本返回 400，只验输入。两个限流用例重启后发送原请求，没有混入后到的消息，也没有重复发出步骤事件。 |
| [目录与选择](../../.tmp/llm-1218/sessions.py) | 两个会话都保留模型选择修订与事件游标。拒绝旧修订、未发布选择和子会话读取。移除任一内置提供方时，使用该提供方的配置在发送前失败。 |
| [外部适配器](../../.tmp/llm-1218/adapter.py)与[恢复扩展](../../.tmp/llm-1218/chain.py) | 验证发现、重复发布拒绝、刷新、撤权、503 后重试、流结束、禁止重用与原件恢复。禁用重试只发一次，重启后移除插件不再派发，扩展可按顺序委托和否决。一次容器清理失败，单独清理后[整组复跑通过](../../.tmp/llm-1218/adapter-clean.log)。 |
| [独立评测客户端](../../.tmp/llm-1218/standalone.py) | 关闭追踪、脱敏和完整载荷三种配置的请求 JSON 分别与改前相同，均解析出 `tool_list_agents`。关闭远端追踪上传，只验证本地构造和消费。 |
| [Web 答案](../../.tmp/llm-1218/live/checked.json)与[回执](../../.tmp/llm-1218/live/receipt-audit.json) | 首轮临时 PostgreSQL 连接超时，在模型请求前中断。单独重跑正式 Web 入口，使用验证用库存插件及真实 MiniMax-M3.1-Flash，2 个会话均通过。东仓 A0 返回 731，西仓 A1 返回 286，分别查询一次。每个会话主驱动 4 次、子驱动 2 次请求，四个角色的系统提示和工具声明均与改前轨迹一致。 |

本轮验证内部职责调整。其他提供方只做本地协议回放，未运行发布数据集。在仓库根复核以下项目，前 3 条需要本机忽略目录内的回放产物。

```powershell
.\.venv\Scripts\python.exe .tmp/llm-1218/audit.py live
.\.venv\Scripts\python.exe .tmp/llm-1218/receipts.py live
.\.venv\Scripts\python.exe .tmp/llm-1218/compare.py
.\.venv\Scripts\python.exe scripts/check_layers.py
.\.venv\Scripts\python.exe -m ruff check --select F401,F811,F821 src scripts
.\.venv\Scripts\python.exe scripts/check_dev_spec.py
git -c core.safecrlf=false diff --check
```
