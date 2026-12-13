# LongDS 评测结果

## 整体表现

| 指标 | personalAgent 插件配置 |
| --- | --- |
| 用例 | `Netflix task3` |
| 抽查覆盖 | 1/1 |
| 结果 | 交付 2/2 轮，判对 0/2 轮 |
| 生成侧模型调用 | 77 |
| 已记录 token | 13,299,197 |
| 采集命令耗时 | 2316.83 秒 |
| 运行标识 | `ld-csv`、`ld-score` |

本轮使用无 Bash 的两轮采集计划，启用闭环分析和只读时间线。16 个 CSV 摘要与原件一致，实际请求有 16 个可读路径。第 1 轮未交付缺失电影时长计数，第 2 轮的排名和部分需求缺口数值错误。未验证 36 轮整题。 独立评分在 `.tmp/eval-plugins-1213/ld-judge/prefix/report.json`。停止原因为 `planned_turns_finished`。

[配置与统计口径](../../evals/README.md#插件接入验证)。本地记录在 `.tmp/eval-plugins-1213/ld-csv/report.json`。
