# ADR 0121　业务插件拥有会话投影

2026-12-19。调整 [ADR 0111](0111-projection-recovery.md) 的内置状态和取数方式。使用 [ADR 0118](0118-session-transactions.md) 的提交契约。破坏式替换内部读取接口，不迁移旧库。模型输入、执行事实、审批、执行恢复和正常 Web 响应不变。发现提交缺口时，快照、历史与生命周期读取报告冲突，防止缺失的修订被最新轮次覆盖。

## 问题和决定

在 [改前工作树](../../.tmp/projection-owners/before/src/personal_agent/) 中，`rg -n ' = ProjectionDefinition' src/personal_agent/plugins/session/session_projection` 命中 4 个业务定义。Agent 和循环只声明键，通用插件还要解释规划、目标、沙箱和轮次生命周期。初始帧绕过累计投影，SQLite 另行写入 `session_turn_observation_head`，读取路径各自决定使用哪次提交。只移动常量仍会让通用插件依赖每项业务。

对照[核心插件](../architecture/dsh/core-plugins.md)，复核 DeepSeek Harness `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。

- [投影注册表](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-projection/src/index.ts#L439)委托数据服务登记状态，返回读取句柄。[Agent](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent/src/index.ts#L337)登记轮次边界并按会话读取。[循环](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L218)注册收件箱和模型选择，构建驱动时[绑定读取器](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L338)。
- 本工程沿用按部署声明和按定义身份领取句柄。投影消费已提交事件。输入领取、模型步骤绑定和工具回执仍在业务事务内判断。模型事件只含版本，无法复原模型选择。[系统提示准入](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/index.ts#L539)所需的区块事件也不存在，本轮不创建空投影。

## 需求与实施顺序

| 需求 | 实施与防护 | 验收 |
| --- | --- | --- |
| P1　领域独立登记与消费 | Agent 持有轮次和生命周期句柄，循环持有输入、规划选择和 Goal 引用，会话存储持有会话沙箱选择的只读视图。各自解释状态。可选命令或工具关闭后，历史仍由常驻插件解释。宿主只组合公开读取服务。移除集中定义、统一字段对象与业务门面 | 通用投影包内业务定义和观察用例依赖降为零。通过部署声明接入独立库存投影，无需修改内置插件 |
| P2　按同一读取位置恢复 | 同一只读事务固定提交上限和分页读取。完整快照与历史通过独立检查点恢复，去掉 SQLite 轮次头表和重复字段查询。按主体、会话、轮次号和修订取回原件。缺失提交拒绝恢复，缓存失效从日志重建。游标增量仅计算本页，生命周期保留同轮各次有效修订 | 用真实双仓数据库副本对照改前和改后全部合法游标、完整历史、生命周期和主库摘要。核对缓存重用、后缀恢复、数据损坏、跨主体、失效句柄与重入订阅 |
| P3　保持执行边界 | 观察、任务和生命周期按各自契约装配。投影结果不能授权，也不能触发输入领取、模型或工具 | 对照排队重启的真实阶段模型请求。核对规划、Goal、沙箱、输入撤回和任务分页。运行分层、导入、文档与差异检查 |

若正常帧、顺序、模型请求或隔离发生偏差，停止相应切换并复审。只主张内部职责收敛，没有性能或模型质量收益假设。

## 落地与验收

- **P1**　[注册表](../../src/personal_agent/plugins/session/session_projection/registry.py)只管理定义、读取、重放和订阅。入口与各业务定义见[代码地图](../architecture/code-map.md)。通用包的业务定义由 4 个降至 0 个，观察用例导入由 3 处降至 0 处。三个业务插件共登记 6 个状态，5 个累计状态各自缓存，生命周期按页计算。按本轮改前快照逐文件对照，17 个生产文件合计增加 392 行、删除 283 行。新增成本来自独立的类型、读取服务与同一读事务内的重放。新库取消轮次头表和提交时的重复写入。
- **P2**　较早的双仓样本请求字段已过期，改前代码[无法读取](../../.tmp/projection-owners/replay-base.log)。用本轮改前源码经 Web 和真实模型重新生成两份会话。对照[改前](../../.tmp/projection-owners/replay-original/frames.json)和[改后](../../.tmp/projection-owners/frames-final/frames.json)，54 次提交、100 个条目，2 个完整快照、56 个有效游标位置和 42 条生命周期事件的序列化摘要全部相同。历史与快照轮次一致，读取未改动主库。[独立副本](../../.tmp/projection-owners/frames-final.log)中超前游标重置正常，删除第 12 条提交后读取器、完整快照、历史和生命周期拒绝恢复，补回后可继续读取。
- **P2 缓存**　[双仓扩展](../../.tmp/projection-owners/recover-final.log)的两个投影各处理 50 项，重开均为 0 项。缓存锁定或损坏时从提交重建。一个键无法接续时该键重算 58 项，另一键仅追加 1 项。另有跨主体、订阅重入、监听器失败及失效句柄检查。内置输入投影在[完整快照回放](../../.tmp/projection-owners/fields-final.log)中重读 0 项，追加 4 项后仅处理 4 项。
- **P3**　同一离线回放覆盖规划选择与取消、目标暂停、沙箱选择、输入撤回、重复提交、注入冲突和任务分页。[排队重启](../../.tmp/projection-owners/sessions-final.log)的两份模型请求与改前逐字节一致。这组回放在捕获请求后按预设中断，不计入用户结果。
- **真实 Web 验证**　首次并行运行时[临时 PostgreSQL 连接超时](../../.tmp/projection-owners/current-final/web.log)，轮次轮询返回 404。隔离后使用相同配置和题面运行 MiniMax-M3.1-Flash。[结果](../../.tmp/projection-owners/current-serial/results.json)为东仓 A0 库存 731、西仓 A1 库存 286，命中 2/2。[回执审计](../../.tmp/projection-owners/current-serial/receipt-audit.json)核对 12 次模型请求，两仓各调用一次库存工具，角色对应的工具声明与改前一致。仅验证该配置下的库存结果与委派过程，不推断模型质量、其他后端或发布就绪性。
- **工程检查**　从仓库根执行 `scripts/check_layers.py`、`ruff check --select F401,F811,F821 src scripts`、`scripts/check_dev_spec.py` 和 `git diff --check`，另核对改动文档中的本地链接与锚点。验证材料保留在本地工作目录，未引入兼容分支或迁移步骤。
