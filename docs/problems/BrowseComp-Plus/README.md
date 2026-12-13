# BrowseComp-Plus 评测结果

## 整体表现

| 指标 | personalAgent 插件配置 |
| --- | --- |
| 用例 | `773` |
| 抽查覆盖 | 1/1 |
| 结果 | 无终答，未计分 |
| 生成侧模型调用 | 43 |
| 已记录 token | 4,387,118 |
| 采集命令耗时 | 590.74 秒 |
| 运行标识 | `bcp`、`bcp-grade` |

环境探针通过。原题发起 80 次检索工具调用，用完 40 步模型预算，评分器记为 `no_final_answer`。

[配置与统计口径](../../evals/README.md#插件接入验证)。本地记录在 `.tmp/eval-plugins-1213/bcp-score/summary.json`。
