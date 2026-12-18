# ADR 0094　按模型、提示和会话职责装配核心插件

2026-12-17 接受设计。C4 的投影注册和消费见 [ADR 0102](0102-session-projections.md)。会话数据与写入作用域的分工由 [ADR 0099](0099-session-services.md) 更新。内部重构，部署清单增加五个固定插件。调整 [ADR 0091](0091-agent-loop-plugin.md) 中收件箱与会话推进的分工。模型装配与调用记录的现行分工见 [ADR 0095](0095-llm-runtime.md)。

## 问题与验收范围

基线为 `e48b149a` 加已有工作树改动，含 [tools](0093-tools-plugin.md)。对[改前快照](../../.tmp/core-plugins-1217/before/src/personal_agent/)及目标的 `src/personal_agent` 分别运行以下命令。

```powershell
rg -n 'build_structured_model_client\(|build_session_model_catalog\(|ModelCalls\(|SessionModels\(|SystemPrompt\(|SqliteInteractionJournal\(|FileModelInvocationOriginals\(|SessionObservation\(|TaskOutcomes\(|LifecycleReader\(|SessionDrive\(' orchestration
rg -n 'calls\.(session_model_catalog|model_client)|catalog\.prepare\(' application/conversation/model_decision.py
```

组合根、循环工厂和 Runtime 分别创建模型服务，首次决策与溢出恢复又各自解释模型绑定。每个驱动重新构造提示组装器。日志绑定分散在工厂和别名表，宿主手工连接三种读取路径。接收输入和恢复会话绑定于同一驱动，无法从依赖图判断谁先就绪。仅补五个插件名称仍保留全部装配依赖。

## 决定与依据

核对本地 DeepSeek Harness [基础装配](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L34)与[循环依赖](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L182)。按下列顺序替换旧入口，复用 Dishka 的宿主作用域和现有业务契约。

| 目标 | DSH 机制 | 本工程归属与防护 |
| --- | --- | --- |
| C1 模型 | [准备调用](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm/src/index.ts#L955)固定提供方和模型，再交给[流式执行](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm/src/index.ts#L1165) | `llm` 向会话、历史压缩和驱动提供同源模型能力。会话保留步骤绑定、原件及用量登记。调用准备与失败处理随后分别由 [ADR 0095](0095-llm-runtime.md) 和 [ADR 0096](0096-llm-plugins.md) 细化。 |
| C2 提示 | [循环捕获工具](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L295)后由[提示服务](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/system-prompt/src/index.ts#L696)按作用域取区块 | [ADR 0105](0105-system-prompt.md) 更新了来源管理。当时 `system-prompt` 提供无会话状态的 `SystemPrompt`。驱动传入当前入口、扩展与收尾规则，按本步工具快照组装，保持同优先级顺序、重名拒绝、版本与消息位置。 |
| C3 数据 | [持久化实现](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-data-persisted/src/index.ts#L35)统一创建和打开日志 | `session-data` 绑定一个 SQLite 日志及同目录的模型原件端口。修订、模型选择、输入和观察沿用同一日志。保持事务、权限及原件校验。 |
| C4 投影 | [注册派生状态](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-projection/src/index.ts#L315)和[取得读取器](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-projection/src/index.ts#L451) | `session-projection` 从同一日志装配观察帧、任务结果与生命周期读取，复用游标、附件及 Todo 解析。保留读取授权、等待后复核和退出释放。模型选择和收件箱继续由既有事务写入，不另存投影。 |
| C5 会话 | [准备和进入会话](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/session-store/src/index.ts#L656)后交给活动实例 | 此处记录当时的分工，现行装配见 [ADR 0104](0104-session-store.md)。当时 `session-store` 提供 `SessionDrive`，发现就绪工作，在原有写锁内读取尾轮和队首，交给 `Agents` 校验绑定并恢复。它依赖 `agent-loop` 注册工厂后提供的收件箱，复用附件复核。followup、steer 和 inject 的投递语义归循环，活跃 Agent 仍由 `agent` 登记。 |

跨插件只传服务及绑定，禁止在构造时反查容器。五项均随宿主安装，显式选择时去重，预设无新增授权。保留现有 SQLite 写锁、请求协议与同步扩展，避免再引入动态服务注册、通用事件重放引擎或第二份活跃会话表。代价是增加显式依赖及组件间跳转。直接删除旧工厂、别名和重复选择分支，无兼容入口或数据迁移。

## 验证与撤回

C1 至 C5 复用[仓库查询轨迹](../../.tmp/plugin-boundaries-1215/live/)检查排队重启、模型修订、补充领取、成员撤权和双仓交付。按首条用户任务、授权工具和实际查询确定仓库归属，避免把自由文本中的偶然标识当成越权。出现请求漂移、跨主体投影、错误绑定、停机后派发或恢复顺序改变时，停止对应切换。

## 实施与核对结果

2026-12-17 工作树已接入[内置声明](../../src/personal_agent/plugins/catalog.py)。[代码地图](../architecture/code-map.md#受信任模块装配)维护入口与调用关系。[本轮差异](../../.tmp/core-plugins-1217/target.patch)覆盖 17 个 Python 文件，增加 480 行，删除 303 行，含分层门禁。收件箱从会话推进器移出，投影、日志和模型分别有独立装配入口。新增代码主要用于显式端口、驱动作用域和生命周期。

| 项目 | 结果与证据 |
| --- | --- |
| C1–C5 依赖 | 同命令在 `agent_loop.py`、`providers.py`、`runtime.py` 分别找到 3、4、4 个构造点，目标均为 0。模型、数据和投影插件分别有 4、2、3 个，提示服务与推进器由容器直接构造。决策器的目录和客户端访问从 6 处降至 0。[分层脚本](../../scripts/check_layers.py)的模块规则在快照报告 7 条禁止依赖，目标 0 条。 |
| C1–C5 装配 | [四组宿主](../../.tmp/core-plugins-1217/host-deployment.log)覆盖默认、空、反序显式核心插件和私有工具部署，私有工具直接调用被拒绝。默认 26 个预设插件及 8 个核心插件，空预设与仅选核心的部署均为 8 项。 |
| C1、C2、C5 重启 | [基线](../../.tmp/core-plugins-1217/verify-baseline.log)与[目标](../../.tmp/core-plugins-1217/verify-target.log)各两条首请求，每条 5,234 字节，对应内容完全一致。顺序为 system、user，工具为 `tool_start_agent`、`tool_send_to_agent`。本地 HTTP 400 触发失败清理，其他主体收不到事件，工厂关闭后拒绝取用。[另两条输入回放](../../.tmp/core-plugins-1217/inbox-delivery.log)均在原轮第 1 步各领取一次补充和被动事实，无串用，拒绝保留来源。 |
| C1、C3、C4 会话事实 | [重启和观察](../../.tmp/core-plugins-1217/sessions-final.log)覆盖两个会话。模型选择修订从 0 变成 1 并跨重启保留，拒绝旧修订、未部署模型和子会话选择入口。观察首屏与历史一致，变更游标在拒绝后不再前进。生命周期读取共 10 条事件，重复轮询不重发，退出后拒绝读取。 |
| C1、C2 子权限 | [普通角色](../../.tmp/core-plugins-1217/projection.json)与[动态角色](../../.tmp/core-plugins-1217/dynamic-projection.json)各捕获 3 次，分别匹配 131 和 2 项 MCP 工具。每次只解码一次父轮。父任务关闭后拒绝准入、派发、模型发送和再次投影。 |
| C1–C5 真实 Web | [两例结果与回执核对](../../.tmp/core-plugins-1217/verified/checked.json)通过。MiniMax-M3.1-Flash 每例主轮 4 次、子轮 2 次，合计 12 次请求。主轮首请求消息与前次工具插件验证一致，所有工具声明按角色匹配。东仓 A0 返回 731，西仓 A1 返回 286，均只调用一次对应库存工具。四预设清单保持，未发现其他仓库授权或私有标记，资源逆序关闭。 |

上述定向验证使用隔离数据库及本地库存工具。没有覆盖真实服务方超窗、长时重试、并发故障或完整公开数据集发布评测。
