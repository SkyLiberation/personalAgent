# ADR 0103　会话修订服务与存储后端分离

2026-12-18 接受设计。部署插件和提交扩展由 [ADR 0110](0110-session-events.md) 调整。业务事务和存储契约见 [ADR 0118](0118-session-transactions.md)。调整 [ADR 0099](0099-session-services.md) 的数据边界，沿用 [ADR 0102](0102-session-projections.md) 的投影协议。内部破坏式重构，维持 Web、模型输入、权限、事务和恢复语义，不提供迁移或兼容层。

## 证据与目标

在 1701b38d 加[改前工作树](../../.tmp/data-1218/before/personal_agent/) 中，按 Python AST 统计类体中名称不以下划线开头的方法，SessionData 声明 37 个公开方法、22 个抽象方法，还继承 DeferredConversationJournal 的 21 个公开方法。SQLite 实现继承整个业务类，应用层声明规划、收件箱和模型接口，存储类同时决定哪些计划可以生效。改一个领域的规则需要同时查阅 601 行的 journal.py 和 760 行的 sqlite_conversation_journal.py。仅在装配时声明多个类型别名仍会把同一个宽接口传给消费者。

### 采用依据

核对本地 DSH [9e7a095561](https://github.com/deepseek-ai/deepseek-harness/commit/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b)。[基础配置](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L142)分别装配物理日志和数据服务。[循环](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L588)通过数据服务打开可写句柄，再交给活跃会话。[数据契约](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-data/src/data.ts#L177)区分只读历史和写入。[持久化实现](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-data-persisted/src/index.ts#L66)从[后端](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-persistence/src/index.ts#L164)读取，按访问模式修复并校验日志，失败释放句柄。[会话提交](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-store/src/index.ts#L481)调用数据追加后才发布。

本工程复用服务与后端的组合关系，保留 SQLite 修订和独立只读快照。恢复继续依据持久化的原始执行与等待事实，不合成成功回执。派生状态统一通过现有投影插件读取。没有其他介质或分叉消费者，不增加第二后端、第二注册表或导入旧日志的路径。

## 决定与验收

| 项目 | 决定和防护 | 验收 |
| --- | --- | --- |
| D1 修订 | 应用层 SessionData 组合持久化端口，仅提供历史和修订操作。后台工作及用户交互按各自服务使用同一轮次事务。修订校验仍在落库时对事务内前值执行。 | SessionData 不继承后台业务，不声明规划、收件箱、审批等方法。物理实现不再继承应用服务。 |
| D2 领域 | 输入、计划、模型和恢复按用途注入。规划选择规则与数据库读写分开。保持原有读取、锁顺序和事务范围，尤其是新轮领取、模型步骤预留、原子写入修订和事件。 | 真实历史副本的计划、沙箱和 Goal 更新，在增量和快照中一致。两条排队请求重启后与基线逐字节相同。 |
| D3 装配 | 宿主只在存储装配边界选择 SQLite。只读操作使用读取器，投影仅消费已提交事件。 | 两个真实 Web 会话的逐游标帧、生命周期事件和历史摘要与基线一致。不同主体、失效修订、竞争写入和失败释放按原判据验证。 |

先保存改前目录，使用[现有双仓轨迹](../../.tmp/session-1218/recall/product-data/conversation_journal/)和[排队输入](../../.tmp/plugin-boundaries-1215/live/)分别执行改前和目标离线回放。故意在本地返回 HTTP 400，只检查模型请求与失败路径。追加同轨迹的规划和注入对照，在两个主预设启用 `plan-mode` 和 `exit_plan_mode`。以排队输入、规划选择和库存回执原文重启，要求规划生效、注入仅在首步绑定，模型请求与同配置改前一致。补充真实 Web 双仓委派，沿用库存回执、预设隔离和资源释放判据。运行层级、导入、文档与差异检查。若产生重复领取、跨主体读取、消息或事务变化，先定位最早偏差并修正，无法保持契约则撤回对应拆分。无吞吐或模型表现收益主张。


## 实施结果

以下命令从仓库根用 `.venv/Scripts/python.exe` 执行。脚本、工作树快照和运行产物保存在[本地验证目录](../../.tmp/data-1218/)，脚本名相对于该目录。改前进程优先加载 `before/personal_agent`，改后进程加载 `src/personal_agent`。没有修改历史库。

- D1　按类体统计，`SessionData` 公开方法从 37 个降到 9 个，另移除继承的 21 个公开方法。22 个抽象方法含 1 个私有方法，现为零。`journal.py` 从 601 行降到 311 行，SQLite 主文件从 760 行降到 398 行。对改前目录做逐文件文本对照，生产源码 36 个文件增加 1,402 行，删除 1,150 行，净增 252 行。增加的代码用于显式端口、事务协作和依赖装配，新增 5 个模块。宿主仍只有一个 SQLite 绑定位置，层级检查覆盖新增适配器。
- D2　`sessions.py reference` 和 `sessions.py final` 比较两个排队输入。重启后各 5,234 字节的请求与各自基线相同。竞争写入被拒绝，读取仍可用，失败后可再次进入。失效的模型选择修订、不同主体与已关闭的读者均按预期处理。本地接收端返回的 HTTP 400 用于结束请求，未调用模型。
- D2　`fields.py fields-old` 和 `fields.py commands` 使用历史副本。规划、沙箱、Goal 暂停的增量和快照一致，序号由 34 增至 38。历史预设与回放配置不同，正式入口拒绝修改并保持游标。规划的存储对照使用各版本内部写入端口，另验证取消、注入重放、同标识内容冲突、关闭轮次和跨会话拒绝。
- D2　`combined.py with-plan-before` 和 `combined.py with-plan-after` 各执行两条启用规划的重启输入。首轮沿用普通模式的预设名断言，因规划模式隐去委派工具而中止。核对两侧请求后，按规划可用工具、仓库、商品和事件检查隔离。两仓的规划均生效，注入各绑定在第 1 步，工具仅有 `exit_plan_mode`。两份 4,913 字节的请求与各自改前请求逐字节一致。
- D3　`replay.py original` 和 `replay.py frames` 回放两个会话。2 份快照、70 个游标位置和 54 个生命周期事件的摘要全部一致，读取前后库摘要相同。
- D3　旧脚本对照的清单早于 [ADR 0101](0101-agent-context.md)，在发送模型请求前因两处 history 插件的 `parent_services` 标志不同而中止。用 `baseline.py inventory-before` 从本次改前源码重采后，四个预设完全一致。`current.py web` 和 `audit.py web` 经正式 Web 入口调用 MiniMax-M3.1-Flash 和评测库存工具。东仓 731、西仓 286，2/2 正确。共 12 次模型请求，两个子会话各查询一次，预设隔离、工具声明、回执和资源关闭均通过。[运行摘要](../../.tmp/data-1218/web/checked.json)

工程检查使用 `scripts/check_layers.py`、`-m ruff check --select F401,F811,F821 src scripts`、`scripts/check_dev_spec.py` 和 `git -c core.safecrlf=false diff --check`。本次为开发验证，未执行公开数据集发布评测，未覆盖所有审批、取消与故障组合。
