# ADR 0110　会话记录扩展和存储插件

2026-12-18。[ADR 0118](0118-session-transactions.md) 已调整批次版本、追加入口和后端契约。本文保留最初决定及其验证范围。调整 [ADR 0103](0103-session-data.md) 的部署契约和[投影输入](0102-session-projections.md)。内部协议破坏式替换，不迁移旧数据。Web 观察字段、主子会话权限、模型输入和执行恢复规则保持原样。

## 依据和范围

在 1701b38d 加[改前工作树](../../.tmp/events-1218/before/personal_agent/)的 `src/personal_agent` 中，`rg -o PersistedSessions orchestration/session_data.py` 命中 12 次。后端选择分散在各端口的工厂中。`rg -n 'TypeAdapter\(.*Change' infra/storage` 显示观察和任务读取分别解释同一批记录。观察响应直接透出提交内所有条目。将插件类型加到公共联合会使 Web 接口跟随私有载荷变化，也无法在卸载后按原游标读取。

本轮目标是让受信插件能在已存在的主会话中保存可忽略的辅助事实，重启后可按提交顺序投影。核心事件、执行回执和权限判断仍由原有领域事务负责。保留现有四个投影和轮次修订机制。历史分叉和新增投影属于后续独立需求。

## 固定源码和取舍

以本地 DeepSeek Harness `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b` 为准。

- [数据服务](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-data-persisted/src/index.ts#L35)通过 `sessionPersistence` 创建和打开，[基础配置](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L142)选择 JSONL。personalAgent 用 `Profile.session_persistence` 选择一个部署插件，默认 `session-persistence-jsonl`。缺失或重复时拒绝启动。本工程需要重启恢复，禁止隐式退回内存。
- [插件记录](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-store/src/index.ts#L139)要求命名空间、可忽略标记和无损快照，上游只允许实验插件写入。[实际调用](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/experimental/worktree/src/index.ts#L423)记录工作树事实。[投影注册](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-projection/src/index.ts#L439)交由数据服务管理。此处只向受信宿主扩展开放声明和写入，既有投影读取器消费已解码的提交。
- [提交](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-store/src/index.ts#L481)先追加再发布。复用本工程单会话事务、连续序号、提交后通知和独立只读连接。追加不重放业务操作，不触发模型或工具。

## 决定与防护

1. `session-data` 按部署收集 `Plugin.session_records`，校验 `plugin:插件名/记录名` 与安装来源、类型和唯一性。声明使用冻结、拒绝额外字段的 `PluginRecord` 子类。统一编解码器按已注册的精确类型验证写入，已知记录损坏或未知必需事件拒绝读取。缺少插件时仅跳过合法且明确可忽略的记录，保留原始日志和提交序号。公开事件仍用封闭的类型集合，私有记录不进入 Web、消息或任务索引。
2. `SessionRecords` 只向部署服务提供。追加时核对主体、已有会话、预期序号和记录声明。写入复用事务追加口，失败回滚，不发布通知。关闭后拒绝使用。投影可以通过注册类型读取辅助事实，不得据此授权、恢复执行或认定完成。
3. `SessionBackend` 汇集同一后端创建的窄端口。会话插件负责发布端口，后端独占日志、路径和模型原件装配。Goal 继续延迟初始化。替换后端时由新插件保证同一事务、读写隔离、游标和关闭契约。单独搬迁 SQLite 工厂仍会让新后端依赖原有实现类型，故采用显式端口组合。没有第二套可写日志。

## 验收计划

使用本地双仓真实轨迹回放排队和重启、模型修订、限流恢复、规划、沙箱与目标，核对原请求字节、提交序号和观察结果。用实际会话验证扩展注册、冲突拒绝、追加后重开、卸载重装、损坏拒绝、越权和失效句柄。正式 Web 入口使用验证用库存插件和 MiniMax-M3.1-Flash，要求东仓 A0 为 731、西仓 A1 为 286，各查询一次，预设和工具隔离。复核后端选择、分层、导入、文档和差异。出现越权、私有数据外泄、重复提交或恢复偏差时撤回相应调整并复审。

## 插件接入

[记录模型与追加服务](../../src/personal_agent/plugins/core/session_data/records.py)归会话数据层。受信宿主插件用 `Plugin.session_records` 声明记录类型。名称以 `plugin:` 开头，第一段与安装名一致，斜线分隔的各段以小写字母或数字起始，后续可含点、下划线或短横线。以下为 `receipt-probe` 的声明示意。

```python
class Lookup(PluginRecord):
    kind = "plugin:receipt-probe/lookup"
    version = 1
    sku: str
    quantity: int
    delivery_id: str
```

在原有插件声明中指定 `session_records=(Lookup,)`，由 `host_services` 的工厂注入 `SessionRecords`。先从 [ProjectionRegistry.reader](../../src/personal_agent/plugins/session/session_projection/registry.py) 读取指定主体和会话的快照，再调用 `records.append(principal, session_id, lookup, expected_seq=snapshot.through)`。写入成功返回提交序号。冲突时重新读取并检查该事实是否仍需追加，不能盲目重发。投影按 `isinstance(item, Lookup)` 消费。受信插件共享进程，注册来源校验不提供进程级隔离。

[后端插件](../../src/personal_agent/plugins/session/session_persistence_jsonl/plugin.py)只提供部署服务，由一个工厂返回 [SessionBackend](../../src/personal_agent/plugins/core/session_data/plugin.py)。后端使用 [CommitCodec](../../src/personal_agent/plugins/core/session_data/commits.py) 读写同一有序提交。[私有追加服务](../../src/personal_agent/plugins/core/session_data/records.py)在[存储事务](../../src/personal_agent/plugins/core/session_data/storage.py)内检查会话存在性和提交位置。观察端口不发布写方法。会话日志和文件原件归后端管理。需要释放资源的工厂通过生成器在部署关闭时回收。

## 验收结果

[本轮源码差异](../../.tmp/events-1218/production.patch)涉及 13 个生产文件，增加 308 行、删除 63 行，净增 245 行。新增成本主要是类型化记录、独立写入口、内外视图隔离和后端端口声明。上述两项检索分别从 12、2 个命中降到 0。默认部署的八个核心插件和 26 个预设插件不变，新增一个独立存储插件。

| 检查 | 结果和范围 |
| --- | --- |
| [会话](../../.tmp/events-1218/sessions.py)、[领域变更](../../.tmp/events-1218/fields.py)和[重试](../../.tmp/events-1218/retry.py) | 改前和改后三组回放共 6 对模型请求逐字节一致，107 次提交的主体、会话、序号和事件类型一致，28 个任务索引位置一致。覆盖并发写锁、提交游标、重启、规划、沙箱、目标、输入冲突与限流恢复。只对照确定性字段，未要求随机身份相同。 |
| [扩展回放](../../.tmp/events-1218/records.py)及[记录](../../.tmp/events-1218/records-final.log) | 使用本轮真实 Web 数据副本和东仓回执。两个写者从同一位置竞争，一次成功、一次冲突，只收到一次提交后通知。卸载时仍能越过私有提交读取后续模型选择，重装后恢复原记录。拒绝重复声明、伪造来源、跨主体、子会话、过期句柄、错误类型及未知必需事件。仅在副本中注入损坏。 |
| [替代部署入口](../../.tmp/events-1218/receipt_probe.py) | 通过真实插件入口加载，切换到隔离路径，8 次开启和释放配对。替代工厂复用 SQLite，验证了装配与生命周期，未验证其他数据库的事务等价性。 |
| [Web 结果](../../.tmp/events-1218/web/checked.json)和[工具回执](../../.tmp/events-1218/web/receipt-audit.json) | 两个会话共 12 次模型请求。东仓 A0 返回 731、西仓 A1 返回 286，两个角色各查询一次。四个角色的工具声明与系统提示和改前一致。西仓答复还推断其他仓库没有记录，超出单仓查询证据。只确认目标仓库、数量和隔离判据。 |

在仓库根使用以下命令复核。前三条需要本机忽略目录中的回放材料。未运行发布数据集。

```powershell
.\.venv\Scripts\python.exe .tmp/events-1218/audit.py web
.\.venv\Scripts\python.exe .tmp/events-1218/receipts.py web
.\.venv\Scripts\python.exe .tmp/events-1218/compare.py
.\.venv\Scripts\python.exe scripts/check_layers.py
.\.venv\Scripts\python.exe -m ruff check --select F401,F811,F821 src scripts
.\.venv\Scripts\python.exe scripts/check_dev_spec.py
git -c core.safecrlf=false diff --check
```
