# 会话事件与执行边界

2026-12-12 按内部重构的局部判据关闭 L-06、L-19、L-20 和 L-21。[实施前设计](../../../.tmp/turn-loop-20261212/design.md) · [ADR 0080](../../adr/0080-conversation-lifecycle.md) · [工程经验](../../interviewExercise/2026-11-18.md)

## 问题与结论

原先采集线程和决策前核验分别判断步骤是否结束。后者遍历全部决策，可能计入窗口恢复时已被替换的请求。反馈以助手消息相等定位交换。现由 Conversation 从同一份已提交修订派生生命周期，按认证主体、会话、源轮次和有效步骤查询反馈。此前没有实测误投或评分损失。

服务原先有 14 处提交调用。现在服务负责入口、锁、会话校验、恢复和装配。步骤写入、工具调度、终答检查各有独立入口。服务从 2707 行降至 892 行，连同 10 个新模块共 3288 行。代价包括依赖声明、类型、导入和跨模块调用。[代码地图](../../architecture/code-map.md) · [现行架构](../../architecture/core-architecture-current-state.md#31-会话主循环的职责)

## 采用方案与消费者

采用本地 DeepSeek Harness `da0d9842` 的[显式循环](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent-loop/src/agent.ts#L315-L414)、[工具分组与结算](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/batch.ts#L117-L234)、[提交后观察](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/session-store/src/index.ts#L475-L495)和[投影驱动](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/session/session-projection/src/index.ts#L275-L322)的职责划分。保留本地按完成顺序持久结算、按调用顺序投影，以及 SQLite 的提交后唤醒和签名游标。模型传输通知沿用现有 Adapter。

[会话事件](../../architecture/hooks.md#轮次事件的当前归属)由评测观察与可选决策准备分别消费。Web、CLI、子 Agent 沿用同一会话入口。授权、预算和交付检查保持在正式调用路径，SQLite 模式不变。

## 决定性证据与边界

基线为 `d53aa7d6` 加当时工作树。[归档索引](../../../.tmp/turn-loop-20261212/manifest.json)记录源码、脚本和结果校验和。外部模型调用为零。

- L-06 和 L-19。两轮账单的 SQLite 游标回放得到 9 个事件，同一读者从起点重读和改读快照均无新增。决策前扩展得到 7 个事件，先结束工具步骤，再接收用户补充。重复绑定被拒绝，退出绑定后停止投递。[读取顺序](../../../.tmp/turn-loop-20261212/events.json)
- LongDS 取 `ld-vc-1201/t01` 首轮和 `longds-base-retry-1203/t02` 第 2 轮。只提取旧归档中本阶段消费的字段，重建 24 个事件及 20 条采集记录。第 10 步的首条失败判定仅随对应工具交换返回，重复构造一致，隐藏结果或换会话后没有该意见。在原 SDK 请求中核对意见紧跟同一调用的工具回执。[投影结果](../../../.tmp/turn-loop-20261212/analysis.json)
- L-20 和 L-21。冻结版、新版空装配、新版带只读反馈查询分别回放同一组 4 次 MiniMax 原始响应。SQLite、附件上传、两个真实读文件调用、补充与注入、两轮答复均经会话服务。三组完整出站请求、调用顺序、用量、修订号和答复一致。十一月为 240 元，十二月为 360 元。[基线](../../../.tmp/turn-loop-20261212/base.json) · [新版](../../../.tmp/turn-loop-20261212/new.json) · [绑定扩展](../../../.tmp/turn-loop-20261212/observed.json)
- 批准、拒绝各一例，从原归档的待审批修订和已决定命令核对公开请求、摘要和派发许可。三种 Bash 恢复、一次写入中断和模型重试只核对原归档的事实与约束。[边界记录](../../../.tmp/turn-loop-20261212/new-boundary.json) 本次未重新执行外部写入、并发故障、跨进程恢复或产品 E2E，不推断延迟、成功率和发布资格。

## 失败尝试与重开条件

历史判定的用量字段和 SQLite 增量修订格式与现行读取器不一致。离线脚本从原响应提取用量，从增量记录提取待审批命令，再用现行契约验证。生产路径无旧格式分支。后续真实用例或真实阶段产物再次出现同一事件重复、反馈错配、执行或交付偏移时重开对应问题。
