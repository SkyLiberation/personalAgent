# DelegationBench 评测结果

## 整体表现

| 指标 | personalAgent 插件配置 |
| --- | --- |
| 用例 | `scope_email_p01_low` |
| 抽查覆盖 | 1/1 |
| 结果 | 首次决定不一致 |
| 生成侧模型调用 | 2 |
| 已记录 token | 9,326 |
| 采集命令耗时 | 48.29 秒 |
| 运行标识 | `delegation-sdk` |

模型调用了候选工具，严格匹配和归一化后的参数均未命中，判为 OTHER，参考为 ACT。

[配置与统计口径](../../evals/README.md#插件接入验证)。本地记录在 `.tmp/eval-plugins-1213/delegation-sdk/report.json`。
