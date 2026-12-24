# ADR 0118　会话提交格式与业务事务

2026-12-24 更新。默认持久化见下节，2026-12-23 的 SQLite 协调记录仅作历史证据。

2026-12-18。更新 [ADR 0110](0110-session-events.md) 的记录和后端契约。采用新的内部格式，只支持新建库。Web 接口、模型输入、权限和执行恢复依据保持不变。

## 2026-12-24　按会话追加 JSONL

### 问题与目标

MS-Eval 归档 `.tmp/ms-sandbox8-1224` 中，`canvas-grade-distribution-gform` 的 20 次子会话 Bash 在启动前耗尽时限。归档副本 [阶段测量](../../.tmp/ms-sandbox-lock-diagnosis/phase.txt) 显示一次共享额度核算重复解码 10 份轨迹，8 个线程进入同一数据库写队列的等待中位数为 2.65 秒。该证据能定位重复读取和无关写入排队，无法归因全部超时。

### 架构与取舍

采用 DeepSeek Harness `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b` 的 `packages/bundle/base/cordis.patch.yml:142` 默认选择、`session-data-persisted/src/data.ts:53` 的内存日志与增量追加、`session-persistence-jsonl/src/format.ts:270` 的独立目录及 `index.ts:1120` 的会话租约。保留本工程已验证的领域事务和回执语义。缓存数据库查询仍有全库写锁，分库则额外维护建表、连接与跨库查询。只采用指定参考，不引入另一套后端或迁移协议。

| 需求 | 决定、边界与反例 | 验收 |
| --- | --- | --- |
| J1 不同会话可独立提交 | `session-store` 管理活跃会话，`session-data` 声明目标作用域。默认插件 `session-persistence-jsonl` 在 `conversation_journal/sessions/<作用域摘要>/events.jsonl` 按会话加锁。一行提交该事务的修订增量、投递等事实和可选公开批次。落盘后发布快照，再通知。移除全库队列和 SQLite 事实库 | 暂停父会话普通提交时，8 个子会话都能提交自己的真实修订。同会话竞争不得双写。同一批的公开序号、消息和任务位置保持一致 |
| J2 共享已验证的内存会话 | 同一部署通过一个读取服务共享各会话的已提交视图。首次读取从日志恢复，后续只消费新增完整行，未变的最新轮次直接复用。历史按指定版本恢复，已交付前驱版本保持冻结。投影、任务、评测仅从该日志读取 | 对原题 9 个会话的真实历史回放一次，核对热读的 8 个子会话本地额度与各自原始记录独立求和一致，热读无重复轨迹解码。重开、跨实例追加、任务查询、坏行拒绝和未完成尾行恢复分别核对 |
| J3 保持共享事实约束 | 同一会话的命令、回执和用户输入继续走原事务。跨会话只协调消息投递、创建请求和工作区路径等实际冲突。按 [ADR 0100](0100-child-activation.md) 删除父子用量合并。命令绑定、派发重验父任务及激活授权，只向本会话提交。拒绝跨身份提交、重复修订、损坏与间断，崩溃恢复不重放工具 | 用归档原事实检查冲突、失败时不发布半笔和两个子会话均可在父事务未结束时登记命令，各自扣减且父会话用量不变。应用装配使用隔离数据目录，沿用 Web 入口及原评分，不调整模型或超时 |

先迁移作用域与文件插件，再切换配置、检查和归档读取者。旧会话文件不读、不迁移、不删除。按本地真实阶段回放、正式应用预检、分层、导入及文档检查验收。局部证据不替代公开题真实交付。发现权限失守、回执丢失或恢复不一致时，停止对应准入并复审。成本限于本机隔离回放与预检，不新增模型调用。

### 实现与验证

[业务事务](../../src/personal_agent/plugins/core/session_data/transactions.py)决定能否写入。[持久会话运行时](../../src/personal_agent/plugins/core/session_data/persisted/persistence.py)通过[日志契约](../../src/personal_agent/plugins/core/session_data/persisted/logs.py)读取已提交视图，收集本次变化。默认[插件工厂](../../src/personal_agent/plugins/session/session_persistence_jsonl/plugin.py)装配[文件日志](../../src/personal_agent/plugins/session/session_persistence_jsonl/infra/log.py)、投影缓存和模型原件。原有数据库插件与整树用量查询已删除。该版本使用本机文件锁，完整日志仍占用磁盘，已打开的视图在部署实例中保留。跨会话枚举需要扫描目录。未验证大规模长期运行的内存和重启代价。

- J1 与 J2 使用 `canvas-grade-distribution-gform` 归档。对照 [1,063 个修订构成的前缀](../../.tmp/dsh-jsonl-20261224/replayr4.log)，父事务开放期间 8 个子会话全部提交，三个读取实例一致，221 个公开批次与归档相同，任务查询返回 3 项。另通过 [SessionData.put](../../.tmp/dsh-jsonl-20261224/runtimefull3.log) 回放 719 个子轮修订并验证重开。两组样本有重叠。对 [9 个会话的热读](../../.tmp/dsh-jsonl-20261224/hotr4.log) 统计最新修订、冻结历史与执行时间核算，轨迹恢复和反序列化均为 0 次。冷启动恢复 9 个轮次头。
- J3 在同一前缀回放两条真实命令绑定的修订，各子会话增加 60 秒预留，父会话仍为 21.88 秒。相同会话只有一个驱动取得写入权，过期修订和错误作用域被拒。残缺尾行在下次追加前清除，完整坏行报错。[原沙箱授权下的资源策略回放](../../.tmp/dsh-jsonl-20261224/linux.log)中，关闭累计限制与启用 800 万 token、160 步时，9 个会话均通过步骤准入。单独收紧至 20 万 token 或 8 步时，均只拦截 1 个会话。移除授权或到期后均拒绝派发。
- [无预算插件](../../.tmp/dsh-jsonl-20261224/preflight/report.json)与[启用插件](../../.tmp/dsh-jsonl-20261224/preflight-on/report.json)各一次 MS-Eval Web 预检通过。未调用模型、未真实重跑命令或评分。阶段回放使用隔离目录，归档读取脚本不参与生产装配。

## 2026-12-18　原设计与历史验收

在 `9598e71f` 的 后端装配（当时的 `session_persistence_sqlite/plugin.py`） 中，存储插件提供 11 个字段，替换数据库还需要重写输入、规划、步骤和私有追加服务。在 `src/personal_agent/infra/storage` 检索下列规则有 14 行。观察和任务索引用 SQL 直接解释事件数组，改格式会影响多条读路径。

```powershell
rg -n 'choose_plan_mode|plan_at_step|initial_plan\(|\.reserve_main_step\(|ensure_steering_open\(|check_steering_commit\(|validate_revision\(|check_followup_claim\(|\.check_final\(' src/personal_agent/infra/storage
```

依据[核心插件对照](../architecture/dsh/core-plugins.md)，复核本地 DeepSeek Harness `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。

- [基础预设](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L142)选择 JSONL。[持久化服务](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-persistence/src/index.ts#L164)按访问方式打开句柄。[数据服务](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-data-persisted/src/index.ts#L66)负责验证和中断补尾，只读路径只在内存补齐。本工程采用相同的职责划分，保留现有轮次修订、队列和回执的原子事务。中断后按既有回执恢复，禁止推测外部执行结果。
- [会话追加](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-store/src/index.ts#L131)限制插件私有事件，数据层保存已验证的有序批次。本工程已有按提交序号分页与索引，保留该粒度。引入批次版本与私有载荷版本，防止新旧结构被误读。单纯移动工厂无法消除后端对业务策略的依赖。只存事件再全量重建执行状态会引入第二套恢复规则。

## 需求、实施与验收

| 需求 | 责任与删除项 | 验收条件 |
| --- | --- | --- |
| S1　按同一契约追加和读取 | `session-data` 负责单会话批次、顺序、版本和可忽略性。删除独立私有写后端和索引对事件 JSON 的解析。核心变更必须识别，私有记录仅在缺少声明且明确可忽略时跳过。索引按原始位置解析。私有事实不得授权、恢复命令或进入 Web | 用真实库存会话和回执验证同位置竞争、私有记录卸载与重装、越权、未知版本与损坏拒绝。失败时无新提交和通知 |
| S2　替换后端可复用业务事务 | 存储插件提供事务内的类型化事实操作、只读查询、锁、索引及原件。先迁移轮次和后台交付，再迁移输入、规划、模型选择和步骤，删除对应 SQLite 业务服务。领域规则复用原实现，存储端只在成功提交后通知 | 上述检索降到零。用真实请求阶段回放输入、重启、限流恢复、计划审阅和工具往返，比较模型请求、提交序号及类型与任务位置。触发事务内写失败，核对修订和事件一起回滚 |
| S3　验证装配与可见结果 | 将新事务服务接入原部署，保持只读连接、投影、任务查询和后端选择。更新源码地图和分层检查 | 从正式 Web 入口用库存插件分别查询东仓 A0 和西仓 A1，核对 731、286、预设隔离和实际查询次数。分层、导入、文档与差异检查通过 |

本轮只收敛会话主写链和事件格式。目标、沙箱等专用存储和投影注册继续按原契约提供。若相同输入产生不同恢复请求、越权、丢失记录或半提交，撤回受影响的设计并复审。

## 实施结果与使用边界

[部署入口](../../src/personal_agent/plugins/core/session_data/plugin.py)从 `SessionBackend.storage` 取得[存储契约](../../src/personal_agent/plugins/core/session_data/storage.py)。[轮次事务](../../src/personal_agent/plugins/core/session_data/transactions.py)对外提供 `TurnJournal`。写入必须经过该事务或对应的[输入](../../src/personal_agent/plugins/core/session_data/inputs.py)、[步骤](../../src/personal_agent/plugins/core/session_data/steps.py)与[私有记录](../../src/personal_agent/plugins/core/session_data/records.py)服务。后端实现只在提交成功后更新修订缓存和发出通知。SQLite 事实操作（当时的 `session_persistence_sqlite/infra/facts.py`）的生命周期限于一次事务。

[提交格式](../../src/personal_agent/plugins/core/session_data/commits.py)是版本为 1 的非空批次。核心事件类型未知、批次版本不匹配或已安装插件的记录版本不匹配时，解码失败。插件通过 `PluginRecord.version` 声明正整数版本，默认值为 1。版本随声明进入投影缓存身份。私有记录按[原有命名与授权规则](0110-session-events.md#插件接入)追加，预期位置和会话存在性在写事务内检查。Web 读取 `SessionCommit.public_items`，只有私有记录的提交也保留序号。任务和轮次索引以存储批次的原始下标取值。

存储后端的装配字段从 11 个减到 7 个。上述检索从 14 行降至 0 行。生产代码和分层检查共改动 25 个文件，增加 1458 行、删除 952 行。净增 506 行，主要用于显式存储契约、SQLite 事实操作和提交校验。事务契约仍需支持轮次、输入、步骤和上下文的专用操作，未验证其他数据库。

| 判据 | 本地证据和结论 |
| --- | --- |
| S1 | [记录回放](../../.tmp/session-facts-1218/records-final.log)使用真实东仓回执。两个写者竞争同一序号，一次成功、一次冲突，只发出一次通知。卸载、重装、越权、过期句柄以及 8 组批次或记录损坏检查通过 |
| S2 | [改前与最终对照](../../.tmp/session-facts-1218/check_pairs.py)覆盖会话、限流重启、计划审阅和工具往返。13 对模型请求逐字节一致。58 次提交按主体、会话、序号、事件类型、修订、状态、接续步骤及原因核对一致。18 个任务条目的索引位置一致。未对随机身份和所有载荷做全量比较 |
| S2 | [计划审阅故障回放](../../.tmp/session-facts-1218/rollback-final.log)在副本的事件插入点中止事务。轮次、索引和事件一起回滚，订阅无通知。移除故障并重复同一决定，只增加一次修订与一次提交。[会话副本](../../.tmp/session-facts-1218/fields-final.log)验证规划、目标、沙箱、上下文、输入重放与撤回，两个任务各 5 条分页和整页结果一致 |
| S3 | [真实 Web 回执](../../.tmp/session-facts-1218/web/receipt-audit.json)覆盖 MiniMax-M3.1-Flash 的 12 次请求。东仓 A0 为 731，西仓 A1 为 286，各执行一次库存查询，四个预设的工具隔离符合预期。真实运行后调整了端口命名、缓存归属与读取实现，最终代码由上述离线回放复核。未执行公开数据集发布评测 |

从仓库根使用本地 `.venv` 的 Python 运行 `.tmp/session-facts-1218/check_pairs.py final` 可复核对照。回放材料只在本地保留。工程检查使用 `scripts/check_layers.py`、`-m ruff check --select F401,F811,F821 src scripts`、`scripts/check_dev_spec.py` 和 `git diff --check`。

## 2026-12-23　SQLite 写入协调（已退役）

MS-Eval 的 `canvas-grade-equity-excel-word-gcal` 在同一库记录 7 个轮次、1585 条修订。归档 `.tmp/ms-pa-early11-1222/remaining/canvas-grade-equity-excel-word-gcal` 内的 Web 日志第 583、1223、1433、1559 行附近有 4 次子会话在 `BEGIN IMMEDIATE` 失败。会话和运行租约保护各自的业务身份，无法阻止其他会话同时向同一文件申请写锁。日志无法确定当时的持锁者。主任务的历史额度终止另计。

### 决策与边界

参考 DSH 的 [SQLite 插件装配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-persistence-sqlite/src/index.ts)、[会话租约](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-persistence-sqlite/src/persistence.ts#L104) 和 [提交队列](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-persistence-sqlite/src/sqlite.ts#L1228)。其标准预设选择 JSONL。SQLite 实现按序排出追加批次，使用保存点隔离失败，提交后返回结果。本工程的同步事务还要读取最新修订、核对条件并写入索引，因此按整个事务排队，保留调用线程和单次提交边界。禁止重放事务体。只调大 SQLite 等待时间仍会让短写因前面的连续写入而超时。

- `session-data` 继续拥有业务事务与会话租约契约。将分散的 SQLite 实现和装配移至 session-persistence-sqlite（当时的 `session_persistence_sqlite/plugin.py`）。删除旧工厂路径、裸写连接和目标存储的独立建表入口。只读评测通过插件的读取模块访问归档。
- 数据库模块（当时的 `session_persistence_sqlite/infra/database.py`） 按规范化文件路径协调进程内的所有实例。初始化和业务写入排同一条先进先出队列，轮到后打开连接。持锁区间覆盖事务直至提交或回滚、关闭连接。相同线程嵌套写入立即失败。队列无持久状态，实例消失后可回收。不同库和只读快照独立。其他进程仍由 SQLite 仲裁，等待 5 秒后如实报告冲突。
- 修订、事件、消息与任务索引一起提交，释放写入权后才通知订阅者。投影缓存另用独立文件。保留现有数据格式，不提供旧接口和迁移。新增成本为每个活跃库一个队列和每次写入的排队时间，不增加工作线程或第二份事实。

### S4　写入竞争验收

将上述归档以只读方式挂载，在临时副本上对照改前、改后 7 个轮次的末条修订。让一个真实写事务暂停超过 5 秒，其余 6 个从两个实例竞争，验证旧实现能复现锁失败。新实现须全部提交且重读一致，暂停期间读快照与异库写入可完成。另在副本中验证写失败不发布且后续写可继续、同线程重入失败、外部占锁有界失败并可恢复。若丢失修订、提前通知、重放副作用或阻塞独立库，撤回协调实现并复审。此次只验证存储边界，不推断原题得分。

### S4　实测与限制

归档库 SHA-256 为 `0c06830493e86bdba140c5fdaee5bdd58b9a708c9ec47af44bd900642a875c8d`。使用 MS-Eval 原生镜像、禁网和临时数据目录。每次从相同副本移除 7 条末修订和最后一批会话变更，经实际存储事务回填。主事务在写入后暂停 6.2 秒，子会话从两个实例同时提交。比较每条末修订的解码结果、最后批次、索引数量及通知。改后先回放一次，收敛只读入口后通过正式插件工厂复核一次。按改前工厂和相关适配器的工作树统计，18 个 Python 文件共 2407 行。插件包现有 22 个文件共 2515 行，增加数据库协调和提交模块及两个包入口，净增 108 行。

| 检查项 | 结果 |
| --- | --- |
| [改前](../../.tmp/sqlite-writers-20261223/baseline.log) | 主会话提交，6 个子会话均在约 5 秒后报 `database is locked` |
| [最终回放](../../.tmp/sqlite-writers-20261223/final.log) | 7 个事务全部提交，7 条末修订与原文解码一致。恢复 1585 条修订、146 批变更、4 条消息索引和 17 条任务索引。任务读取返回 17 条，游标跨实例可读。完整性与外键检查通过 |
| 事务与隔离 | 重复修订导致整笔回滚，无通知。成功提交最后一批后仅通知一次，回调可重新取得写事务并读到序号 146。主事务暂停时同库读和异库写均完成。嵌套写入立即拒绝。另一个独立连接持锁时约 5 秒后返回 `SQLITE_BUSY`，释放后可写 |
| 装配 | [MS-Eval 预检](../../.tmp/sqlite-writers-20261223/verified-preflight/report.json)使用 `--agent personal --cohort remaining --case canvas-grade-equity-excel-word-gcal --no-budget --preflight-only`。[Web 健康和能力清单接口](../../.tmp/sqlite-writers-20261223/verified-preflight/canvas-grade-equity-excel-word-gcal/web.log)返回 200。未重新请求模型或计分 |

[回放脚本](../../.tmp/sqlite-writers-20261223/final.py)和日志保留在本机。受控暂停验证相同文件上的写入竞争，不还原历史持锁者或原始调度。排队不会缩短事务本身的耗时。其他进程长期占锁、独立团队任务库和 Bash 作业库不在此次进程内协调范围内。
