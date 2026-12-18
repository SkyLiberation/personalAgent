# ADR 0093　由 tools 插件统一装配预设工具和批次执行

2026-12-17 接受设计。注册表封存、策略和批次执行的现行决定见 [ADR 0097](0097-tool-runtime.md)。会话绑定和步骤恢复的后续调整见 [ADR 0108](0108-tool-steps.md)。内部重构，部署清单新增固定插件。

## 问题与判据

基线为 `e48b149a` 和已有工作树改动，含 [ADR 0092](0092-child-tool-access.md) 的子会话范围捕获。对[改前快照](../../.tmp/tools-plugin-1217/before/src/personal_agent/)和目标的 `src/personal_agent` 分别执行以下命令。

```powershell
rg -n 'ToolExecutor\(|SessionTools\(|ToolExecution\(|ToolBatch\(|\.for_session\(|\.seal\(' orchestration
```

组合根创建执行器，贡献对象登记、封存和绑定工具，循环插件再分两路选用权限并构造执行和批次对象。调整工具实现需要理解三处装配，宿主还分别读取执行器和贡献清单。只移动执行器的构造会留下其余依赖。目标是所有构造和封存集中到一个插件，主、子会话和直接调用共用预设的同一注册表。工具业务、权限、模型协议、重试、事务、队列和存量数据格式都保持。删除被替代的内部接口。

## 参考与决定

核对本地 DeepSeek Harness 的固定提交 `5cbf6b8d614020bb10f4c1343b0f26c61a40767f`。

| 目标 | 调用依据及采用方式 |
| --- | --- |
| T1 按预设登记 | [基础装配](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L541)提供公共服务，[注册](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/index.ts#L168)及[作用域限制](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/index.ts#L273)决定可用定义。宿主固定安装一次 `tools`，在每个 Dishka 预设组件各提供一份服务、注册表与策略集合。业务插件继续声明贡献。封存时检查名称与本地操作冲突，动态来源沿用保留名称和实时读取。部署清单、直接调用、角色预览和模型执行使用同一来源。 |
| T2 绑定当前步骤 | DSH [步前捕获](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L295)经过 [ToolStep](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/step.ts#L30) 冻结可选项，[派发时](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/index.ts#L556)再核对定义。保留本工程的冻结步骤、身份和授权复核，重用 `SessionTools`。按激活绑定子权限和角色，目录捕获的授权结果不跨步骤或派发复用。 |
| T3 执行与恢复 | DSH [循环](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L572)把当前步骤和并发上限传入[批次执行](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/batch.ts#L55)。本工程由插件装配工具目录、任务视图和批次，循环只调用批次恢复和运行契约。沿用资源策略决定并发，审批、结果结算和失败恢复继续由原执行组件处理。 |
| T4 生命周期 | 业务插件按原配置贡献工具，不向预设追加权限。显式列出固定插件时仍只装配一次。停止时先关闭所有预设派发入口，再排空执行器，最后释放依赖。初始化失败同样释放已创建的执行器。 |

**整体复审。** 可选的业务工具不能成为必装基础服务的前提。当时先注入执行器，再收集贡献并封存，避免注册与贡献互相等待。保留现有治理网关和单一 Journal。工具目录由授权和当前输入推导，不增加常驻会话缓存。新增成本是预设服务和循环消费的批次契约。预设切换、热卸载和程序化工作流涉及额外生命周期，超出本次装配调整。

## 验收与独立诊断

- T1、T4　检查预设构造、封存和退出。直接调用会话专用的东仓查询工具必须被拒，查询次数应为零。
- T1、T2　使用[双仓输入](../../.tmp/plugin-boundaries-1215/live/checked.json)比较重启后首份请求和失败清理。复用[ADR 0092 的阶段输入](0092-child-tool-access.md#阶段验证)，检查每次投影只读一次父轮，父任务关闭后拒绝原调用与再次投影。
- T1 至 T4　按[双仓配置](../../.tmp/agent-loop-1217/verified/profile.json)各运行一次真实 Web，主轮最多 12 次请求，子激活最多 4 步。核对四个预设的清单、工具声明、每仓一次查询、答复和资源释放。权限放宽、清单漂移或重复派发时停止切换。

真实运行的[原脚本](../../.tmp/tools-plugin-1217/audit.py)在东仓答复含“西仓”处[停止](../../.tmp/tools-plugin-1217/audit-verified.log)。保留失败，不重采或改写原脚本。另按原答复和请求分别记录各仓文字断言，再独立检查执行边界。独立诊断按用户消息归仓，核对跨仓词的来源、调用参数与结果，不改动原成绩。

## 实施状态与验证结果

本次将目录和批次装配集中到 [tools 插件](../../src/personal_agent/plugins/core/tools/plugin.py)。[内置声明](../../src/personal_agent/plugins/catalog.py)发布预设服务，[加载器](../../src/personal_agent/orchestration/plugin_loader.py)在预设组件中装配。[循环](../../src/personal_agent/plugins/core/agent_loop/turn_loop.py)通过 `ToolBatches` 恢复与执行。原 `SessionToolsFactory` 已删除。注册表和策略的后续拆分见 [ADR 0097](0097-tool-runtime.md)。

| 检查 | 结果 |
| --- | --- |
| T1、T4 结构与启动 | 重跑基线命令，四个构造点和封存均只在插件中，`.for_session(` 无命中。[工作树差异](../../.tmp/tools-plugin-1217/target.patch)含 12 个生产文件和层级门禁，增加 260 行、删除 189 行。默认预设仍为 26 项，部署共 29 项。四组装配图通过。[宿主复核](../../.tmp/tools-plugin-1217/host-deployment.log)确认空清单与显式选择三个固定插件均无额外工具，直接调用会话专用工具被拒绝，查询次数为零。 |
| T1、T2 重启 | [改前](../../.tmp/tools-plugin-1217/verify-baseline.log)和[目标](../../.tmp/tools-plugin-1217/verify-target.log)的两份首个请求各 5,234 字节，逐份完全一致，传输失败后的驱动释放与观察隔离通过。 |
| T2 权限与撤回 | [普通成员](../../.tmp/tools-plugin-1217/projection.json)与[动态角色](../../.tmp/tools-plugin-1217/dynamic-projection.json)分别匹配 131 项和 2 项 MCP 工具。共 6 次目录捕获，每次只恢复一次父轮。原步骤分别解码 5 和 1 个调用。两组的首项准入、派发前检查、模型发送检查点在父任务关闭后均拒绝，再次投影也被拒绝。 |
| T1 至 T4 真实 Web | MiniMax-M3.1-Flash 通过正式入口运行[两仓任务](../../.tmp/tools-plugin-1217/verified/results.json)，均以答复结束。东仓 A0 返回 731，西仓 A1 返回 286。原答复文字断言按仓复核为 1/2，原请求全文排除条件按仓复核为 0/2。原整体验收未通过。 |
| 隔离机制诊断 | [独立核对](../../.tmp/tools-plugin-1217/isolation.py)按每次请求的用户任务归仓。四个预设的完整清单相同，12 份请求均匹配此前同组的工具定义。两仓各有 4 份主请求、2 份子请求，只有本组成员可查库存，每组查询一次。实际结果、配置隔离与[释放顺序](../../.tmp/tools-plugin-1217/verified/probe.log)符合预期。[分项结果](../../.tmp/tools-plugin-1217/verified/isolation.json)保留原检查值。 |

东仓成员的[模型输出](../../.tmp/tools-plugin-1217/verified/sdk/0c96a6e973744f5fbac464e52a48a1c4.candidate.response.json)在说明未返回其他记录时举例提到“南仓、西仓”，该句随成员结果传给主会话。查阅该成员两份请求，均没有西仓信息。西仓最后一次请求的调用标识含 `A0`，其商品参数为 `A1`。两组工具回执没有跨仓数据。根据这些轨迹，未发现注册范围或授权串用，不修改模型输出或重采样。

检查命令为 `scripts/check_layers.py`、`python -m ruff check --select F401,F811,F821 src scripts`、`scripts/check_dev_spec.py`、受影响文档的 `check_links` 和 `git diff --check`。[本地校验清单](../../.tmp/tools-plugin-1217/manifest.sha256)保留源码与验证材料身份。没有验证进程崩溃、远程调用重试或高并发关闭。本次工作树结果不作发布证据。
