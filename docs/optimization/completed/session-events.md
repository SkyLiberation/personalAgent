# 会话事件读取与扩展组合

2026-12-12 按内部契约和真实阶段回放关闭 L-22、L-23、L-24。[设计与验收条件](../../../.tmp/session-events-20261212/design.md) · [ADR 0081](../../adr/0081-session-events.md) · [工程经验](../../interviewExercise/2026-11-18.md)

## 问题与结论

评测采集曾把会话帧解析成轮次标识，再读一次修订。核验器还要从修订中重新关联工具。决策准备只允许单个绑定，终答前通知经过 Web、调度和循环逐层转发，消费位置也未随轮次释放。现在 Conversation 负责工具结果配对、增量位置和有序扩展。评测线程只负责读取调度和退出排空。[现行契约](../../architecture/hooks.md#轮次事件的当前归属)

## 采用与接入

核对本地 DeepSeek Harness `da0d9842537f4ce472691d53ad9467eaa5a0b0a8` 的 [默认装配](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/bundle/base/cordis.patch.yml)、[派发](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent/src/dispatch.ts#L107-L148)、[主循环](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent-loop/src/agent.ts#L286-L410)、[存储](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/session-store/src/index.ts#L475-L495)和[投影](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/session/session-projection/src/index.ts#L275-L322)。采用提交后观察、阶段内同步处理、增量更新和解绑。personalAgent 保留 Journal 修订、显式审批、恢复和完成检查。终态依据已提交的轮次活动判定。工具通知在有效步骤结算后按原生调用顺序给出。

[评测装配](../../../evals/conversation_http.py)接入 [独立采集](../../../evals/data_analysis_verifier.py)、[LongDS 闭环](../../../evals/data_analysis_loop_hook.py)和 DynaRev 补发。默认无扩展。移除了旧工厂参数和跨层回调。对比本轮冻结工作树，涉及的生产 Python 从 7644 行增到 7927 行，评测 Python 从 959 行降到 885 行。净增 209 行主要用于独立读取端口、作用域位置和多扩展组合。没有新增持久表或后台服务。

## 决定性证据与边界

[归档清单](../../../.tmp/session-events-20261212/manifest.json)包含源码、输入、脚本和结果摘要。基线为 `d53aa7d6` 加本轮前工作树变更。均为离线回放，未新增外部模型调用。

- L-22。两轮账单使用 4 份 MiniMax 归档响应，实际运行 SQLite、附件读取和请求装配。冻结版、新版空装配、组合扩展的请求、回答、调用顺序、用量和修订号一致。观察者得到 13 条事件，决策扩展得到 9 条。异常观察者未影响后续消费者。重读、重新订阅、临时副本索引缺页、其他主体和子会话隔离均按预期。[事件](../../../.tmp/session-events-20261212/events.json) · [读取记录](../../../.tmp/session-events-20261212/observe.out)
- L-23。两个决策扩展与两个终答前扩展分别验证顺序与解绑。把同一条账单补充延后到首个终答前回调。第一位收到补充后跳过第二位，下一次候选依序调用两位。补充在下一请求出现一次，终态一次。与冻结版同条件的 4 次请求和结果一致。[终答边界](../../../.tmp/session-events-20261212/late.out)
- LongDS 两份阶段输入只提取投影消费的字段。新版增加 19 条工具通知，前后 20 条采集证据共 77181 字节完全一致。第 10 步原失败意见只跟随对应可见工具交换。归档 SDK 请求中核对了实际配对，隐藏原结果或更换会话后不附加意见。[投影](../../../.tmp/session-events-20261212/analysis-current.json)
- L-24。批准和拒绝两份 SQLite 归档副本分别产生一条和零条工具结果。拒绝后的另一轮仍待审批，回滚保留位置，主动停止后产生一次失败终态并释放位置。[审批回放](../../../.tmp/session-events-20261212/approval.out) · [审批授权和历史恢复事实](../../../.tmp/session-events-20261212/target-boundary.json)

本轮未重跑线上模型、DynaRev 浏览器、跨进程故障、规划取消和后台工作关闭的完整产品用例。模型重试、Bash 和写入中断仅核对既有归档。不推断延迟、评分或发布资格。

## 失败尝试和重新打开条件

初版仅在交付处释放位置，源码核对发现取消规划等路径可独立收尾，遂改为提交后释放。首次审批回放将同一会话误当成单轮，按真实轮次拆开断言后覆盖了等待和停止。后续真实 E2E 出现同一轮重复投递、错配、等待期间提前释放或终态未释放时，按对应边界重开。
