# ADR 0102　按会话提交注册和重建投影

2026-12-18 接受设计。注册、订阅和缓存恢复由 [ADR 0111](0111-projection-recovery.md) 更新。更新 [ADR 0094](0094-core-runtime-plugins.md) C4 的装配边界，沿用 [ADR 0099](0099-session-services.md) 的只读存储和事务分工。变更宿主内部接口，保持 Web 帧、签名游标、生命周期输出和模型请求。无需数据迁移。

## 问题和取舍

改前为 1701b38d 加[工作树快照](../../.tmp/projection-1218/before/personal_agent/)。在改前快照的 personal_agent 目录下用 `rg -n 'isinstance\(item,|affects_lifecycle' infra/storage/sqlite_session_observation.py` 可见，增量帧从五类变更选择最新引用，生命周期按轮次和修订保留有事件的引用。两者都由 SQLite 适配器决定。额外的宿主插件要按多个提交派生状态，现有读取器只发布轮次事件，无法通过该入口获得输入排队等提交。[双仓追问库](../../.tmp/session-1218/recall/product-data/conversation_journal/)有 68 个会话提交，其中含 8 条输入变化。无已知丢失数据的产品故障。

在存储中继续增加分支会把新的派生规则绑到 SQL。仅靠单轮 TurnProjection 无法保留跨轮状态，它仍供评测使用。选用同一份已提交 SessionCommit，按注册的纯函数派生不同结果。保留全量 Web 快照的索引查询，避免每次重连重放全部历史。保留同一读事务中对精确修订和回执的物化，不将写入、审批、授权或模型选择改成依赖投影。

## 采用依据和机制

本地 DSH 固定在 [9e7a095561](https://github.com/deepseek-ai/deepseek-harness/commit/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b)。[基础装配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L182)加载会话投影。[循环](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L218)注册收件箱和模型选择，[Agent](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent/src/index.ts#L337)注册轮次边界。[注册表](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-projection/src/index.ts#L439)把定义交给数据层，交回类型化读取句柄。[状态契约](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-data/src/data.ts#L160)支持从提交事件派生多个状态。

| 需求 | 本工程决定 | 验收 |
| --- | --- | --- |
| P1 领域注册 | 每次部署独立注册表。agent 提供轮次引用，agent-loop 提供输入引用。观察插件组合这两份句柄以及页面字段和生命周期规则。按注册身份区分同名重新挂载。 | 重名拒绝，卸载、宿主关闭后旧绑定不能再刷新。新绑定从头重建。 |
| P2 同一提交位置 | 投影定义提供初始值和状态转移。观察增量按页从空状态开始，保持首次出现顺序。生命周期保留每个有意义的修订。SQLite 只按已选引用取事实。 | 对照两会话全部合法游标、历史、生命周期和重复轮询。旧的两段 SQLite 选择循环移除。 |
| P3 跨轮读取 | 受信宿主按主体和 Web 会话打开指定句柄的读取器。每次读取复核授权，第一次从头分页，随后仅消费后缀。同一快照的状态绑定同一水位。释放清理读取位置。无全局会话缓存或新表。 | 与真实提交逐项核对，覆盖增量、重新打开、跨主体、子会话拒绝、失败和缺口。 |

DSH 允许注销后从原句柄继续读取。本工程沿用宿主资源关闭即失效的约定。历史快照是读取当时的值。读取器独占进度，失败不发布部分结果，下一次从上次成功位置重试。会话库按原协议只追加。序号倒退或断裂拒绝增量，Web 原有重置逻辑保留。插件负责提供确定、无副作用的转换。无需修改模型输入、会话物理格式或新增通用事件总线。

## 验证计划

用相同的实际 Web 库副本，在改前和目标宿主逐游标回放。再用两条现有排队任务，在真实 Runtime、本地 PostgreSQL 和返回 HTTP 400 的接收端检查请求字节、失败释放、模型选择增量和生命周期。只验证所经边界。若跨主体、历史重建或输出对照失败，停止切换并定位首个偏差。运行层级、导入、文档和差异检查。


## 实施复审

改前回放初次启动时，临时脚本沿用 [ADR 0100](0100-child-activation.md) 以前的子激活配额参数，另一个入口未启用本地委派。两次都在配置校验处终止。按现行部署移除旧参数并启用本地委派后，使用同一份改前源码取得基线。未修改历史档案。

首次目标对照通过。注册表最初从 Web 帧模块导入提交类型，使宿主扩展依赖整套展示契约。将既有提交类型移至独立模块，写入和读取共用，原模块不再导出旧定义。读取端在一次刷新中只复制一次前缀，全部页面完成后再发布。复核原样本，另在隔离副本上缩小分页上限、制造单处缺口并检查拒绝。模型选择写入前后对照已打开的读取器，验证只处理新增提交。

## 验证结果

[生产代码差异](../../.tmp/projection-1218/production.patch)涉及 15 个文件，增加 466 行、删除 150 行，净增 316 行。新增成本集中在注册释放、同一位置的多状态读取、跨页失败隔离和按类型选择引用。上文同一检索从 7 处降至 1 处，剩余分支维护写事务内的轮次索引。新增状态的定义和读取可以放在插件自身，存储无需了解状态结构。对已有的变更类型增加派生视图无须修改提交协议。

| 运行 | 结果 |
| --- | --- |
| [replay.py](../../.tmp/projection-1218/replay.py) 的 original 和 verified | 从同一份真实 Web 数据分别启动改前及目标宿主。[改前摘要](../../.tmp/projection-1218/original/frames.json)与[目标摘要](../../.tmp/projection-1218/verified/frames.json)逐项相同。2 份快照、70 个游标位置含 2 次无变化、54 条生命周期事件。历史与快照一致，重复轮询没有重发。两次读取前后各自的数据库摘要不变。 |
| [verify.py](../../.tmp/projection-1218/verify.py) 的额外读取 | [两个会话](../../.tmp/projection-1218/verified.log)各 34 个提交、62 条变更。额外读取时将分页上限从 64 临时降至 7，每个会话跨 5 页。轮次、输入和计数与原始提交一致。不同用户、子会话、重名、旧句柄及关闭后刷新被拒绝。转换中断后重读完整。单独的 [gap 副本](../../.tmp/projection-1218/gap.log)移走第 12 号提交后拒绝读取，恢复该行后同一读取器成功。 |
| [sessions.py](../../.tmp/projection-1218/sessions.py) 的 reference 和 restart | [两条排队输入](../../.tmp/projection-1218/restart.log)各 5,234 字节的首请求与基线逐字节相等。接收端故意返回 400。核对竞争写入与异常释放、模型修订过期拒绝、10 条事件无重复交付。已打开的模型修订投影各前进 1 个提交，原快照未变。关闭宿主后无法刷新，新宿主从头重建。 |
| [fields.py](../../.tmp/projection-1218/fields.py) | 从东仓历史副本的提交 34 开始，使用已有写事务登记规划、只读沙箱、创建和暂停 Goal。[增量和全量](../../.tmp/projection-1218/fields.log)一致，均到提交 38。只验证提交后的读取，不覆盖这些操作的 Web 准入。 |

运行使用仓库虚拟环境，脚本与副本隔离保留。未发起新的真实模型调用，未跑全量公开数据集。未比较吞吐量或长期内存占用。需要接入新投影时参见[注册会话投影](../architecture/hooks.md#注册会话投影)。
