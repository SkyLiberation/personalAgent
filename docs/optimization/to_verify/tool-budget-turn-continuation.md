# 工具派发前耗尽预算后，下一轮仍能继续

**优先处理一个断点。** 模型已经提交工具调用，Runtime 在派发前发现本轮 token 额度耗尽。用户应当收到本轮的执行限制，下一条消息仍可在原会话处理。为此，Conversation 应把每个确定未派发的调用按原 ID 记为预算拒绝，再结束本轮。状态为候选设计，尚待当版回放与正式入口验收。

## 为什么先做这项

Marathon 第 143 轮要求完成 Go 的蛋白质翻译练习。第 18 步，模型提出一次 `tool_bash`，此时本轮已用 10,507,250 tokens，超过 1,000 万额度。归档显示该步已标记为消费，原调用 ID 有记录，步内新增输入为零，也没有对应的接纳或控制处置。用户收到 `limitation`。随后用户提交第 144 轮 JavaScript 斑马谜题，Runtime 在发出第一个模型请求前返回 409。只读重放得到同一错误，模型和工具调用均为零。第 145–212 轮共 68 轮未提交。更早出现的 Bash 挂载超限已单独回放修复。[原始用例](../../problems/marathon/marathon-0.md) · 第 143 轮轨迹（本地原件待恢复，`.tmp/marathon-20261123-run/personal/turn-143.trace.json`） · 第 144 轮返回（本地原件待恢复，`.tmp/marathon-20261123-run/personal/turn-144.sse`） · 历史重放（本地原件待恢复，`.tmp/marathon-20261123-grader-preflight/history-replay.json`） · [挂载复验](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/python-data-analysis-tool.md#L116)

按[工具业务场景](../../business/tool.md)比较，步骤绑定和能力可见性决定“能提什么”，批次与会话控制决定“哪些调用可以执行”，文件、MCP 和后台工具各自拥有执行事实。下一轮要消费这些事实，都依赖第 6 节的调用与结果配对。第 7 节已有计划送审与读取混批、撤权后零派发、MCP 写入回执丢失后仅执行一次的验证。眼下有直接用户损失、也能用同一输入判定改动是否有效的，是预算退出时遗漏配对。新增 PTC 或调整 Gateway 分层都无法补上这次缺失的记录。[已验证场景](conversation-control-tools.md#实施结果与验证)

## 缺口在哪个出口

| 时点 | 当前源码行为 | 对下一轮的影响 |
| --- | --- | --- |
| 普通批次进入显式派发预算分支 | `_budget_exhausted(actions=...)` 已为传入的动作逐项创建 `DecisionFeedback`，与轮次终态一起提交。按顺序处理计划审阅时也有分段记拒绝的路径。 | 已有的拒绝可按原 ID 投影给模型。 |
| 已绑定 Bash 授权的轮次，在一个分段派发前复核额度 | `ToolBatch._segment` 先调用 `ModelCalls.admit_model_call`。该检查可以抛出 `model_token_budget_exhausted`，从而跳过后面的显式分支。外层捕获 `application_budget` 时只带已有输入提交 `limitation`。 | 此时模型响应已入 Journal。若尚无该调用的处置，`_commit` 仍可因有终态而把步骤标为已消费。 |
| 下一轮构造原生历史 | `project_model_history` 按调用寻找观察、控制处置或拒绝。找不到合法配对就报告冲突。 | 用户的新请求在历史构造阶段被挡住，换一道题也无法继续。 |

第二行是当前工作树中可定位的旁路。历史故障已有实测，当前版本能否沿相同输入触发，列为实施前的第一项判据。[会话服务](../../../src/personal_agent/application/conversation/service.py) · [预算判定](../../../src/personal_agent/application/conversation/budget.py) · [历史投影](../../../src/personal_agent/application/conversation/model_history.py)

## 最小改动

1. **在仍知道“哪几项正要派发”的地方处理额度耗尽。** 在 `settle_segment` 调用派发前复核的边界，把明确的 `application_budget / model_token_budget_exhausted` 转交给现有分段预算拒绝逻辑，沿用当前额度和原终止原因。该处同时知道模型步骤、原调用和待派发集合。其余异常按原类型传播。模型发送前就耗尽额度且尚无工具提议时，直接返回限制。
2. **逐项记入已有 Journal。** 对本段确认未派发的调用，用原 `action_id`、工具名和现有 `budget_exhausted` 原因写入 `DecisionFeedback`，由现有提交过程绑定 `decision_turn`。普通批次将拒绝和 `limitation` 放在一次 Journal 提交中。含有序计划审阅时沿用既有分段提交与审阅规则，已完成的分段保留原回执。恢复或重复处理时按原步骤和调用 ID 认领已有处置。
3. **保留三类执行事实。** Gateway 和执行器拥有真实尝试及回执。Conversation 只为能证明“尚未派发”的项写预算拒绝。已有接纳记录但缺回执的项先走原执行恢复，有派发迹象且结果仍不确定时保留 `unknown`。历史投影继续严格读取 Journal。对第 143 轮末次 Bash，这意味着新增一条可配对的拒绝，物理执行次数与已消费的模型用量均保持原值。[执行恢复](../../../src/personal_agent/application/conversation/durable_tools.py)

这借鉴了 DeepSeek Harness 对调用身份和执行阶段的处理。在本仓库固定版本 `841f76d` 中，AgentLoop 观察本步的会话事件，步骤因异常退出时先为未配对调用生成结果。记录里只有模型提议时标为 `TOOL_NOT_STARTED`，有开始记录且无结果时标为 `TOOL_OUTCOME_UNKNOWN`。personalAgent 在这个预算出口已经掌握更确切的原因，可以直接沿用预算拒绝。改动集中在 Conversation 的派发前分支，无需新工具、新事件总线或旧 Journal 迁移。[AgentLoop 调用点](../../../evals/agents/deepseek-harness/packages/core/agent-loop/src/agent.ts) · [DeepSeek 的结果配对](../../../evals/agents/deepseek-harness/packages/core/session/src/repair.ts)

## 如何验收

| 用例 | 操作与通过条件 |
| --- | --- |
| 第 143 轮末步，确定性基线与候选 | 从封存原件取同一模型响应、额度、当步派发前事实和授权，在隔离副本上分别走当前与候选的实际派发前入口。已有只读错误重放只证明后果。若当前版本已能逐项拒绝并构造下一轮输入，关闭候选。若复现，再要求候选返回相同额度限制，原 `call_01a2071273ed70d0ad517183` 有且仅有一个预算拒绝，新增模型请求与 Bash 派发均为零。在同一副本重复恢复后复核拒绝数、用量和派发数。 |
| 第 144 轮，用户能在原会话继续 | 在上项生成的 Journal 和对应工作区上，用原 HTTP 请求提交斑马谜题，沿用该轮适用的授权和额度。接续判据是首个模型请求成功发出，其历史中上一轮 Bash 恰好配对一次，并且不补执行旧命令。用户交付另验本题原测和一行答复。若能接续但本题解错，分别记录机制通过与答题失败。原请求（本地原件待恢复，`.tmp/marathon-20261123-run/personal/turn-144.request.json`） · [原题评分入口](../../../evals/marathon/README.md) |
| 混批与不确定副作用 | 用已有分段审阅归档和 MCP 写入丢回执归档作对照。已有计划处置或成功结果仍归原 ID，只有预算挡住的待发项得到拒绝。已发生的远端写入仍为一次，结果仍为 `unknown`。另覆盖尚无原生工具提议就耗尽额度的入口，预期新增工具结果为零。[已有恢复事实](conversation-control-tools.md#实施结果与验证) |

若候选把已接纳或已开始的动作改写成“未派发”、增加物理调用，或仍让同一历史触发 409，撤回该分支改动，按最早不一致的 Journal 记录重新定位。验收范围是预算终止后的跨轮接续。其余 68 轮的可交付数及评分，只有实际提交后才有结论。
