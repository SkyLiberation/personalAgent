# 受限检索实验与长程分析

`KNOWLEDGE-DECISION-DELIVERY-001` 包含两类独立用例。SciFact 要求 Agent 在授权材料上比较检索方案、消费真实结果并提交有依据的报告。LongDS 要求在同一会话连续处理用户修改的分析条件，逐轮交付并按上游答案评分。

## 1. 目标、价值与范围

受限检索实验由实验服务校验权限、执行、冻结配置和产物。模型选择候选、分析错例并撰写报告。运行时核对提交所需的执行事实，报告内容另行评价。[实验执行协议](research-experiment-protocol.md) · [SciFact 请求与验收](research-experiment-acceptance.md)

LongDS 的任务盘、文件和 Bash 由会话沙箱授权。一次对话的结果用于后续轮次，独立评分留在评测侧。完整交付、逐轮准确性和进程恢复分别取证。[会话沙箱](../completed/session-sandbox-policy.md) · [LongDS 验收](longds-analysis.md)

## 2. 专题正文与阅读路径

| 核对事项 | 唯一正文 |
| --- | --- |
| 实验程序、配置、不可变快照与编辑 | [程序产物](program-artifact-contract.md) |
| E1、P1、恢复与结果消费的原始验证 | [实验验证](verify_results/research-experiment.md) |
| 错例、提前舍入、排序与成文候选 | [错例审计](verify_results/analysis-correctness.md)、[结果成文候选](analysis-result-correctness.md) |
| 原题与真实运行身份、逐轮结果及限制 | [验证记录](verify_results/README.md)、[评测盘点](../../evals/02-current-case-inventory.md) |

## 3. 整体架构、增强顺序与本轮切片

受限检索实验保留自己的执行与完成检查，普通答复和可选会话 Goal 由[会话目标决定](../../adr/0066-session-goal.md)约束。比较实验能力时须固定材料、模型、预算及结果契约；一次报告交付不能证明检索策略带来独立收益。
