# 按模型步骤查看工具调用

问题 `CONVERSATION-STEP-TOOL-OBS-001` 已关闭。开发者可以按 Turn 和主模型步骤一次查询原工具调用、网关尝试、已提交回执和下一步请求里的配对结果。早期邮件样本的第 5 步需要跨四份记录手工关联，原调用 ID 末尾 `7cdc`、`7cdd`、`7cde` 分别对应邮件搜索、记忆图和目录读取。[历史 Turn](../../../.tmp/mcp-tool-contract-20261130/mail-isolation/original-isolated-on-demand/apply-phd-email/personal/turn.trace.json)

## 接入和归属

Web 和离线入口复用同一投影。Journal 负责原步骤与回执归属，Gateway 负责实际尝试，PostgreSQL 只读批量提供允许的审计字段。来源在派发时随原调用绑定，恢复沿用已记录来源。确认的工作区清单同时留存各项稳定物理绑定，查询用其核对网关记录。借鉴 DeepSeek Harness `841f76d3c519` 的发起事件关联和读侧统计，沿用本仓库已有两份事实记录。[决定](../../adr/0063-conversation-step-tool-observability.md) · [现行契约及离线入口](../../topics/observability-governance.md#13-按模型步骤查看工具调用)

## 验证

本轮基于 `4aab772` 及随后留在工作树的工具步骤装配改动。验收用新格式空库和独立归档，旧样本提供真实调用及例证。步骤观测回放不衡量模型任务完成质量或排障耗时。

| 边界 | 新格式证据 |
| --- | --- |
| V1 邮件三条调用 | 用原模型回复回放邮件任务前五步，生产 Web、Journal 和实际 PostgreSQL 写出新记录。第 5 步三行保持顺序和完整原 ID，每行一次尝试，有已提交成功回执和第 6 步配对结果。耗时逐条等于审计值，在线与离线结果一致。 [回放](../../../.tmp/obs-20261201/positive.json) |
| V2 混批与撤权 | 合法查询执行一次，非法参数保留原 ID 并零派发。同批尚未开放的查询保留为未声明。执行前撤权和同名换 Schema 都零远端调用。 [回放](../../../.tmp/obs-20261201/negative.json) |
| V3 尝试数及部分证据 | 一个已结清的可重试调用产生一条逻辑记录和两次尝试。隐藏一条审计仍可见回执，尝试数未知。隐藏回执则保留网关事实。审计不可用只影响审计栏。 [重试](../../../.tmp/obs-20261201/retry.json) · [缺件](../../../.tmp/obs-20261201/positive.json) |
| V4 步骤归属和原件缺件 | 同一 ID 先拒绝后执行，两步结果独立，相同 ID 的运行时调用被排除。移去下一主步骤、移去完整配对交换、缺原件及摘要失配均返回各自状态。原生交换不允许缺一项配对结果。 [请求反事实](../../../.tmp/obs-20261201/positive.json) · [ID 复用](../../../.tmp/obs-20261201/negative.json) |
| V5 权限与重复读取 | 普通 owner 审计读次数为零，管理员每次只批读一步。被拒绝入口返回 403，其他主体和不存在的 Turn 均返回 404。无监听及重复步骤通知下读取结果相同，Journal 修订和派发数保持一致。拒绝路径未调用持久策略审计。 [在线与离线读取](../../../.tmp/obs-20261201/positive.json) |
| V6 持久恢复与新格式 | 空库拒绝缺模型调用身份的模型来源行，管理员列表和日志均采用 `origin`。工作区四个重启窗口保留原来源，已有回执零新增写入，丢失终态时不重发。真实 Web 审批也通过，移动一次且审计关联原模型调用。Artifact 和 Bash 分别回放三个恢复位置，实际进入网关时沿用原来源。 [空库审计](../../../.tmp/step-tool-audit-probe-1201-result.json) · [重启](../../../.tmp/step-tool-observability-v6-20261201/workspace/report.json) · [真实审批](../../../.tmp/obs-20261201/ws/report.json) · [Artifact](../../../.tmp/step-tool-observability-v6-20261201/accepted-artifact-origin.json) · [Bash](../../../.tmp/step-tool-observability-v6-20261201/frozen-bash-origin.json) |

复查用 `.venv/Scripts/python.exe` 运行 `.tmp/obs-20261201/replay.py`、`scripts/check_layers.py`、`scripts/check_dev_spec.py`、`-m ruff check --select F401,F811,F821 src scripts`、`-m compileall -q src scripts`，并执行 `git diff --check`。工作区真实用例使用 `-m evals.Toolathlon.workspace_case --scenario approve`。

## 保留的取舍

邮件复放仅使用归档 `raw` 时缺少原内容和已结构化字段，Gateway 正确返回结果校验失败。复放随后从同一原回执恢复完整 MCP 响应。只用最后一次相同用户文本定位下一请求会误认合成步骤消息，现行读侧在无法确定位置时报告证据不足。重复或缺失的审计只展示可证行，未证的总次数保持未知。保留旧版原件作历史证据，部署使用新存储。

若后续真实轨迹复现错步、越权、重发工具或查询写入，按原验收项重新打开。暂停接入时原版本继续配其原存储。[撤回决定](../../adr/0063-conversation-step-tool-observability.md#取舍与撤回)
