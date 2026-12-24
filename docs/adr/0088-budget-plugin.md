# ADR 0088　由每个预设的插件决定执行额度

2026-12-16。沿用 [ADR 0087](0087-plugin-runtime.md) 的预设服务作用域。**默认不安装 `budget`。** 累计额度按预设选择，授权、计量、单次请求限制和恢复检查始终生效。配置见[运行时插件](../env.md#运行时插件)。

## 问题与决定

基线为 `e48b149a` 加本地 [.tmp/budget-plugin-20261216/before](../../.tmp/budget-plugin-20261216/before/) 的工作树。运行 `rg -l ConversationBudget src` 命中 10 个文件。主循环在同步扩展之前比较截止时间和用量，模型发送、请求构建与后台回送分别计算共享余额，委派工厂创建子额度。切换预设后仍使用宿主固定的策略。

[装配基线](../../.tmp/optional-budget-20261216/before/)中，`DEFAULT_PLUGINS` 的 27 项包含 `budget`。即使维护者删除它，`install_preset` 仍拒绝缺少策略的角色。DSH 的[标准预设](../../evals/agents/deepseek-harness/packages/bundle/web-app/presets/standard.patch.yml)没有这项强制依赖。按用户要求，B1 改成按需安装。只删除插件名会使依赖解析失败，直接跳过全部策略又会跳过 Bash 授权和回执核对。

| 需求 | 触发与不变量 | 落点与验收 |
| --- | --- | --- |
| B1 | 主预设与具名子预设独立选择策略，继承成员沿用父预设。重复、无效或超部署上限的配置阻止启动。 | 组合根注入唯一的 `ResourcePolicy`。默认使用 [ExecutionResources](../../src/personal_agent/application/conversation/execution_resources.py)，显式选择的 [BudgetPlugin](../../src/personal_agent/plugins/interaction/budget.py) 按运行限制累计 token、模型步数和工具次数，委派总数归发起方。 |
| B2 | 新决策和实际发送前核对额度。优先恢复已付费原件和待提交答复。 | 资源策略决定何时停止、输出上限和发送资格。没有累计上限时，长任务仍可能持续消耗资源。 |
| B3 | 工具审批和执行前按顺序分配余额，拒绝项不派发。保留原计量点、并发和逐项反馈。 | 工具侧只执行策略返回的拒绝与分配。已执行、未知、恢复及工作区受理共用已提交用量的计数操作。授权、未决副作用和执行秒数按原执行契约核对。 |
| B4 | 子激活和后台作业遵守父任务的名额和截止时间。 | [ADR 0100](0100-child-activation.md) 取代固定预留。Journal 维护名额，各运行按自己的预设检查累计 token 与步骤。 |

## 取舍与防护

2026-12-23 复核 DeepSeek Harness `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。[MS-Eval 预设](../../evals/MS-Eval/presets.py)装配 [tool-bash](../../evals/agents/deepseek-harness/packages/shell/tool-bash/src/index.ts#L351) 和 [bash-sandbox](../../evals/agents/deepseek-harness/packages/shell/bash-sandbox/src/index.ts#L89)。前者解析命令，后者通过 `ctx.sandbox.confine` 隔离进程，继承 [bash-local](../../evals/agents/deepseek-harness/packages/shell/bash-local/src/index.ts#L127) 的超时与输出字节上限。此链路没有累计模型 token 限额。[步骤驱动](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/agent.ts#L299)和[工具流水线](../../evals/agents/deepseek-harness/packages/core/tools/src/pipeline.ts#L315)可独立消费插件的拦截决定，例如 [BrowseComp-Plus 的评测扩展](../../evals/BrowseComp-Plus/harness-budget.mjs#L35)。MS-Eval 的 DSH 预设没有加载该扩展。

采用相同的职责分工。按预设装配同步策略，沿用 Journal 的已提交用量和原父轮绑定，支持跨请求恢复和多工作者共享。没有额外的进程内计数、事件总线或授权入口。

只接入可选守卫会把额度耗尽混为暂时阻塞，也漏掉物理重试。只注入原具体服务会保留调用方的算式。采用有返回值的策略端口，额外成本为预设服务契约和后台按原绑定解析一次策略。策略随容器释放，子激活不改写共享实例。拒绝只产生限制或执行反馈，不能产生成功交付。原始用量、工具回执、权限、任务语义和答复由原责任方持有。此项不主张模型质量或成本收益。

## B5　Bash 授权与模型累计额度分离

2026-12-22 的 MS-Eval `canvas-grade-equity-excel-word-gcal` 使用 `1b38372e` 加工作树改动，归档在 `.tmp/ms-pa-early11-1222/remaining/canvas-grade-equity-excel-word-gcal/`。运行计划未装 `budget`，Linux 宿主仍把 800 万 token 写入 Bash 授权。首次委派时，默认策略将其冻结为共享上限。主轮和 6 个子轮共用 8,175,515 token，主轮在新增发送前被拒绝。原题 0 分，另有 4 个子轮因 SQLite 写锁失败。本决定只解决错误限额。

- **B5.1**　[会话执行约束](../../src/personal_agent/application/conversation/execution_resources.py)执行截止、并发、授权、未决回执和父轮已冻结的限制。当前预设未选择预算插件时仍记录用量，不额外限制累计 token。后台结果轮沿用原任务剩余额度。显式启用时，由[预算插件](../../src/personal_agent/plugins/interaction/budget.py)提供上限。子预设的计量独立于父轮。
- **B5.2**　[Bash 部署与授权](../../src/personal_agent/application/bash_execution/models.py)仅绑定工作区和进程约束。删除 token 字段及其跨轮累计读取，保留[执行秒数与未结算检查](../../src/personal_agent/application/conversation/execution_time.py)。授权摘要随新契约重算，旧部署拒绝加载。恢复仍须核对原授权和截止时间。
- **B5.3**　移除 Linux 宿主、Toolathlon、Marathon 与 LongDS 的沙箱 token 参数。LongDS 的整题阈值归评测器，在封存的恢复输入中与已用量一起保存。修改阈值的恢复请求应拒绝。MS-Eval 的 `--no-budget` 保留 1,800 秒观察窗，当时显式启用插件的整树上限已由 ADR 0100 更新。

整体复核发现，仅修改 MS-Eval 会保留其他宿主的第二套限额。将配置、策略和装配集中在预算插件，保留 `ResourcePolicy` 端口，删除独立累计路径和过期导入。单次模型容量检查、工具权限、执行时间与外层评测停止条件仍分别生效。关闭插件后可能增加模型费用。

**验收计划。** 用原题的完整会话记录离线回放一次，按新部署契约重新绑定沙箱，保留原用量和实际执行记录。未装插件时应允许超过旧上限后继续，启用插件时同一用量应阻止新增执行。核对主子和结果轮、授权变更拒绝、过期拒绝、旧字段拒绝与执行秒数。两种预设各做一次同题正式宿主预检，不发模型请求。检查迁移调用方、层级、导入和文档。若仍有隐式额度、显式限制失效或授权放宽，撤回受影响的变更。此验证不重评原题。

**验证结果。** 2026-12-23 在 `.tmp/bash-budget-20261223/` 执行 B5。两次 `evals.MS-Eval.run --preflight-only` 均通过，两份实际沙箱部署均无 token 字段。用 `replay.py` 在只读挂载的历史归档副本上重算授权摘要与共享限制。按两份宿主设置回放原题 7 个会话，累计 8,175,515 token 时，无插件允许 7/7 次新增发送，后台结果轮无 token 上限。启用插件拒绝 7/7 次，结果轮无可用额度。执行记录累计 113.247 秒。旧字段、授权缺失、网络权限变更及截止到期均被拒绝。回放只检查准入，没有实际发送请求。

Toolathlon 的原生 Bash 部署可序列化并重新加载。本机缺少配对入口的 `preflight` 夹具，未运行整套对照。LongDS 检查点只核对代码与类型契约，未运行跨轮恢复。原题成绩保持不变。

## 验收与撤回

使用[.tmp/budget-plugin-20261216](../../.tmp/budget-plugin-20261216/)和[独立目录](../../.tmp/optional-budget-20261216/)分别验证初版必装与后续可选配置。沿用[原验证](0087-plugin-runtime.md#standard-对照与本轮验证)的本地协议响应与阶段材料。显式启用时应在耗尽后停止新增执行，未安装时应继续计量并履行授权与恢复检查。若请求、权限、计量或恢复存在未解释差异，撤回相关改动。两次验证结果按各自配置记录。

### 可选预算的验证结果（历史固定预留版本）

已完成上述装配和确定性边界验证。与改前源码快照相比，生产代码涉及 7 个 Python 文件，新增 272 行、删除 214 行。新的执行约束模块供普通预设和预算插件复用。主循环、模型调用方和工具执行器均无需增加插件存在性判断。

| 验收项 | 实测结果 |
| --- | --- |
| B1 装配 | 12 组配置符合预期，其中 7 组成功、5 组拒绝。产品默认 26 项，无 `budget`。本地评测 Web 就绪，配置快照含 1 个 `budget`，部署上限为 3 步、6,000 token。 |
| B2 控制与恢复 | 与前一轮 `final` 归档对照，14 对请求中 9 对完全相同，另 5 对归一动态标识、摘要与耗时后相同。6 个恢复窗口的执行、回执与用量一致。 |
| B3 文件创建 | 未装插件时，部署上限分别设为 1 步、0 次工具或 1 token，三次均执行 1 次写入并在第 2 步答复。显式启用后依次为写入后停止、拒绝写入后答复、首个响应报告 248 token 后停止且未写入。 |
| B4 主子与后台 | 未装插件时，部署的委派总数设为 0 仍完成一次委派。仅父级禁用委派时没有子请求，仅子级禁用工具时没有业务 MCP 调用。父级预留 1 步时，无插件子级只发 1 次请求。后台作业可读取结果，也能唤醒结果轮。唤醒时保留 Bash 授权的 token 限制，步数和工具余额均未设限。 |

在 [.tmp/optional-budget-20261216](../../.tmp/optional-budget-20261216/) 使用仓库虚拟环境运行 `config_check.py`、`report.py`。WSL 中用 `run.sh` 分别执行 `default limits controls background recovery extra wake`、`enabled limits`、`host web` 和四个 `restricted` 组合。临时 PostgreSQL 和本地模型协议响应只用于本地检查。[报告](../../.tmp/optional-budget-20261216/report.json)的 SHA-256 为 `9b1f9d0537ebf65ceb773ba800fa1d43aa5ebe9ca823d11d0520a8441ea78058`。未运行真实模型、公开集整题或独立 Linux 评测镜像。

### 历史对照（取消默认预算前）

首轮按当时的必装契约实现 B1 至 B4。以本地源码快照为准，生产 Python 改动 29 个文件，增加 528 行、删除 471 行，净增 57 行。新增成本集中在策略端口、配置校验和原子预留回调。旧 `ConversationBudget` 的引用由 10 个文件降至 0。用 `rg -l BudgetPlugin src` 仅命中[内置装配](../../src/personal_agent/plugins/catalog.py)和[插件实现](../../src/personal_agent/plugins/interaction/budget.py)。[层级检查](../../scripts/check_layers.py)限制驱动和消费方对实现的直接依赖。

| 验收项 | 结果 |
| --- | --- |
| B1 配置与替换 | 10 组装配检查通过。默认配置和两份示例可加载，主预设或子预设缺策略、重复声明、两个提供方、超部署上限、非法数值、未知字段均被拒绝。隔离目录用 `personal_agent.plugins` 入口把内置实现替换为 `quota-demo`，一次决策后收到该插件的限制说明。 |
| B2 请求与恢复 | 43 对本地协议请求的工具、消息角色、输出上限等一致。30 对内容完全相同，含全部 6 对控制请求。其余 13 对归一临时端口、标识、摘要与执行耗时后一致。6 个恢复窗口的处置与计量相同，未重复执行。 |
| B3 耗尽 | 同一产物场景下，限制 1 步只发送 1 次并完成 1 次工具执行。工具额度为 0 时拒绝调用，允许下一步答复。累计上限为 1 token 时，首个响应报告 248 token，随后停止，工具执行次数为 0。此上限控制后续准入，不能截断已经发送的请求。 |
| B4 共享任务 | 父预设禁用激活后无子请求。子预设禁用工具后仍有 2 次子请求，业务 MCP 调用为 0。并发上限为 1 时，首个激活仍在执行，第二次申请被拒绝。默认回放核对主子工具隔离、子工具成功、后台通知和回送。未覆盖多进程同时抢占和真实远端结算。 |

**证据身份。** [本地对照报告](../../.tmp/budget-plugin-20261216/report.json)的 SHA-256 为 `98da46f8449adc9c9317247e7cf7f936718cedcdc7c34385308a69d879659376`。基线用 `base`，恢复脚本首次因历史身份文件缺失未进入执行。隔离副本复用控制场景的身份与本地协议响应，以 `base2` 和 `final` 对照恢复，其他场景以 `base` 和 `final` 对照。另运行 `limits`、`restricted`、`overlap` 和 `external`。本地 Python 执行 `config_check.py` 与 `report.py` 汇总。双仓和 Goal 的 16 份历史 HTTP 请求已对照传输摘要，双仓 9 次主模型尝试另与原始请求核对。历史记录只用于核实原契约。此次没有新增真实模型调用、公开集得分或发布结论。
