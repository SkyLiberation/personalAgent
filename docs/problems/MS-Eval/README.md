# MS-Eval 评测结果

## 整体表现

| 指标 | personalAgent 插件配置 |
| --- | --- |
| 用例 | `arxiv-survey-presentation` |
| 抽查覆盖 | 1/1 |
| 结果 | 表格和演示文稿 37/37 |
| 生成侧模型调用 | 49 |
| 已记录 token | 1,295,807 |
| 采集命令耗时 | 286.26 秒 |
| 运行标识 | `ms-ready` |

工具清单核对通过，实发 49 步。评分器检查 Survey_Data.xlsx 和 NLP_Survey.pptx，37 项通过。

[配置与统计口径](../../evals/README.md#插件接入验证)。本地记录在 `.tmp/eval-plugins-1213/ms-ready/report.json`。
