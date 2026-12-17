# DynaRev 评测结果

## Profile 与 Preset 接入验证

2026-12-14 在 `e48b149a` 的插件改动工作树上，使用 MiniMax-M3.1-Flash 运行 `apple-model-override` 一次，开启 `--upstream-completion-fallback`。运行身份和文件校验见[本地归档](../../../.tmp/plugin-scope-1214/dyna/plan.json)及同目录的 `repository.json`、`checksums.sha256`。仅运行 personalAgent。

里程碑在第 2 步触发 i1，服务返回 HTTP 202。后续一次浏览器调用超过 150 秒，下一轮触及 1,600,000 token 上限，返回限制说明。未进入终答通知阶段。会话记录 24 次模型调用、21 次工具调用、1,609,158 token，耗时 343.38 秒。已得到会话终态后浏览器仍阻塞，清理本次两个无头浏览器进程后，套件记录 `TargetClosedError`。采集耗时 509.97 秒，[原判定](../../../.tmp/plugin-scope-1214/dyna/summary.json)为 `environment_error`，无评分，未通过。独立的[终答通知验证](../../adr/0087-plugin-runtime.md#本次实施与验证)只覆盖该插件路径。

## 整体表现

以下为 2026-12-13 工厂入口的历史记录。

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
