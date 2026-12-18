# ADR 0108　工具插件管理会话绑定和步骤声明

2026-12-18。派发边界后续由 [ADR 0116](0116-tool-dispatch.md) 更新。调整 [工具装配](0093-tools-plugin.md)、[执行扩展](0097-tool-runtime.md)与[循环插件](0107-agent-loop.md)之间的内部契约。保留工具声明、权限、执行顺序、持久化格式和正式接口，直接删除旧装配方式。

## 问题与判据

在 1701b38d 加[改前工作树](../../.tmp/tools-1218/before/personal_agent/)和目标版本的 `src/personal_agent` 下执行以下命令。主循环穿过批次找到任务再取得会话工具，还要提供执行器查询方法。模型决策器自行拼接步骤、投影和控制调用恢复。请求构造器读取内部处理器。修改一次工具绑定需要同步改动这些调用方。

```powershell
rg -n '\.executor\.|batch\.task|task\.tools|task_turns=' orchestration/agent_loop.py
rg -n '\.handlers\.|ToolStep\(|control_binder|def bind_control' application/conversation/model_decision.py application/conversation/decision_request.py
```

改前[委派](../../.tmp/tools-1218/isolation-before.log)和[规划](../../.tmp/tools-1218/combined-before.log)阶段回放在模型发送前失败。当前输出上限允许省略，容量记录要求显式保留 `requested_output_tokens=None`。[尝试合并](../../src/personal_agent/capabilities/contracts/model.py)递归排除空值，导致[历史修订校验](../../src/personal_agent/application/conversation/model_history.py)缺少必填字段。独立修复只在顶层跳过未观察的字段，保留完整子记录和冲突校验。沿原入口重放，确认请求发出且无上限时仍省略输出参数。以修复后代码为工具重构基线，分别记录差异。

## 参考与决定

本地 DeepSeek Harness 固定在 `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。[基础装配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L535)安装工具服务。

| 环节 | DSH 源码 | 本工程决定 |
| --- | --- | --- |
| 会话 | [按作用域注册和限制](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/tools/src/index.ts#L273)，[按 Agent 解析](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/tools/src/agent-tools.ts#L20) | 每个驱动从同一工具插件取得会话工具与批次入口。父子授权仍在外层装配，工具插件提供查找能力。保持每次投影和执行前复查。 |
| 声明 | [步前捕获](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L295)，[步骤索引](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/tools/src/step.ts#L17)保存有序声明并按名核对身份 | `ToolStep` 统一管理本步声明索引、分支选择和控制绑定。新请求只捕获可处理的声明。恢复使用封存请求，不能用当前目录重做筛选，也不能令同名新工具接管原请求。 |
| 执行 | [循环提交批次](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L572)时传入原步骤。[服务](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/tools/src/index.ts#L556)核对在册定义，[执行管线](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/tools/src/pipeline.ts#L198)检查可用性 | 请求记录保留原绑定，解码时按原声明生成提案，已结算控制只恢复身份。继续由现有准入、网关和批次执行器复核当前授权、实现绑定和执行事实。 |

仅包装现有解码函数会留下两处步骤构造。仅使用内存对象身份无法跨进程恢复。保留原请求作为唯一持久来源，每次解码重建只读索引，不另建会话缓存。

## 验收计划

对照已归档的主子委派、规划、历史与限流恢复请求。检查工具名称、参数、回执归属、重试原件与历史隔离。真实 Web 双仓用例使用 MiniMax-M3.1-Flash，预期 A0 东仓 731、A1 西仓 286，各由对应成员查询一次，主会话看不到库存工具。另用真实 Web 方案审阅核对 `exit_plan_mode`，要求只提交一份待审方案，提交记录与工具调用 ID 相同，审批前不发起业务操作。分层检查防止外层重新访问内部处理器。若声明、授权、拒绝或恢复出现非预期差异，先定位责任，无法保持则撤回对应改动。

## 验证结果

[容量记录修复](../../.tmp/tools-1218/capacity.patch)涉及 1 个文件，新增 2 行、删除 1 行。规划和限流恢复各 2 个会话的请求均未声明上限，SQLite 修订保留显式空值。委派轨迹还包含 32,768 的明确上限，子会话按此保存。未改预算或提供方选项。

以[修复后的源码](../../.tmp/tools-1218/base/personal_agent/)为基线，[工具改动](../../.tmp/tools-1218/tools.patch)涉及 11 个生产文件，新增 145 行、删除 138 行。两条源码检索命中行从 4、5 降到 0、0。删除 `TaskContext` 对工具的依赖和单独的控制绑定回调，任务历史函数由请求和批次复用。增加 `BoundTools` 显式交付两个入口，每个步骤建立一份按名索引，声明身份检查从遍历改为按名查询。[分层检查](../../scripts/check_layers.py)限制循环、模型决策与请求构造器直接导入工具实现。

| 验证范围 | 结果 |
| --- | --- |
| [归档输入对照](../../.tmp/tools-1218/compare.py) | 规划、主子委派、限流重启和历史续轮共 4 组，12 对实发请求逐字节相同，22 份请求记录的版本分布一致。截获请求后按计划拒绝继续发送。限流恢复没有混入迟到的输入。 |
| [部署和执行策略](../../.tmp/tools-1218/scopes-after.log) | 缺根和双根被拒。注册、限制、撤销、重挂的通知顺序一致。启用限流时拒绝第二次调用。1,853,056 字节的归档结果在两种配置下都限制为 51,200 字节内联内容，只有启用原文保存时可读取完整结果。 |
| [真实 Web 双仓](../../.tmp/tools-1218/web/receipt-audit.json) | 2 个会话，4 个角色，12 份请求。工具声明和系统提示均与对应角色的历史输入一致。主会话未获得查询工具。两个成员分别查询一次，东仓 731、西仓 286，响应、调用 ID 和回执匹配。只核对目标答案和查询事实。 |
| [真实 Web 审阅](../../.tmp/tools-1218/plan-live/view.json) | 首次验证脚本误读 `pending_plan`。按当前接口核对同一记录的 `plan_ready`、`plan_mode.phase=review` 和 `pending_interaction.request_id`，确认一份待审方案与唯一的 `exit_plan_mode` 调用对应，未派发业务工具。用[完整请求和响应回放](../../.tmp/tools-1218/control.py)核对了 4,829 个字符的正文与调用身份。 |

真实 Web 运行后统一从步骤读取提示目录，合并新步骤的处理器筛选入口。最终代码复跑四组请求对照及审阅回放。既有注册表、执行策略、命令与审批协议保持原样。未在外部写入中途撤销授权，也未运行发布数据集。

在仓库根复核本地结果。运行记录位于忽略目录，命令依赖本机保留的轨迹。

```powershell
.\.venv\Scripts\python.exe .tmp/tools-1218/audit.py web
.\.venv\Scripts\python.exe .tmp/tools-1218/receipts.py web
.\.venv\Scripts\python.exe .tmp/tools-1218/plan_check.py
.\.venv\Scripts\python.exe .tmp/tools-1218/compare.py
.\.venv\Scripts\python.exe scripts/check_layers.py
.\.venv\Scripts\python.exe -m ruff check --select F401,F811,F821 src scripts
.\.venv\Scripts\python.exe scripts/check_dev_spec.py
git -c core.safecrlf=false diff --check
```
