# DynaRev 评测结果

## 整体表现

| 指标 | personalAgent 插件配置 | personalAgent 终答通知 |
| --- | --- | --- |
| 用例 | `apple-model-override` | `apple-model-override` |
| 抽查覆盖 | 1/1 | 1/1 |
| 结果 | 完成改题，判定正确 | 通过，补充 1 次 |
| 生成侧模型调用 | 15 | 16 |
| 已记录 token | 649,213 | 772,416 |
| 采集命令耗时 | 232.88 秒 | 254.56 秒 |
| 运行标识 | `dyna-ready` | `dyna-hook` |

里程碑触发补充输入 i1，服务返回 202，12 步完成。未启用可选的终答前补发。

[配置与统计口径](../../evals/README.md#插件接入验证)。本地记录在 `.tmp/eval-plugins-1213/dyna-ready/personal-agent/result.json`。

右列启用 `--upstream-completion-fallback`。里程碑已投递 i1，终答通知返回一次 HTTP 204，未重复投递。原始记录在 `.tmp/eval-plugins-1213/dyna-hook/personal-agent/result.json`。
