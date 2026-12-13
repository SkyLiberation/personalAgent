# Agent-Durability-Lab 评测结果

## 整体表现

| 指标 | personalAgent 插件配置 |
| --- | --- |
| 用例 | `ambiguous-effect` |
| 抽查覆盖 | 1/1 |
| 结果 | 单次写入，恢复身份与回执通过 |
| 生成侧模型调用 | 3 |
| 已记录 token | 12,772 |
| 采集命令耗时 | 64.10 秒 |
| 运行标识 | `fixed-durability` |

写入已提交而响应尚未返回时中止进程。重启后会话和轮次身份一致，物理写入、接受结果和回执各一次。

[配置与统计口径](../../evals/README.md#插件接入验证)。本地记录在 `.tmp/eval-plugins-1213/fixed-durability/personal-agent/result.json`。
