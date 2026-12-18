# ADR 0097　工具注册表、执行策略和作用域

2026-12-17 接受。调整 [ADR 0093](0093-tools-plugin.md) 的封存和工具装配，保留原步骤绑定、会话权限、执行回执与跨进程恢复。内部接口一次替换，不迁移旧数据。[ADR 0108](0108-tool-steps.md) 进一步收拢会话与步骤绑定。

## 问题和依据

[改前代码](../../.tmp/tools-split-1217/before/)基于 `e48b149a` 和当前未提交工作树。`rg -n 'ToolExecutor|MCPToolLoading|InstalledGoal|DeferredToolAccess' .tmp/tools-split-1217/before/src/personal_agent/plugins/core/tools/plugin.py` 可见具体装配依赖。目录与派发共用执行器，策略只作用于网关，控制和本地处理器有各自入口。原 `tools/change` 比较名称和目标名，无法区分动态角色同名声明的参数变化。调度器分组等待，慢调用占用一组的补位机会。仅更名或移动类不能使部署更换注册表、关闭重试或按作用域撤回工具。

核对 DeepSeek Harness [固定提交的基础配置](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L541)。沿 [Agent 步骤](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L572) 到 [ToolsService](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/index.ts#L556)，按以下顺序实施。

| 顺序 | 机制与约束 |
| --- | --- |
| 1 | 参照[原生根](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tool-registry-native/src/index.ts#L19)，`tool-registry-native` 为每个预设提供独立 `ToolRegistry`。只接受一个根。执行器消费注册表，所有调用保留原网关。 |
| 2 | 参考[执行前、执行中、执行后](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/events.ts#L18)统一可信插件的调用级扩展。实际调用前可拒绝，包装器只能同步委托一次，结果观察不能覆盖执行事实。保持审批与审计的强制地位，原件恢复不重复执行。 |
| 3 | [按作用域贡献](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/index.ts#L224)。目录投影由 MCP 贡献，Goal 和子授权在外层适配成访问接口。父子授权每次投影、准入、派发重查。 |
| 4 | 参考[超时插件](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/guard/timeout-policy/src/index.ts#L56)，装配 `tool-timeout-policy`、`tool-retry`、`tool-rate-limit`。后两项来自本项目。调用方截止时间、写入结果未知、批准操作和不可安全重试边界不可绕过。 |
| 5 | 参照[大结果处理](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/spill/spill-policy/src/index.ts#L134)，`tool-result-spill` 负责超限原文保存和读取引用。移除后仍限制内联大小，明确说明原文不可读取。 |
| 6 | 参考[工具限制](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/index.ts#L273)和[步骤绑定](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/step.ts#L30)。预设作用域可撤销注册、挂载与限制，保留模型步骤的原绑定。区分注册表变化和模型调用前的声明变化，后者核对完整声明。 |
| 7 | 参考[有界补位与排空](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/batch.ts#L109)。相邻并行调用共享池，独占调用形成屏障。每次补位仍先准入。出现未知派发或内部错误停止新增，排空已启动工作。保留完成时落盘和按原调用顺序重建模型历史。 |

`Profile.tool_plugins` 统一选择部署扩展，默认启用上述五项。角色清单不增加工具授权。范围不含 PTC、远程执行宿主和重复提醒。新增成本集中在注册表、调用扩展和策略工厂，沿用单一会话日志和工具审计。

## 验收

复用[上一轮真实工作负载](../../.tmp/llm-split-1217/web/)和已归档步骤，对照重启首请求、角色工具范围、撤权和每仓一次授权查询。分项核对策略拆装、大结果、并发与异常排空。若授权扩大、原件或回执丢失、重复执行或输入漂移，停止对应切换。隔离回放只证明经过的边界。

## 本轮结果与边界

2026-12-17 从仓库根使用 `.venv` 的 Python，在隔离 PostgreSQL、独立数据目录和临时插件环境中执行。下表的命令相对于[本地验证目录](../../.tmp/tools-split-1217/)列出。改前工作树与本轮生产代码、依赖检查的[差异](../../.tmp/tools-split-1217/target.patch)涉及 32 个文件，新增 1,036 行，删除 522 行。实体注册表、部署策略与扩展接口增加代码量。删除原执行器的注册状态、预设名称副本和 `ToolPolicies`。新增的五个插件独立于角色的 26 项默认能力。

| 验证 | 结果 |
| --- | --- |
| `current.py live` 和 `audit.py live` | [真实 Web 两例](../../.tmp/tools-split-1217/live/checked.json)使用 MiniMax-M3.1-Flash。东仓 A0 为 731，西仓 A1 为 286。两位成员各查询一次。12 份请求逐份匹配同一商品的历史工具声明，主会话看不到成员查询工具。断言覆盖答案中的仓库、数量及查询事实，未逐句核验附加解释。 |
| `host.py boot`、`sessions.py seal` | [四种装配](../../.tmp/tools-split-1217/host-boot.log)可启动。直接调用会话专用工具被拒绝。[重启回放](../../.tmp/tools-split-1217/sessions-seal.log)的两份首请求各 5,234 字节，与改前完全相同。故意在本地返回 HTTP 400，检查失败路径、激活释放、游标和模型修订。 |
| `projection0.py full`、`projection1.py limited` | [普通角色](../../.tmp/tools-split-1217/projection0-full.log)投影 131 项，[动态角色](../../.tmp/tools-split-1217/projection1-limited.log)投影 2 项。各三次与原请求集合一致，每次解码父记录一次。关闭父任务后准入、派发和模型发送检查均撤权。 |
| `scopes.py deploy`、`retry.py read` | [根缺失和双根拒绝](../../.tmp/tools-split-1217/scopes-deploy.log)。用真实库存查询参数在隔离部署挂载可直调的同一查询，核对前置、包装与后置顺序、限制叠加、撤销、重挂及八次变更通知。启用限流和超时时分别观察到第二次拒绝和零尝试，移除后可执行。[单独关闭重试](../../.tmp/tools-split-1217/retry-read.log)后，同一输出目录不可用导致的瞬时错误从两次尝试降为一次。 |
| 超限结果 | 上述部署回放使用 MS-Eval 的 `canvas-quiz-performance-excel` 原始 MCP 输出。1,853,056 字节结果在两种部署均得到 51,200 字节内联回执。开启保存时文件与契约渲染原文逐字节相同，关闭时无写入，回执带不可读取原因。 |
| `sliding.py settle` | [五次真实 Canvas 查询](../../.tmp/tools-split-1217/sliding-settle.log)在临时任务环境中执行。原评测将该映射归为独占写，首次回放未进入并行分支。核对目录中的读取语义后，只在隔离回放中为 `canvas__canvas_get_course_grades` 选择并行读取映射。上限 2，首次启动 2 项，之后三次各补 1 项，五份回执各自保存。重复写入已有回执文件触发冲突后只收取两份已启动结果。此项只验证调度阶段，未修改正式评测或主张耗时收益。 |

真实 Web 用例覆盖常规路径。最后的观察异常隔离、策略异常处理、限制复核和补位前检查以静态检查和定向阶段回放补充。未在真实写入环境触发工作区审批中途撤权、写入未知或进程崩溃。未运行发布数据集，不据此判断发布就绪。
