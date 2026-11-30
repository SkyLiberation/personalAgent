# BrowseComp-Plus 773 工具调用额度复跑

2026 年 11 月 26 日，使用固定语料和相同的 `MiniMax-M3.1-Flash` 对 `773` 做一次新配对。本 Agent 关闭 Goal，正式 Web 进程读取到 `max_tool_calls=null`。原 40 次工具边界已跨过，本 Agent 完成 45 次调用后因累计 token 达到上限返回 `limitation`。

| 运行 | 模型步骤 | 工具调用 | 终态 |
| --- | ---: | ---: | --- |
| 本 Agent，本次 | 24 | 45 | 累计 2,109,776 tokens，返回 `limitation` |
| DeepSeek Harness，本次 | 40 | 74 | 拒绝进入下一步，以 `blocked` 结束 |

本 Agent 的 45 次调用是 40 次搜索和 5 次全文读取，均成功。24 次实发请求均声明了这两个工具。DeepSeek Harness 的会话日志有 74 次工具调用，检索服务记录了其中 72 条回执。两边均未交付完整答复，评分记录为 `no_final_answer`。本次结果与[原五题成绩](2026-11-26-five-questions.md)分别归档。

使用原 `773` 封存轨迹的 40 次已提交用量及两项真实工具动作做额度边界回放。`40` 和 `0` 配置都拒绝这两项普通工具动作。配置 `unlimited` 时放行两项。实时复跑使用当时的工作树。单独变更次数配置的证据来自同一封存输入的回放，实时复跑验证了正式入口能执行超过 40 次的工具调用。

[运行说明](../../../evals/BrowseComp-Plus/README.md) · [额度回放](../../../.tmp/browsecomp-plus-2026-11-26/budget-align-773-replay.json) · [本 Agent 生效配置](../../../.tmp/browsecomp-plus-2026-11-26/run-tool-align-773/773/personal/web-settings.json) · [本 Agent 轨迹](../../../.tmp/browsecomp-plus-2026-11-26/run-tool-align-773/773/personal/turn-trace.json) · [DeepSeek Harness 轨迹](../../../.tmp/browsecomp-plus-2026-11-26/run-tool-align-773/773/deepseek/turn.json) · [评分汇总](../../../.tmp/browsecomp-plus-2026-11-26/grade-tool-align-773/summary.json)
