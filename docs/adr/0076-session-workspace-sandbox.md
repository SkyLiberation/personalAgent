# ADR 0076　按会话解析工作区授权

日期　2026-12-06

部署从 `PERSONAL_AGENT_WORKSPACE_SANDBOX_CONFIG` 读取工作区绑定。`bindings` 声明主体、会话、默认模式、最高模式及目录用途。`bash` 按绑定 ID 声明独立的进程运行条件和预算。默认 `read-only`。用户可在部署上限内选择 `workspace-write`。SQLite 原子保存选择和会话事件，选择修订仅由认证会话的正式写入口修改。[部署配置](../env.md) · [会话接口](../api.md#会话沙箱与任务盘)

Application 从部署绑定、会话修订及目录身份解析 `EffectiveSandboxPolicy`。持久命令冻结该策略，实际派发再校验。模式变更与派发在授权所属会话上互斥。变更时已有执行则返回占用，空闲持久 Bash 先退出再提交选项。明确关闭任务盘同样需要确认退出，关闭后释放暂存根和文件观察版本。正常重启保留未关闭的任务盘。跨轮复用核对任务前驱、当前输入授权及目录身份。[策略与会话切换](../../src/personal_agent/plugins/sandbox/sandbox_policy/policy.py) · [会话锁](../../src/personal_agent/plugins/sandbox/sandbox_local/infra/leases.py) · [任务盘](../../src/personal_agent/infra/workspace/directories.py)

工作区文件适配器直接在已绑定目录内读取和精确替换。它在 I/O 时校验物理目录和观察到的内容版本，共享目录须具备部署声明的单写者条件才开放精确编辑。Bash 把同一策略转换成 `bwrap` 挂载，独立结算进程退出、双流、限时和后台恢复。审批目录在常规执行入口至多只读，具名 MCP 仅派发用户批准的冻结清单。Artifact 继续按自身的资源授权读写文稿。已经发生且结果不明的写入返回 `unknown`，恢复不重发。[本地文件](../../src/personal_agent/infra/workspace/files.py) · [原生 Bash](0056-bash-workspace.md) · [清单审批](0053-workspace-change-approval.md)

新部署、会话和执行记录统一使用这套契约。旧配置、旧 Bash 文件脚本和旧任务盘记录格式随切换退役。[设计取舍与证据](../optimization/completed/session-sandbox-policy.md)

## 父子会话共享与沙箱插件（2026-12-24）

[MS-Eval 超时轨迹](../problems/MS-Eval/README.md)中 410 次 Bash 有 129 次因占用未启动，文件写入也有 21 次占用。旧装配层用授权会话独占锁覆盖所有派发，后端还串行执行无关前台进程。仅加大超时或重试仍会阻塞不同目标。假设允许普通共享目录的独立操作并行即可消除这类互斥，整题耗时和得分另计。

参考 DSH 9e7a0955 的[宿主装配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L260)、[策略解析](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/sandbox/sandbox-policy/src/index.ts#L207)、[进程约束](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/sandbox/sandbox-local/src/index.ts#L256)、[文件检查](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/fs/fs-sandbox/src/index.ts#L157)与[子级权限](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/subagent/subagent/src/child-agent.ts#L264)。采用宿主插件分别提供策略、进程隔离与文件访问，保留本地认证、会话修订、批准清单与 Linux 强制隔离。子级没有临时提权入口。

1. [sandbox-policy](../../src/personal_agent/plugins/sandbox/sandbox_policy/plugin.py)根据调用方核验过的授权会话解析权限。Bash 核验进程委托，文件工具沿[有效委托链](../../src/personal_agent/application/conversation/task_files.py)确认任务根。同一绑定与修订在派发锁内重验。共享普通目录的磁盘结果，不共享子级工具授权、进程临时目录或审批。变更模式和关闭任务盘须独占并先确认进程退出。
2. [sandbox-local](../../src/personal_agent/plugins/sandbox/sandbox_local/plugin.py)绑定本机目录、会话锁与 Bubblewrap。仅普通多写者共享目录允许并行派发。任务盘、单写者、具名 MCP 或审批目录仍独占。持久 Shell 保持串行。探测失败不执行裸命令。
3. [bash-sandbox](../../src/personal_agent/plugins/sandbox/bash_sandbox/plugin.py)对应 DSH [Shell 适配器](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/shell/bash-sandbox/src/index.ts#L44)。把进程许可、委托来源与沙箱执行端口交给 Bash，派发时再次验证父任务和激活。将这部分移出通用策略可消除策略对会话模型的循环依赖。Bash 工具只由预设授予。
4. [fs-sandbox](../../src/personal_agent/plugins/sandbox/fs_sandbox/plugin.py)依据已接纳的根与物理身份提供文件访问。多写者目录只允许原子新建，同名已存在必须拒绝。并行时 Shell 可改名暂存文件，新建通过仍打开的文件描述符发布并核对目标身份，消除二次按暂存路径取源的竞态。Shell 本身持有可写目录权限，多个 Shell 修改同一文件仍可能相互覆盖，文件工具的原子发布无法为任意命令提供事务。

旧策略把三种根存成可重复的列表，用字符串充当临时目录身份。工具各自查找和解释这些值，文件替换权限还要再读绑定。本次破坏性替换[策略快照](../../src/personal_agent/application/workspace/sandbox.py)。必有的 `scratch` 和可选的 `shared` 分别建模，输入挂载由共享根是否存在唯一推导。只有具备物理身份的根才进入文件工具。替换权限随快照冻结。旧命令、任务历史和观察记录不迁移。部署 JSON 和 Web 模式接口保持原义。

验收使用真实 Web 轨迹中的派工、[未启动的 Bash](../../.tmp/ms-sqlite10-1223/remaining/terminal-canvas-howtocook-gsheet-notion-email/terminal-canvas-howtocook-gsheet-notion-email/web.log#L360)与下文 15,110 字节正文，在同一 Linux 部署用固定响应控制交错。对比子级执行中父级 Bash 和新建的回执、磁盘结果及模式切换拒绝。另查越界、覆盖、修订冲突与任务盘版本保护。出现越权、意外覆盖、切换穿透或重复派发即撤回并行策略。[离线验收与重开条件](../optimization/completed/session-sandbox-policy.md#共享目录并行派发)只覆盖执行边界。

## 原生工作区写入

[电商对标题](../../.tmp/ms-pa-market-1222-2057/run/ecommerce-market-benchmark/web.log#L77)要求子会话先建目录再写文件，派工仅提供行情查询和 MCP 文件写入。13 次写入失败中有 3 次缺父目录、6 次路径中的普通文件被当作目录、4 次超出工作区。工作区需要一次提交完整文件的能力。仅修订派工说明仍不能使单个写入工具补建目录。

采用 DSH 9e7a0955 的 [write 参数和提示](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/fs/tool-fs/src/write.ts#L64)、[按观察版本选择新建或替换](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/fs/fs-observation-policy/src/index.ts#L62)及[递归建目录与原子发布](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/util/file-operations/src/index.ts#L474)。本地沿用 Linux 目录描述符与单写者边界，多写者目录只允许原子新建。模型提交目标和完整 UTF-8 正文，Runtime 确定访问范围、版本与执行身份。

- [tool-fs 插件](../../src/personal_agent/plugins/workspace/tool_fs/plugin.py)按预设装配 `write`，模型调用 `tool_write(file_path, content)`。工作区关闭、只读或需逐项审批时不开放对应根。只在工具可用时提供指引。动态角色按 `write` 授权，本地子级限获准的普通共享目录新建，不能借此修改父级已有文件、代替受控工作区的唯一写者或继承审批。
- [会话策略](../../src/personal_agent/application/conversation/tools/workspace.py)与[写入记录](../../src/personal_agent/application/conversation/workspace_records.py)复用同一受理、命令与回执协议，绑定调用身份、目标、沙箱策略、参数和观察版本。任务盘和单写者目录可凭当前观察版本替换。未观察时只尝试新建。命令已开始却没有可核实回执时按未知结算，恢复不重写。
- [本地适配器](../../src/personal_agent/infra/workspace/files.py)逐段检查路径，按需补建父目录，拒绝路径穿越、符号链接与非目录父级。完整内容在目标目录内暂存，新建时排他发布，替换前复核目录身份和文件版本。失败后保留已建的空父目录，避免误删其他执行者的内容。回执给出操作、文件路径和内容摘要，不回显正文。

验收复用原题的派工和目标路径，验证授权子级只用原生写入即可生成多层目录下的文件，父级可读取、搜索并用 Bash 核对，已有文件和目录外目标受保护。任务盘另查版本匹配与失效。发生越权、意外覆盖或恢复重写时关闭写入入口并复核执行边界。此轮替换内部命令契约，不迁移旧记录。

### 原生写入验收

2026-12-22 的[两组离线回放](../../.tmp/ms-native-write/verification-pa4.json)从 MS-Eval 的 Web 入口进入，使用固定模型响应、真实 Journal 与 Linux 沙箱。共享目录采用正式部署，另一组改用任务盘验证替换。共记录 29 次模型请求，22 项检查通过。

1. [子级实发声明](../../.tmp/ms-native-write/pa4/wire-2.json)只包含 `tool_write`。复用[原先失败的请求](../../.tmp/ms-pa-market-1222-2057/run/ecommerce-market-benchmark/web.log#L177)中的路径和 15,110 字节正文。落盘文件、回执、父级回读与 Bash 摘要一致。多层目录、空文件和中文文本均可写入。已有目标、符号链接父级、普通文件父级、路径穿越与只读输入根均未被写入。
2. [任务盘回执](../../.tmp/ms-native-write/patask2/web.log)确认未观察时拒绝覆盖，读取后允许整文件替换，外部变更后拒绝旧版本。重新读取后精确编辑成功。

回放验证工具声明、执行与回执，未验证模型自主选用新工具的概率、整题成绩或执行中断恢复。
