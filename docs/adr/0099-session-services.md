# ADR 0099　会话数据读写和活跃会话管理

2026-12-18 接受设计。调整 [ADR 0094](0094-core-runtime-plugins.md) 的 C3 和 C5。内部重构保持模型输入、权限、HTTP 协议、事务、修订格式和恢复顺序。无需迁移，不保留旧实现。S1 的服务与后端分工由 [ADR 0103](0103-session-data.md) 更新。S2 和 S3 的会话有效期、消息派生与调度分工由 [ADR 0104](0104-session-store.md) 更新。

## 依据与范围

在 [1701b38d 加已有工作树修改](../../.tmp/session-1218/before/personal_agent/) 上，`rg -l SqliteInteractionJournal src/personal_agent/orchestration` 命中 13 个文件，`rg -l InMemoryInteractionJournal src` 命中 25 个文件。SQLite 通过继承获得修订校验，同时携带生产中无调用方的内存日志和两份收件箱实现。五个评测读取入口也构造可写日志，构造时会创建目录、设置 WAL 并执行建表语句。只改插件名称无法隔离这些职责。

主轮、子轮收尾和后台推进在三个文件里自行取得会话锁。后台恢复先读尾轮、再读队首，两次连接未共享读取快照。输入可在执行期间独立提交。这里确认的是依赖及快照边界，未观测到用户数据丢失。

## 需求、决定与防护

| 编号 | 采用依据和本工程的决定 | 验收 |
| --- | --- | --- |
| S1 会话数据 | 参考 DSH [数据契约](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/session-data/src/data.ts#L160)和[读写打开](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-data-persisted/src/index.ts#L73)。`session-data` 绑定应用层 `SessionData`、独立只读端口和领域存储。移除内存实现。读取已提交修订、冻结前驱、子任务记录及会话目录采用 SQLite 只读连接和短事务，缺库显式失败。诊断、投影、预设查询及评测只接收所需读取能力，授权仍归原入口。 | 同命令分别只剩装配文件和零命中。对本轮双仓真实 Web 轨迹的 2 个主会话和 2 个子会话逐修订对照，读取前后库摘要一致，缺库不创建文件。 |
| S2 活跃会话 | 参考 DSH [会话登记与释放](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/session-store/src/index.ts#L656)和[主循环恢复](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L588)。`session-store` 统一进入和退出主体范围内的会话，组合会话锁与轮次锁。宿主、直接响应、Goal 和子轮收尾共享入口。同线程嵌套复用会话，退出及异常释放。活动 Agent 仍由 `Agents` 登记。 | 只在存储边界取得物理会话锁。用原始排队输入重启，验证同会话竞争拒绝、失败退出后可再次进入，跨主体不串用。 |
| S3 恢复与历史 | 参考 DSH [用日志派生历史](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/session-store/src/index.ts#L573)。恢复时由数据层在同一快照交回尾轮和队首。会话层从已提交的消息和可交付答复构造下一轮历史，等待中或写入结果未知时阻止新轮。循环负责具体等待刷新和推进，预设绑定仍由 `Agents` 校验。 | 两条重启请求与改前请求逐字节相同，观察游标、历史、模型修订、过期拒绝及重启保持原判据。 |

## 实施顺序与复审

首次目标回放在观察增量读取处失败。`_changes` 仍引用已拆出的私有尾轮查询。将观察和收件回执共同使用的尾轮、输入回执、会话存在性查询归回读取器，移除对原日志私有方法的调用。复用同一对输入和原判据验证整条重启路径。

先替换数据契约和读取端，再接通写入作用域及恢复，最后迁移检查与代码地图。保留 SQLite 事务内的输入领取、后台回执和修订校验。只读连接无法替代写事务内的当前值读取。会话与轮次锁按原顺序取得，输入入队及停止请求继续走短事务，避免持有会话锁时阻塞用户补充。保留原生历史、压缩和投影的唯一实现，不引入第二份可写消息或缓存。现有子轮按独立任务和获授权资源启动，无历史分叉入口，故不复制父轮事件或引入无消费者的 Fork 和通用状态注册表。

对照 [原始输入](../../.tmp/plugin-boundaries-1215/live/) 和[重启回放](../../.tmp/session-1218/sessions.py)，基线执行一次，目标在观察修正、装配收紧和收件规则归位后分别回放，每次两例。本地 HTTP 400 只验证失败清理及请求构造。[历史双仓运行](../../.tmp/tools-split-1217/live/checked.json)包含 ADR 0098 已删除的模型超时字段，改前读取即遭拒绝。保留原库，用相同的[两条任务](../../.tmp/session-1218/current.py)在目标正式 Web 入口各运行一次。沿用 MiniMax-M3.1-Flash、每例 12 轮和 10 万累计 token，东仓 A0 应返回 731，西仓 A1 应返回 286，检查工具隔离和收尾。对新库副本用改前源码和目标分别回放全部修订，不迁移旧日志。执行层级、导入、文档检查。出现消息漂移、跨主体读取、写入顺序改变或资源泄漏即停止切换，定位后撤回对应调整。没有模型或性能收益主张。

为单独覆盖 S3 的跨轮拼接，在收紧装配后用双仓新库的独立副本启动 Web，各追加一次“上次查的是哪个仓库，库存是多少”的追问。保持模型、预设和上限不变。两次应各自返回对应仓库与原数量，无另一仓信息且不再次查询。检查冻结历史、调用记录和终态。此项只检验已提交对话的延续，独立 PostgreSQL 实例不复用上一进程的执行记录。

## 验证结果

相对改前工作树，[本轮生产源码差异](../../.tmp/session-1218/target.patch)涉及 45 个文件，增加 829 行，删除 981 行，净减 152 行。装配层直接引用 SQLite 日志的文件从 13 个降至 1 个。生产代码对旧内存日志的引用从 25 个文件降至 0 个。CooperBench、ClawArena-Team、SwarmBench、Toolathlon 和 longDS 的历史读取入口均改用独立读取器。

| 范围 | 运行记录与判据 |
| --- | --- |
| Web 首轮 | [两例结果](../../.tmp/session-1218/live/checked.json)均通过。东仓 A0 为 731，西仓 A1 为 286。各调用一次对应子会话的库存工具。共检查 12 份模型请求的角色、工具和私有标记。只核验仓库、数量、委派和回执，未逐句核验附加说明。 |
| Web 追问 | [两次回答](../../.tmp/session-1218/recall/results.json)均沿用本会话上轮数量，未带入另一仓的信息。两份模型请求，[库存工具调用](../../.tmp/session-1218/recall/probe.log)为零。 |
| 只读历史 | 用 [history.py](../../.tmp/session-1218/history.py) 和 [recall_history.py](../../.tmp/session-1218/recall_history.py) 分别核对首轮库和追加追问后的副本。首轮 4 轮、132 个修订。追加后累计 6 轮、154 个修订，[改前](../../.tmp/session-1218/recall-before/history.json)和[改后](../../.tmp/session-1218/recall-after/history.json)逐项摘要一致，覆盖冻结历史、子任务、会话列表和全部修订。不同用户的同名会话返回空历史。读前读后数据库摘要一致，路径缺失时未建库。 |
| 并发及重启 | [改前](../../.tmp/session-1218/baseline.log)与[最终回放](../../.tmp/session-1218/accepted.log)的两份请求各 5,234 字节，分别逐字节相等。另一个线程能读队首，竞争写入被拒绝。失败释放后可跨线程重入。模型选择修订从 0 到 1，过期修订、未部署模型及子会话修改被拒绝。重启保留选择。10 条生命周期事件未重复交付，关闭后的读端和工厂拒绝访问。 |
| 宿主与门禁 | [宿主检查](../../.tmp/session-1218/deploy.log)覆盖四种插件配置和 Web Goal 开关。首次装配曾提前初始化可选表，改为按需打开。新库关闭时无 Goal 表，启用时建立两张表。层级检查新增装配层对 SQLite 和会话管理对循环实现的反向依赖限制。 |

真实 Web 覆盖首轮和追问。最后一次将输入阻塞判定移到收件箱后，用同一批历史和排队输入做离线复核，并检查宿主装配。未跑完整公开数据集、跨进程崩溃恢复或发布验收。
