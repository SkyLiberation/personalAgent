# ADR 0111　插件投影、变化订阅与增量恢复

2026-12-18。更新 [ADR 0102](0102-session-projections.md) 的注册和读取方式，沿用 [ADR 0110](0110-session-events.md) 的已提交记录。替换内部装配接口，不迁移旧数据。保持 Web 帧、权限、游标和执行恢复规则。

内置状态归属、观察快照和缺口处理已由 [ADR 0121](0121-projection-owners.md) 更新。

## 现状和目标

在 1701b38d 加[本轮改前源码](../../.tmp/projections-1218/before/personal_agent/)的 `src/personal_agent` 下，`rg -n 'registry.register' application/conversation/observation/commit_views.py` 有四个注册位置。`ProjectionRegistry.reader` 为每个新读者从位置 0 开始。宿主插件注册临时规则后还需自行组合提交提示、刷新、比较和释放。对[双仓追问库](../../.tmp/session-1218/recall/product-data/conversation_journal/)和[已有插件记录](../../.tmp/events-1218/records.py)，同一规则重开时没有复用已确认前缀的入口。目标是让插件独立发布派生状态，重启后只处理所缺提交，按实际变化接收通知。没有吞吐量或模型质量收益主张。

## 参考和决定

依据本地 DeepSeek Harness `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。

| 机制 | 源码和本工程选择 |
| --- | --- |
| 注册 | [循环](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L218)和 [Agent](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent/src/index.ts#L337)各自注册投影。[注册表](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-projection/src/index.ts#L403)检查版本并把规则交给数据层。在本工程由 `Plugin.session_projections` 按部署提交定义，以来源名限定键。注册表独占句柄、读取和释放。保留短期运行时注册入口。 |
| 通知 | [事件级订阅](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-projection/src/index.ts#L514)按事件汇集变化，[历史控制器](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/api/session-controller/src/history/listener.ts#L144)消费。这里以同一 `SessionCommit` 为最小可见单位，比较所选状态，通知携带前后快照及变化键。订阅建立时只取基线。提交提示触发补读，外部进程写入靠订阅者主动刷新。监听失败不反转提交。 |
| 按键恢复 | [状态装载](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-data/src/state.ts#L295)逐键核对版本、位置和结构，失败从初值重建。[缓存](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-projection-cache/src/index.ts#L148)区分日志身份，并在[持久化后](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-projection-cache/src/index.ts#L200)写入。这里按主体、会话、日志身份和记录声明隔离，只有显式提供状态结构和版本的定义可缓存。[从缓存继续计算失败](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-data/src/state.ts#L318)时，仅该键用初值重放到失败提交，仍失败则整批拒绝。状态含义或转换规则变化须升版。 |
| 写入 | [基础配置](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L210)使用 200 个事件或 5 秒触发，并在会话结束等节点刷新。本工程没有跨轮常驻 Session。按读者成功追平的批次写检查点，跳过空刷新，不增加常驻线程。缓存位于单独的 SQLite 文件，由选定存储插件提供。缓存故障仅增加重放，不能绕过授权、决定执行或替代会话修订。 |

按页选择 Web 增量和生命周期时仍从空状态计算。若复用累计快照，会把上页已交付的项目带入本页。完整状态读取先固定目标提交，多键可从各自位置开始，同一批全部成功才前移。已接纳快照与插件工作副本隔离。重复键、跨来源声明、越权、失效句柄和日志缺口拒绝使用。动态注册只活在当前作用域，不能冒用部署的缓存。

## 验收计划

用改前和改后源码读取同一真实双仓库，对照每个合法增量位置、全量历史、生命周期事件和主库摘要。复用排队重启请求，比较相同模型请求。用实际库存回执和授权会话验证插件装配、状态未变、同一提交多键、并发或重入、订阅释放、跨进程补读、重开与重启。记录各键实际回放次数，覆盖多页、版本失效、损坏缓存、缺口、转换失败和旧绑定拒绝。正式 Web 入口使用验证库存插件和 MiniMax-M3.1-Flash，要求东仓 A0 为 731、西仓 A1 为 286，各一次查询且预设隔离。若出现串读、旧状态覆盖、跳过提交、未提交通知或用户帧变化，先定位最早偏差，不能保持时撤回对应机制。


首次 Web 验收出现[团队来信阻塞](0107-agent-loop.md#2026-12-18-团队来信与待提交答复)。保留原始失败，修正候选恢复后按原判据重验。投影不负责消息领取和终答决策。


## 验收结果

本地工作树，2026-12-18。证据目录在本机 `.tmp/projections-1218`。以下均为开发验证。

| 范围 | 结果 |
| --- | --- |
| [本轮源码差异](../../.tmp/projections-1218/production.patch) | 投影部分 15 个 Python 文件增加 532 行、删除 141 行。按上文命令，内置投影工厂中的手动注册从 4 处降为 0。定义、订阅、回放和存储分别承担状态计算、通知、进度和物理读写。另有团队来信修正 3 个文件，增加 16 行、删除 3 行。 |
| [双仓基线](../../.tmp/projections-1218/replay-base/frames.json)与[同库回放](../../.tmp/projections-1218/replay-final.log) | 每仓 34 次提交、62 条变更。各 1 份全量历史和 35 个游标位置共 72 个结果、合计 54 个生命周期事件与基线相同。主库摘要不变。[移除第 12 次提交](../../.tmp/projections-1218/replay-gap.log)后拒绝读取，补回后恢复。 |
| [插件回执](../../.tmp/projections-1218/recover.py)及[恢复计数](../../.tmp/projections-1218/recover-final.log) | 真实库存回执和独立库副本。两个投影首读各处理 50 条，重开各 0 条，重启前多一次写入时各 1 条。同一次提交两键合并，未变时静默，回调重入和异常不丢后续提交。另一个进程提交两次，主动刷新顺序补齐，重复刷新不重发。关闭、旧句柄、跨主体和重名声明按预期拒绝。 |
| 缓存故障 | 版本失效、解码或摘要失败只重建受影响的键，分别处理 56 条和 0 条。缓存独占锁下两键均重放。可解码但接续报错时，该键尝试 1 次后从初始状态处理 57 条，另一键只处理 1 条。重开两键均无需补读。 |
| [记录隔离](../../.tmp/projections-1218/records-gap.log)与[排队恢复](../../.tmp/projections-1218/sessions-final.log) | 卸载记录提供方后私有内容不可见，重装后可恢复。两份重启后的模型请求与基线逐字节相同。 |
| [Web 答复](../../.tmp/projections-1218/web2/checked.json)和[工具回执](../../.tmp/projections-1218/web2/receipt-audit.json) | 首次东仓成功、西仓阻塞。按原配置修正后重验，东仓 A0 为 731，西仓 A1 为 286，各查询一次。共 12 个真实模型请求，四个角色的系统消息和工具定义与上轮会话数据验证一致。来信竞态的证据范围见 [ADR 0107](0107-agent-loop.md#2026-12-18-团队来信与待提交答复)。 |

用仓库虚拟环境运行[对照脚本](../../.tmp/projections-1218/compare.py)、`scripts/check_layers.py`、`-m ruff check --select F401,F811,F821 src scripts`、`scripts/check_dev_spec.py` 和 `git diff --check`。不涉及正式发布、旧数据迁移或全库性能比较。
