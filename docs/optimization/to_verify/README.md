# 待验证优化方案

候选正文记录问题、依据、已接入部分和剩余判据。[完成记录](../completed/README.md)按已解决的问题索引，正式成绩由[评测盘点](../../evals/02-current-case-inventory.md)维护。

## 近期候选入口

| 用户或开发者要解决的问题 | 设计与验证 |
| --- | --- |
| 如何把未来工作按时投递到目标会话 | [定时任务与 Gaia2 Time](conversation-schedule.md) |
| 长任务怎样自动续轮，何时接受新输入 | [会话 Goal](analysis-goal-maintenance.md)、[会话收件箱](session-input-inbox.md) |
| 子 Agent 如何续发，后台 Bash 如何跨轮回报 | [委派与父会话](continuable-agents-and-background-results.md)、[后台作业](background-jobs.md) |
| 工具已提议但派发前耗尽预算，后续消息怎样接续 | [工具预算与轮次接续](tool-budget-turn-continuation.md) |
| 怎样定位一轮执行、恢复页面并按原任务查全交付 | [会话观测](session-observation.md)、[跨轮交付与历史追溯](task-outcome-evidence.md) |

## 按问题找方案

| 工程问题 | 正文 |
| --- | --- |
| 拆分会话 Journal 后，哪些真实执行检查点仍需回放 | [主循环与 Journal](conversation-loop-boundaries.md#拆分-conversation-journal-的职责) |
| 工具专属规则怎样从主循环迁回工具，哪些批次与恢复场景尚缺原件 | [工具扩展与主循环解耦](conversation-tool-contributions.md) |
| 会话控制如何逐项派发，无人值守时怎样限定流程动作 | [会话控制工具](conversation-control-tools.md) |
| 是否需要每步发送相同的 Skill 目录 | [Skill 目录复用](skill-catalog-history-reuse.md) |
| Web 实例如何识别 owner 和调用者 | [Web 身份](web-owner-identity.md) |
| 模型调用失败时怎样确定传输阶段和可用诊断 | [Provider 失败诊断](model-provider-diagnostics.md) |
| 策略审计故障如何与实际读取隔离 | [策略审计隔离](runtime-policy-audit-isolation.md) |

## 研究能力专题与验证记录

| 问题 | 正文 |
| --- | --- |
| SciFact 实验如何执行、冻结配置并验收用户报告 | [研究能力范围](knowledge-decision-delivery.md)、[实验协议](research-experiment-protocol.md)、[请求与验收](research-experiment-acceptance.md) |
| 模型如何读写实验程序与 JSON 快照 | [程序产物契约](program-artifact-contract.md) |
| LongDS 连续分析怎样评分，如何定位精度、排序和成文错误 | [LongDS 用例](longds-analysis.md)、[成文候选](analysis-result-correctness.md) |
| 双语提示与模型组合在原题上取得了哪些结果 | [语言与模型配置](prompt-language-selection.md) |
| 查实际输入、执行与评分记录 | [验证记录](verify_results/README.md) |

## 每项必须保留的内容

每个问题在一份正文中记录失败输入、最早责任边界、候选与依赖、已取得的证据、尚缺的验收、预算和退出条件。结论按对应的代码、配置和样本解释。关闭、重开及清理按[目录规则](../README.md)执行。
