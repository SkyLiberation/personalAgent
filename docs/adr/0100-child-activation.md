# ADR 0100　子会话按并发名额接纳，父子独立计量

2026-12-18 接受设计。调整 [ADR 0064](0064-continuable-agents-and-background-results.md) 的委派接纳与 [ADR 0088](0088-budget-plugin.md) 的 B4。直接替换内部配置、日志和交回协议，不迁移旧数据。

## 依据与目标

用户要求移除每次子激活的累计 Token 和决策步数限制。[MS-12](../problems/MS-Eval/README.md) 关闭预算插件后，`canvas-grade-summary` 仍有 6/11 次子激活在 6 至 20 步、3,161,752 至 3,467,123 token 时返回限制。旧执行策略把接纳时的固定预留当作子轮上限，在下一步前拦截。原题超时，解除拦截能否使工作簿交付仍待观察。单次请求窗口和输出检查保持原样。

## 参考与取舍

2026-12-18 核对 MS-Eval 固定的 DeepSeek Harness 源码 `da0d9842537f4ce472691d53ad9467eaa5a0b0a8`。MS-13 当时选择进程内 spawn、深度 1、并发 2，覆盖上游默认并发 8。[管理器](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/subagent/src/manager.ts#L900) 从根池取得[激活名额](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/subagent/src/activation.ts#L29)，结束后释放。[子会话](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/subagent/src/child-agent.ts#L100) 继承的 maxTokens 由[模型适配器](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/llm/llm-pi-ai/src/adapter.ts#L497) 用于单次输出。MS-13 当时的评测扩展独立按树汇总，在新步骤和工具前检查。这里只采用指定实现的这两项机制，未做跨框架优劣比较。

## 契约与架构复审

MS-15 依据用户指定的 DSH [默认值](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/subagent/src/index.ts#L201) 将 [DeferredWorkConfig](../../src/personal_agent/kernel/config_models.py) 的并发子会话默认值从 2 调至 8。MS-14 的运行计划和原默认值均为 2，单改评测无法改变产品默认值。现有接纳检查和本地执行池共用该字段，显式部署值仍优先。后台作业、授权、截止和可选的累计激活预算独立。更多同时在途的请求可能提高资源峰值，部署可显式调低。用历史委派回放核对第三个成员在默认和显式限制下的接纳差异，按[单题复测](../../evals/MS-Eval/README.md#默认子会话并发复测)核对实际用量与交付。显式限额失效或突破名额时撤回默认值调整。

- C1　Web 经 Agent 工厂打开子驱动时核对有效激活。保留原父任务、会话、租约、路径唯一写者、并发、截止、取消和嵌套委派限制。Journal 写事务接纳名额，接收终态回执时原子释放并去重。保留作业占位和迟到结果规则。删除固定配额、成员轮数配置及跨 PostgreSQL 回传计数的独立结算路径。四个评测宿主同步移除配置。
- C2　2026-12-24 更新。DSH `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b` 在 [子 Agent 装配](../../evals/agents/deepseek-harness/packages/subagent/subagent/src/child-agent.ts) 继承模型参数和委派深度，[Bash 执行器](../../evals/agents/deepseek-harness/packages/shell/bash-local/src/index.ts) 按调用计算超时。在这两条路径没有父子合并扣减。按本次需求撤销整树累计规则。每个会话按自身授权历史计算 Bash 秒数。启用 [预算插件](../../src/personal_agent/plugins/interaction/budget.py) 的运行只计本轮模型步数和 token。原任务的后台结果轮继续使用该任务剩余额度。父轮仍负责并发名额、激活次数、截止时间及写入授权。交回通知决定名额释放，不再抄录子轮用量。
- 反例与验收见 [ADR 0118](0118-session-transactions.md)。同一配置允许并行会话的合计消耗增加。宿主与评测器仍可独立控制总时长，取消父子合计不放宽权限。以下较早的整树测量仅作历史记录。
- C3　策略在步骤和物理发送前核对余额，token 用完后拒绝工具派发。已放行的并发请求可能越过阈值，执行期间不抢占。既不为成员预切固定份额，也不保证父级一定有剩余步骤。只删除配置会让运行中的兄弟会话互相看不到消耗，仅在完成时记账也会漏放。采用事务内按需读取，代价随活跃成员增长。模型继续自主决定委派、行动和交付，不更改提示、评分器或完成条件。

MS-17 按用户要求对齐 DSH 的[默认输出行为](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/llm/llm-pi-ai/src/adapter.ts#L398)。MS-15 的 personalAgent 全部 275 个请求都显式限制输出 32,768 token。普通决策没有适用的单次限制时，资源策略返回空值。发送层不从容量档案补写上限。子激活和结果轮各按适用的有限余额收紧。授权与发送沿用同一有效值，累计计量和截止独立。

模型服务可能选择更大或更小的输出。容量预留继续用于本地窗口检查，不能保证服务端实际输出不超预留。按[单题规格](../../evals/MS-Eval/README.md#dsh-原生单次输出复测)检查实发参数、主子请求、用量和交付。若显式限制或窗口检查失效则撤回。

## 验收与撤回

1. C1、C2 复用 [.tmp/ms-idle-1218/target/canvas-grade-summary](../../.tmp/ms-idle-1218/target/canvas-grade-summary/) 的完整阶段记录各一次。日志 sessions.sqlite3 的 SHA-256 为 `f8d7856d93b90d87bd803a8037a0bac6d2f1d078b6e25b103126350c22d9b7e2`。在隔离目录按原身份重放准入和用量，固定时钟在有效期内。无插件时 6 次旧拦截均应允许继续，旧配置拒绝。核对两名并发、超额拒绝、名额释放、重复交回和恢复。用相同轨迹在整树 token 或步数耗尽时检查父子拒绝，以及余额充足时的放行。零新模型调用，仅证明本地边界。
2. C1 至 C3 从正式 MS-Eval Web 入口运行同一题一次，使用原模型环境、原题及评分器、`--no-budget`、并发成员 2、单次输出 32,768、流式空闲 300 秒、观察 1,800 秒。历史约 2,765 万 token，保留原服务恢复，不补采。核对调用、超旧限后的下一步、回送及实际终态。没有触发的路径单列。整题按交付和上游评分独立报告，不声称质量收益。
3. 运行层级、未定义符号、配置和文档检查。若旧限制仍生效、存在重复扣费、越权或漏放，停止相关实现的准入，按原轨迹重新核对。验收不覆盖旧数据、外部提供方内部消耗或发布资格。

## 实际结果

**取消独立累计配额的检查点通过，单题交付失败。** [MS-13](../../.tmp/child-1218/audit.json) 的 3 次激活越过原 token 上限并继续执行。没有单次激活达到 64 步。两次后续失败有服务方上下文窗口拒绝记录，属于单次容量问题，本轮不改窗口或压缩策略。保留并发和共享计量决定。关闭预算时，成本可持续增长至截止。

[隔离回放](../../.tmp/child-1218/replay.py) 首次把同一子会话的新激活误当作第三个成员，改用原轨迹的第三个不同会话。[结果](../../.tmp/child-1218/replay.json)显示 6/6 处原拦截可继续，9 条交回去重，两个名额占满时拒绝新成员。用父轮和两个成员已提交的 8,311,733 token、61 步分别设置整树阈值。父、子在对应阈值拒绝，留有余额时放行。交回、重复交回和重新打开日志后用量一致，未安装插件的子级仍受根预算约束。旧配置、旧预留结构均拒绝。

真实运行使用[原始代码身份](../../.tmp/child-1218/target/plan.json)。启动后复核收窄了普通主请求的输出参数改动，整理余额计算和校验说明。[最终源码差异](../../.tmp/child-1218/verified-code.patch)配合[新增源码](../../.tmp/child-1218/snapshot/src/)使用。[最终策略回放](../../.tmp/child-1218/final-policy.json)以新运行中三处完整子轮修订为输入，3/3 允许继续，输出上限与实发一致。最终代码未另采整题。对照[变更前快照](../../.tmp/child-1218/before/)共调整 19 个生产和评测 Python 文件，增加 162 行，删除 159 行。未增加运行插件、表或模型阶段。

从仓库根用虚拟环境执行 `.tmp/child-1218/replay.py`、`audit.py` 和 `verify_final.py`。正式入口 `-m evals.MS-Eval.run --agent personal --no-budget --jobs 4 --case canvas-grade-summary` 依次收集、预检和运行，按同一上游用 `-m evals.MS-Eval.summary` 汇总。运行归档校验清单的 SHA-256 为 `32bf14b3b9c2f361699fe4f11cc15b77ec1422b811d0e18db169fd9253b6a042`。

[MS-15 离线回放](../../.tmp/ms-default-1218/replay.json)取 MS-12 同一父任务的 8 个不同成员，逐一预留且暂不结算。默认配置接纳 8 个，显式设为 2 和 7 时分别只接纳前 2 和前 7 个。未回放第 9 个成员。[真实单题](../../.tmp/ms-default-1218/checks.json)两端峰值均为 8。并发配置生效，交付均未通过。
