# 区分活动运行、能力调用和会话事实

2026-12-12 按[预定判据](../../../.tmp/event-domains-20261212/design.md)关闭 D1 至 D4。[ADR 0082](../../adr/0082-event-domains.md) · [工程经验](../../interviewExercise/2026-11-18.md) · [校验清单](../../../.tmp/event-domains-20261212/manifest.json)

## 问题与结论

单靠五种会话通知无法识别运行中断、底层调用与结算之间的差异。现在 Agent 报告一次驱动，Capability 报告逻辑调用，Session 从已提交事实产生八种事件。审批拒绝可以留下工具声明，只有实际结果才形成配对。显式同步扩展仍受主循环和交付条件约束。[现行契约](../../architecture/hooks.md)

## 采用方案与责任主体

核对本地 DeepSeek Harness `da0d9842537f4ce472691d53ad9467eaa5a0b0a8` 的[派发](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent/src/dispatch.ts#L107-L148)、[主循环](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent-loop/src/agent.ts#L286-L410)、[工具调用](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/pipeline.ts#L315-L624)、[工具日志](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/batch.ts#L243-L266)、[模型](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/llm/llm/src/index.ts#L1173-L1180)、[文件](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/fs/fs/src/index.ts#L72-L104)及[会话投影](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/session/session-projection/src/index.ts#L275-L322)。按生产者划分事件域，按作用域有序注册，观察与干预分开。personalAgent 的授权、模型原件、执行回执和交付仍有各自的写入入口。可重放的步骤起点和调用声明在步骤结算后投影。未增加通用中间件、持久表或第二套日志作为恢复依据。

## 接入状态及生产消费者

`AgentRuntime` 注入能力通知，主会话服务绑定决策和终答扩展。LongDS 继续按原步骤取反馈，DynaRev 在提交前通知补发。受信评测文件可选装[三域时间线](../../../evals/event_timeline.py)。删除旧事件模块、扩展模块和旧绑定名。与[冻结工作树](../../../.tmp/event-domains-20261212/base/)相比，涉及的生产 Python 从 6170 行到 6443 行，评测从 885 行到 977 行。净增 365 行，主要用于类型、订阅、作用域过滤、调用边界和时间线。

## 决定性证据与边界

| 验收范围 | 真实阶段回放和反事实 |
| --- | --- |
| D1 驱动与控制 | [终答竞争](../../../.tmp/event-domains-20261212/late.out)插入补充，后续通知暂停，重新决策后只结算一次。[同步异常和等待](../../../.tmp/event-domains-20261212/sync.out)恢复同一轮，2 次模型请求，1 次工具执行 |
| D2 能力 | [模型 HTTP 400](../../../.tmp/event-domains-20261212/llm.out)保留异常，[暂不可读的附件](../../../.tmp/event-domains-20261212/tools.out)产生失败返回。Linux 对隔离的 CSV 副本[读取、编辑、旧版本再编辑](../../../.tmp/event-domains-20261212/fs.json)产生 6 条端口事件，旧版本写入被拒绝。此项验证文件端口，未走完整工作区审批 |
| D3 会话 | [两轮观察](../../../.tmp/event-domains-20261212/events.json)收到 23 条，决策端收到 15 条。重复读取、索引缺口、子会话隔离、[批准与拒绝、等待、回滚和终止](../../../.tmp/event-domains-20261212/approval.out)符合预期。两份 LongDS 轨迹从 43 条扩至 102 条，过滤新增类型后相同，20 条核验证据逐字节一致，[119 个历史请求匹配位置](../../../.tmp/event-domains-20261212/current.out)支持反馈定位 |
| D4 组合 | Windows [基线](../../../.tmp/event-domains-20261212/base.json)、[空装配](../../../.tmp/event-domains-20261212/new.json)、[含异常观察者](../../../.tmp/event-domains-20261212/combo.json)的请求、用量、执行顺序和答复逐字节一致。WSL 中隔离 PostgreSQL 的 [Runtime 空装配](../../../.tmp/event-domains-20261212/cold.out)和[评测装配](../../../.tmp/event-domains-20261212/host.out)两轮各 4 次模型请求，结果一致。开启后[时间线](../../../.tmp/event-domains-20261212/host-timeline.jsonl)含 10 条 Agent、12 条 Capability、23 条 Session。不同主体无通知，退出后无活动绑定 |

使用封存 MiniMax 响应和实际 SQLite、工具与组合根。未调用外部模型，未作产品 E2E、发布或性能结论。历史审批与重试记录只证明相应阶段。[执行与复核方法](../../../.tmp/event-domains-20261212/commands.md)

## 失败尝试汇总

仅回放 ConversationService 未覆盖组合根。正式装配时发现[诊断读取入口缺失](../../../.tmp/event-domains-20261212/host-before.out)。冻结工作树仍引用该方法，导致初始化中断。补齐 SQLite 独立读事务，复用指定修订解码，验证可见修订、缺失修订和跨主体拒绝。隔离环境最初使用错误的套接字目录和不可写数据目录，改用镜像默认套接字及临时数据目录后通过。恢复回放最初误取下一轮输入，被未完成轮次守卫拦下，改用正式原轮恢复入口后通过。

## 重新打开条件

后续真实运行再现跨域误投、作用域泄露、重复执行、回放缺失有效步骤、观察改变业务结果或指定修订诊断失效时，按最早偏差重开对应问题。
