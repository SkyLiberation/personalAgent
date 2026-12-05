# ADR 0065 模型与工具运行指标

## 背景

原 HTTP 诊断和完整响应分别分配尝试身份，工具重试只记录执行次数和合计耗时。调查一次迟到结果或重试时，开发者需要确认具体派发、实际收件及已知用量。[运行事实与读取入口](../topics/observability-governance.md#13-按模型步骤查看工具调用)

## 决定

Conversation 在 Journal 中拥有逻辑模型调用、尝试状态和费用。模型适配器为每次派发分配一个身份，HTTP、流解码与原件共用。工具网关记录每次进入与离开执行器的事实，并独立保留调用方停止等待的时间。只读查询先授权 Turn，固定 Journal 修订，再批读允许使用的网关行。Web 和离线评测从同一组事实计算指标。DeepSeek Harness 的实时流同样在开始、增量和结束事件中复用尝试身份。本工程还要在进程重启后核对同一响应的费用，故将身份与原件持久绑定。[上游流边界](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/assistant-stream.ts) · [应用查询](../../src/personal_agent/application/conversation/observation/runtime_metrics.py)

## 会话统计与跨框架口径

对照 DeepSeek Harness `841f76d3c519` 的默认 Web 装配、`sessionStats` 和 `tokenUsage`，并单列可选统计页的派生量。两轮真实压缩对话中有两个主步骤、三个计费调用。原 Web 入口只能逐轮查询，尝试耗时无法表达含重试等待的主步骤耗时。[基线](../../.tmp/metrics-parity-20261202/before.json) · [上游统计定义](../../evals/agents/deepseek-harness/packages/session/session-stats/src/projection.ts) · [上游用量定义](../../evals/agents/deepseek-harness/packages/llm/token-meter/src/usage-projection.ts)

| 需求 | 边界与判据 |
| --- | --- |
| 从完整会话读取合计 | 按已授权主体和会话从 Journal 读取各轮固定修订，排除独立子会话。Web 与封存快照 CLI、数据集投影复用同一公式，先汇总样本再计算比例。用上述真实两轮复算 16,937 token，并检查无法读取的会话和管理员审计权限。 |
| 核对主步骤计时 | 主步骤的开始、首个有效增量、收到可采用的消息与步骤终态分别取自所属生命周期。步骤内重试保持同一步，迟到响应不得替代已采用结果。用真实成功步骤、归档重试及缺失起点分别核验合计、样本数、速度。保留物理尝试的独立诊断口径。 |
| 核对工具用时 | 对每项可配对的调用区分调用方等待与实际执行，为可归属的工具保留调用次数、错误及覆盖。用邮件轨迹、重试、排队超时及缺件反事实检验，合计时避免将并行执行和累计等待误作整轮经过时间。 |
| 核对用量及上下文 | 将提供方可证的输入桶、输出与缓存命中率同原件核对，分别表达单次上下文、整轮用量与发送前容量。金额需要对应路由的有效价格，缺失项保持未知。用真实压缩轨迹和缺字段反事实验收。 |

各项公式由只读投影拥有。采集边界只补计算必需且源事实缺失的字段。若新汇总泄露审计、改变业务派发，或同一份输入在 Web 与离线产生不同结果，撤回相应入口。[上游统计面板](../../evals/agents/deepseek-harness/packages/experimental/client-ui-stats/src/client/stats-totals.ts)

归档数量题的两个主步骤都收了完整 JSON，旧面板的 798 毫秒平均首 token 等待全来自辅助核验。原生主步骤采用现有 SDK 的流式聚合器采集首个有效增量及用量，仍将组装并校验完成的消息交给业务。容量检查与实际发送使用同一传输形式。定向真实模型用例须同时验证数字答案、主步骤的首 token 样本和原件复算，非流式历史样本保留未知。[数量题基线](../../.tmp/conversation-runtime-metrics-20261202/live-20a6f6d/summary.json)

完整响应到达后原件写入失败，也能证明传输已结束且已收到响应。两项计数应分别为一，传输失败次数为零，缺少原件的用量继续标为未知。[归档写入失败基线](../../.tmp/metrics-parity-20261202/receipt-before.json)

邮件回放中有三次模型请求了未声明的工具。Runtime 已向模型交付配对的拒绝结果，原采集位置却只覆盖七次调用中的四次。工具的逻辑区间须覆盖这种已处理的拒绝，从处理开始到拒绝结果就绪。其物理执行次数为零。用同一邮件重放验收七个区间，另用缺少时钟的历史归档确认不会补造耗时。[基线回放](../../.tmp/metrics-parity-20261202/tools/email-68aade1/admin-turn.json)

下一请求原件可读且能够确认某次工具结果未纳入时，该结果对下一请求贡献零个字符。若原件缺失或关联不明确，字符数未知。用邮件的三个并行工具分别验证原请求、已知未纳入、缺少原件三种情况。

若补充输入恰好与终态提交同时到达，Runtime 会先保留原步骤再尝试提交。按调用身份重复交付同一工具区间应当幂等，未结算区间只允许在原起点上补记结算，互相冲突的已结算事实应当拒绝。用同一邮件快照的重复提交验收此边界。

跨轮对照另保留主步骤自身的累计输入、输出及缓存命中率。时间同时观察受理至终答、首个主步骤至末步关闭、各主步骤之间的空档，均使用可比较的起止记录。评测读取 Harness 费用时按上游重试事件切分尝试，同一尝试的重复结算只保留一次，另列独立压缩调用。[统计页的轮次汇总](../../evals/agents/deepseek-harness/packages/experimental/client-ui-stats/src/client/stats-aggregate.ts) · [用量验收样本](../../.tmp/metrics-parity-20261202/usage/acceptance.md)

## 部署与撤回

新部署使用空数据库及新的模型原件目录。旧运行归档保留为历史证据。固定样本上发现重复计费、越权读取或查询引发业务执行，即撤回对应发布，使用原版本及对应的原存储。读端指标由公式与已封存的输入重算。[定向验收记录](../optimization/completed/conversation-runtime-metrics.md)
