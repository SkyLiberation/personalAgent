# ADR 0091　由 agent-loop 插件提供本地执行循环

2026-12-17 接受设计。工具目录和批次装配随后移交 [tools 插件](0093-tools-plugin.md)，收件箱与会话推进的后续分工见 [ADR 0094](0094-core-runtime-plugins.md)。[ADR 0106](0106-agent-lifecycle.md) 将主驱动装配顺序、预设扩展的生命周期和激活入口交给 Agent 插件。[ADR 0107](0107-agent-loop.md) 调整了唤醒、步骤准入和请求准备的分工。以下保留本次决定。内部重构，部署清单新增一个固定插件。

## 问题与验收边界

在 `e48b149a` 加已有工作树改动的[改前源码](../../.tmp/agent-loop-1217/before/src/personal_agent/)及目标的 `src/personal_agent` 内执行以下检查。

```powershell
rg -n 'ConversationService\(|TurnLoop\(|SessionDrive\(|\.inject_context\(|def agent_factory' orchestration application
```

组合根分别构造两次会话服务，服务构造器组装循环，宿主另建会话推进器并直接写入上下文。更换驱动要同步改动三个模块。只增加一个插件名仍会留下这些构造点。目标是让主、子驱动共用一个工厂和循环装配入口，授权、工具可见性、实发请求、轮次状态及恢复顺序保持。没有兼容路径和旧数据迁移。

## 决定与整体复审

核对本地 DeepSeek Harness 提交 `5cbf6b8d614020bb10f4c1343b0f26c61a40767f` 的[基础装配](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L560)和下列调用链。

| 要求 | 源码依据与本工程取舍 |
| --- | --- |
| L1 单一工厂 | [注册表](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent/src/index.ts#L421)拒绝重复工厂，[循环插件](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L220)随作用域注册和撤销工厂。部署固定安装 `agent` 和 `agent-loop`。前者校验角色、恢复绑定和登记活跃驱动，后者建立主服务、绑定扩展后注册工厂。只在可用期间接受创建。组合根按预设注入工具、贡献及资源策略，插件无法访问容器。 |
| L2 主子共用驱动 | [子成员](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/subagent/subagent/src/manager.ts#L1046)也经注册表创建或恢复。[初始化](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L391)先恢复并挂载扩展，失败时清理。主预设按部署复用，子驱动在激活作用域内绑定[父轮共享规则](0100-child-activation.md)和检查点，按需特化角色。用上下文管理器直接限定子扩展存活期，删除只用于转交激活参数的 Dishka 请求作用域。子驱动没有主服务贡献和模型目录。 |
| L3 输入与推进 | [三种投递](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L177)和[领取](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/inbox.ts#L201)区分新轮、同轮和静默输入。循环在授权后处理 `followup`、`steer` 和受信任来源的 `inject`。前两者排队后通知宿主，后者等待下一次合格步骤。Journal 继续唯一持有队列和提交状态。目标、后台任务和线程的启停仍归宿主。 |
| L4 循环装配 | 对照[步前领取](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L286)、[模型步骤](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L423)与[工具执行](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L572)。插件建立模型调用、步骤结算、工具批次与交付之间的连接。会话服务校验输入、持有写锁并恢复现场，通过注入的运行入口推进。保留现有 `TurnLoop`、策略与事务边界。 |

注册前需先能解析依赖 `Agents` 的委派工具，故将注册表创建与发布工厂分开。先完成所有主预设绑定再发布，退出时先撤销，逐项逆序清理。子激活失败只释放自身资源。新增成本为预设依赖视图和一次工厂注册，避免每个会话另存驱动状态或复制收件箱。若引入重复工厂、改变权限或请求，停止切换并复查最早差异。

## 验收与装配复审

L1 至 L4 用[双仓输入](../../.tmp/plugin-boundaries-1215/live/checked.json)和[已核对的双仓配置](../../.tmp/agent-plugin-1217/verified/profile.json)核对重启首请求、错误清理、主子权限与单次查询。真实 Web 每仓一次，主轮上限 12 次调用，子激活上限 4 步。

首次目标回放在解析预设依赖时停止推进，尚未发出模型请求。[现场日志](../../.tmp/agent-loop-1217/verify-final.log)只到数据库就绪。Dishka 的 `Container.get` 在持有不可重入锁时执行工厂，工厂再次取同一容器会等待自身释放。改为由组合根显式收集各预设的 `LoopPreset`，只供宿主使用。先校验多预设装配图，再按原判据回放。禁止在循环工厂里动态解析容器。

双仓请求原本只覆盖 `followup`。L3 另在原轮提交同轮补充和带来源的事实，检查只由目标轮各领取一次，并拒绝保留来源。

## 实施状态

当时的[宿主声明](../../src/personal_agent/plugins/catalog.py)由[循环插件](../../src/personal_agent/plugins/core/agent_loop/plugin.py)向 [Agents](../../src/personal_agent/plugins/core/agent/plugin.py) 注册唯一工厂。[会话推进器](../../src/personal_agent/plugins/core/agent_loop/host/drive.py)曾由 `session-store` 装配。[ADR 0104](0104-session-store.md) 将推进器与投递统一交给循环。层级门禁限制会话入口直接依赖具体循环、模型决策、请求构造和批次执行。

| 检查 | 证据和结论 |
| --- | --- |
| L1、L4 装配 | 默认、空清单、显式声明两个宿主插件、双仓四预设的装配图均通过。默认部署安装 28 项，默认预设仍为 26 项。重复基线命令，三种对象各有一个构造点，全部位于循环插件。组合根的独立工厂和宿主直接注入路径均已删除。[工作树差异](../../.tmp/agent-loop-1217/target.patch)含 8 个生产文件和层级门禁，增加 344 行、删除 341 行。 |
| L1、L3、L4 重启与错误 | [离线回放](../../.tmp/agent-loop-1217/verify.py)各运行两条输入。[改前](../../.tmp/agent-loop-1217/verify-baseline.log)和[目标](../../.tmp/agent-loop-1217/verify-checked.log)的两份请求各 5,234 字节，逐份一致。HTTP 400 后均配对释放、未跨主体通知，关闭后拒绝解析。 |
| L3 同轮领取 | [附加回放](../../.tmp/agent-loop-1217/inbox.py)的[两例](../../.tmp/agent-loop-1217/inbox-delivery.log)均在第 1 步绑定原轮，补充与事实各出现一次，无另一仓的标记。团队保留来源被拒绝。按当时的 `SessionDrive.submit` 与 `bind_producer` 的调用点核对，只有用户输入排队时通知宿主。 |
| L1 至 L4 主子执行 | [真实 Web 入口](../../.tmp/agent-loop-1217/current.py)使用 MiniMax-M3.1-Flash 和隔离库存插件。[验收 2/2](../../.tmp/agent-loop-1217/verified/checked.json)，东仓 A0 为 731，西仓 A1 为 286。每组主服务 4 次请求，子驱动 2 次请求，本组成员各查询一次。[核对脚本](../../.tmp/agent-loop-1217/audit.py)检查了 12 份模型请求的工具范围和配置隔离，以及[逆序释放](../../.tmp/agent-loop-1217/verified/probe.log)。 |

从仓库根用 `.venv` 运行 `scripts/check_layers.py`、`-m ruff check --select F401,F811,F821 src scripts`、`scripts/check_dev_spec.py` 和受影响文档的 `check_links`。[本地校验清单](../../.tmp/agent-loop-1217/manifest.sha256)记录源码与证据。此次只验证定向工作树，未覆盖高并发、进程异常退出或远程成员恢复，不作为正式发布证据。
