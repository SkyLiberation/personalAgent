# BrowseComp-Plus 773 同预算复跑

2026 年 11 月 26 日，双方从新会话各执行一次原题 `773`。两边实际使用 64 个模型步骤、800 万累计 token、32,768 单次输出 token、无限工具总次数和单工具并发。两边继续使用 `MiniMax-M3.1-Flash`、固定 8B 检索后端及同一上游评分器。本 Agent 关闭 Goal。

| Agent | 模型步骤 | 工具调用 | 累计 token | 结果 |
| --- | ---: | ---: | ---: | --- |
| 本 Agent | 46 | 90 | 8,316,624 | 触发累计 token 上限，返回 `limitation`，评分记录为 `no_final_answer` |
| DeepSeek Harness | 40 | 74 | 4,114,309 | 提交最终答复，官方评分通过 |

工具调用计入失败回执。两边各有 89 次和 68 次调用成功返回。本 Agent 在最后一次已发出模型请求结算后越过 token 上限，后续按预算结束。DeepSeek Harness 部分工具调用遇到语料端错误，恢复检索后完成。归档显示预算匹配，双方均获得语义评分的题目数为零。

先前启动的扩预算诊断只为本 Agent 设置累计 token 上限。本 Agent 遇到 600 秒 HTTP 读取超时，DeepSeek Harness 在第 41 步交付并通过评分。该轮单独归档。新配对把两边的传输等待设为 1,800 秒，并应用共同的步骤和累计 token 预算。两个独立试次的停止位置反映各自实际搜索和交付过程。 [先前诊断评分](../../../.tmp/browsecomp-plus-2026-11-26/grade-expanded-budget-773/summary.json)

[预算一致性要求](../../../evals/TEST_LIMITS.md) · [复跑入口](../../../evals/BrowseComp-Plus/README.md#773-扩预算复跑) · [采集计划](../../../.tmp/browsecomp-plus-2026-11-26/run-paired-budget-773/plan.json) · [本 Agent 轨迹](../../../.tmp/browsecomp-plus-2026-11-26/run-paired-budget-773/773/personal/turn-trace.json) · [DeepSeek Harness 轨迹](../../../.tmp/browsecomp-plus-2026-11-26/run-paired-budget-773/773/deepseek/turn.json) · [预算回执](../../../.tmp/browsecomp-plus-2026-11-26/run-paired-budget-773/773/deepseek/runtime-records/effective-budget.json) · [评分汇总](../../../.tmp/browsecomp-plus-2026-11-26/grade-paired-budget-773/summary.json)
