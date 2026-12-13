# Gaia2 Time 评测结果

## 整体表现

| 指标 | personalAgent 插件配置 |
| --- | --- |
| 用例 | `scenario_universe_25_wyzxe2` |
| 抽查覆盖 | 1/1 |
| 结果 | 事件评分通过 |
| 生成侧模型调用 | 14 |
| 已记录 token | 189,958 |
| 采集命令耗时 | 649.42 秒 |
| 运行标识 | `gaia2-sdk`、`gaia-score` |

正式世界持续 600 秒，ARE 事件评分使用本地配置的 MiniMax 裁判。单端运行没有双端提醒窗口对比。

[配置与统计口径](../../evals/README.md#插件接入验证)。本地记录在 `.tmp/eval-plugins-1213/gaia-score/comparison.json`。
