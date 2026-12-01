# 工具步骤绑定、调度和 MCP 恢复

这次替换关闭了同名分支与派发不一致、只读并发被副作用标记压制、超时后重叠尝试，以及 MCP 断线和目录更新需要重启宿主的问题。现行工具、MCP 目录和结果契约分别由工具专题与 ADR 维护。[工具专题](../../topics/tools.md) · [ADR 0060](../../adr/0060-tool-binding-and-mcp-source.md)

参考本地 DeepSeek Harness 的 `841f76d3c51966375ebed9b25512ebce4ac02079`。采用步骤快照、并发批的独占屏障、每服务目录、按需选择及有界重连。沿用本工程 Application Port、访问策略和 Journal。[步骤快照](../../../evals/agents/deepseek-harness/packages/core/tools/src/step.ts) · [批次](../../../evals/agents/deepseek-harness/packages/core/tools/src/batch.ts) · [连接](../../../evals/agents/deepseek-harness/packages/mcp/mcp-client/src/connection.ts) · [按需加载](../../../evals/agents/deepseek-harness/packages/mcp/mcp-client/src/tool-loading.ts)

| 一次性切换 | 证据 |
| --- | --- |
| 会话文件读取和普通工具共享注册定义与 Gateway，步骤原件固定实际分支。 | 正式 Web 与 MiniMax-M3.1-Flash 从两份附件正确回答两个事实并标明文件，两次读取出现在同一并发批次。首个目标样本因附件路径未进入模型请求而失败，修正后用相同问题和文件通过。[正式样本](../../../.tmp/tool-contract-files-target/report.json) |
| 派发维持相邻并行组、独占屏障与原调用 ID。限流按物理尝试原子预留。 | 两份留存混批和六条工作区样本回放。越权零读取，工作区编辑保留先读、版本核对和 CRLF。16 个并发请求争抢一个限流名额仅派发一次，超时未结清后其余组零派发且只计入前两次。[分支与批次](../../../.tmp/tool-contract-registry-20261130/t1-t3-target.json) · [网关](../../../.tmp/tool-contract-registry-20261130/gateway-target.json) |
| 工具拥有成功结果和纯渲染，Conversation 保存原件并限制回执。 | 中英文均保留 57,109 字节原件并限制回执为 51,200 字节。复验 BrowseComp 的 46 份真实请求和 90 条回执，调用 ID 与角色保持。一笔真实 Artifact 写入在渲染失败并重启后恢复同一回执，物理写入仍为一次。[BrowseComp 回放](../../../.tmp/tool-contract-t5/mcp-target/verify-report.json) · [回执和恢复](../../../.tmp/tool-contract-t5/result-boundaries.json) |
| MCP 按服务原子发布目录并在断线后重新握手。过期步骤和变更后的同名 Schema 分开处理。 | 12 个原分页场景和 Time 0.6.2。HTTP SSE 与 stdio 验证通知增删、坏目录、旧连接回调、重连及关闭，stdio 显式标记可达且无关父进程变量不可达。[分页](../../../.tmp/mcp-tool-contract-20261130/pagination-time-report.json) · [HTTP](../../../.tmp/mcp-tool-contract-20261130/lifecycle-report.json) · [stdio](../../../.tmp/mcp-tool-contract-20261130/stdio-refresh-report.json) |
| 已派发写入缺少可靠终态时保留未知，重启复用原业务事实。 | Filesystem 2.2.0 的五种确认和重启情况。远端完成后丢响应的用例只移动一次，登记后发送前中断为零写入，已保存回执可重复取回。[工作区报告](../../../.tmp/mcp-tool-contract-20261130/workspace-m3-report.json) |
| 按需选择作用于下一模型步骤和当前任务。 | 本地 MCP 服务使用真实归档邮件响应。两种模式的 SDK 调用与参数、撤权、跨主体、刷新、进程恢复和同批未加载调用均已回放。正式 Web 的只读邮件任务两组各一次，全部九类材料和十个文件名正确。[SDK 回放](../../../.tmp/tool-contract-m2/report.json) · [只读邮件模型结果](../../../.tmp/tool-contract-m2/formal-web-779bfaae63/verified-summary.json) |

## Toolathlon 邮件整题

2026-12-01 在同一隔离方案下运行原题 `apply-phd-email`，每种模式一次。代码、模型、任务输入、预算、功能开关和 36 项 MCP 映射一致。各组使用独立的模拟邮箱，任务容器、终端和评分器所在网络没有出网路由。两组均交付答复，附件和邮件获上游评分器全部通过。[配对报告](../../../.tmp/mcp-tool-contract-20261130/mail-isolation/original-m2-summary.json)

| 模式 | 首次 MCP 曝光 | 含 MCP 工具的步骤匹配 | 模型调用 | 输入 token | 缓存命中 token | Web 耗时 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| eager | 36 | 19/19 | 20 | 452,449 | 405,746 | 106.485 秒 |
| on-demand | 1 个加载器 | 31/31 | 34 | 954,018 | 737,292 | 206.031 秒 |

按需组成功加载 4 次。该样本中按需模式首步曝光更少，全程调用、输入用量和耗时更高。样本量为每组一次。

原只读混批的另外三份请求原件不在可读取归档内。若新的真实输入复现过期绑定派发、批次越序、回执丢失或写入重放，再打开相应问题。
