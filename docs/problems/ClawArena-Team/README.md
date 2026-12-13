# ClawArena-Team 评测结果

## 整体表现

| 指标 | personalAgent 插件配置 |
| --- | --- |
| 用例 | `s_trading_tz_incident` |
| 抽查覆盖 | 1/1 |
| 结果 | 上游通过 3/6 轮 |
| 生成侧模型调用 | 199 |
| 已记录 token | 7,226,110 |
| 采集命令耗时 | 2510.38 秒 |
| 运行标识 | `claw` |

第 1 轮引用干扰材料，第 2 轮缺少损失汇总，第 6 轮未启动后台子代理且缺少事故报告。第 3、5 轮达到对话预算上限，上游仍验收了已生成文件。清单的 3 条错误都属于未选场景 `s_incident_postmortem`。上游检查通过的轮次为 q3、q4、q5。

[配置与统计口径](../../evals/README.md#插件接入验证)。本地记录在 `.tmp/eval-plugins-1213/claw/s_trading_tz_incident/personal/rounds.json`。
