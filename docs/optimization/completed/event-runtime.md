# 运行策略与会话投影

2026-12-13　[预定范围与判据](../../../.tmp/event-runtime-20261213/design.md) · [ADR 0084](../../adr/0084-event-runtime.md) · [验证命令](../../../.tmp/event-runtime-20261213/commands.md) · [版本与文件摘要](../../../.tmp/event-runtime-20261213/manifest.json)

## 已解决的问题

[上一轮分域](event-domains.md)能说明调用过程，但实时通知不能阻止派发，历史策略和工具治理分散在服务与网关，`revision` 无法唯一标识一次投影中的多个结果。现在由 Agent 分发步骤和请求策略，Capability 的受信策略参与具体工具调用，Session 以轮内序号向核验与观察端提供相同来源。三域复用[订阅与分发原语](../../../src/personal_agent/kernel/subscriptions.py)。事件、消费者和失败边界见[架构契约](../../architecture/hooks.md)。

## 参考与取舍

核对本地 DeepSeek Harness `da0d9842537f4ce472691d53ad9467eaa5a0b0a8` 的[默认装配](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/bundle/base/cordis.patch.yml)、[分发](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/vendor/cordis/src/events.ts#L265-L316)、[作用域](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent/src/dispatch.ts#L107-L148)、[步骤](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent-loop/src/agent.ts#L286-L410)、[压缩](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/compaction/compaction-basic/src/index.ts#L191-L234)、[能力策略](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/pipeline.ts#L305-L525)、[超时](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/guard/timeout-policy/src/index.ts#L55-L81)、[批次](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/batch.ts#L138-L168)、[恢复](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/session/src/repair.ts#L157-L196)、[投影](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/session/session-projection/src/index.ts#L905-L966)。采用按作用域过滤、同步短路、单次下游委托、隔离广播、可重建投影。同步宿主无需第二个异步执行器。保持已有物理调用恢复与副作用保护，拒绝和未知状态单独说明。日志仍由 Journal 写入，Session 以稳定的轮内事件位置关联来源。即时工具通知按网关返回顺序，回放按模型声明顺序。

本工程限定在同步受信扩展。驱动恢复会分配新的活动标识。队列插入和撤回仍由 Web 会话索引提供，驱动只报告实际领取。模型流只报告首个有效增量。工具目录记录本次请求可见的名称和目标绑定是否变化。Session 在原 Journal 上投影，没有增加事件存储或迁移接口。

## 离线验收

| 范围 | 结果与证据 |
| --- | --- |
| R1 作用域 | 隔离 PostgreSQL 上[空装配](../../../.tmp/event-runtime-20261213/cold.out)和[正式宿主装配](../../../.tmp/event-runtime-20261213/host.out)各两轮四次请求，输出、计量与修订一致。另一主体没有通知，轮次与种类过滤只返回指定事件。关闭后无活动绑定，读者拒绝继续轮询 |
| R2 Agent | [冻结基线](../../../.tmp/event-runtime-20261213/base.json)、[当前实现](../../../.tmp/event-runtime-20261213/new.json)与[注入观察故障](../../../.tmp/event-runtime-20261213/combo.json)逐字节相同。步骤[阻止](../../../.tmp/event-runtime-20261213/control-block.out)时零请求。[同步故障后恢复](../../../.tmp/event-runtime-20261213/sync.out)只有一次工具执行。[终答前补发](../../../.tmp/event-runtime-20261213/late.out)只结算一次 |
| R3 Capability | 基于同一附件回放[七个控制分支](../../../.tmp/event-runtime-20261213/controls.py)。拒绝、包装前异常和委托时过期没有进入工具。正常与结果拒绝各执行一次。[重复委托](../../../.tmp/event-runtime-20261213/control-double.out)只进入一次，保留原始成功记录和检查错误。[限流](../../../.tmp/event-runtime-20261213/limit.out)两次仅执行一次。[模型异常](../../../.tmp/event-runtime-20261213/llm.out)与[工具失败](../../../.tmp/event-runtime-20261213/tools.out)分别保留抛错和返回状态。[工作区](../../../.tmp/event-runtime-20261213/fs.json)读取、编辑和旧版拒绝产生六条通知 |
| R3 恢复 | 隔离环境重放 [Artifact 与 Bash 六个故障窗口](../../../.tmp/event-runtime-20261213/complete-recovery.json)，结果与[原归档](../../../.tmp/capability-seams-20261212/target-recovery.json)逐字节一致。草稿恢复复用原件，旧绑定和派发前过期被拒绝，已结算不重派，缺失回执走对账，状态未知保留阻塞 |
| R4 Session | [重复读取与缺口重建](../../../.tmp/event-runtime-20261213/observe.out)得到相同的 23 条轮内事实及来源，重建修订号允许变化。[审批](../../../.tmp/event-runtime-20261213/approval.out)批准配对一次，拒绝无回执。两份 LongDS 轨迹的 [102 条事件](../../../.tmp/event-runtime-20261213/analysis-current.json)和 20 条采集记录去掉新增元数据后与冻结版本一致。核验反馈在 119 个历史请求位置可定位 |
| R5 过程观察 | [三域时间线](../../../.tmp/event-runtime-20261213/host-timeline.jsonl)含 Agent 23 条、Capability 18 条、Session 23 条。四次首个增量均可关联模型请求，两个驱动的创建与释放对应。时间线只输出白名单元数据 |

相对本轮冻结工作树，影响的生产 Python 从 7888 行到 8400 行，评测从 382 行到 414 行。增量主要来自作用域与资源管理、策略分发、事件类型和证据字段。删除原单回调和重复注入，沿用原有网关审计、模型原件及会话提交协议。

## 验证边界与重开条件

旧检查将状态视为最后一个通知，新增释放阶段后改为断言完整顺序。并发回放时 5 毫秒预算曾在守卫前耗尽。将隔离用例调整为 250 毫秒预算和 350 毫秒延迟后，确认[包装器内过期](../../../.tmp/event-runtime-20261213/control-timeout.out)，生产默认值未变。

补充恢复验证首次未加载 Linux 沙箱执行器，程序没有启动，未覆盖执行中断。按原归档的启动配置补齐路径后重跑并核对了六个窗口。

使用归档响应和真实本地执行端。历史审批、诊断与恢复档案只证明对应阶段。未调用外部模型，未验证真实供应商窗口溢出和性能收益，不构成产品 E2E 或发布证据。后续真实轨迹若出现越权可见、重复执行、审计缺失、冻结请求变化或相同事实无法重建，按最早偏差重开对应项。
