# DeepSeek Harness 怎样决定一次文件操作能否执行？

LongDS 要求 Agent 读取题目资料、运行 Python 核对数字，再回答用户。题目资料放在 `/workspace`，计算可能要生成中间文件。为什么工作区策略写着 `workspace-write`，启动提示却告诉模型“题目文件只读，请使用 `/tmp`”？要回答这个问题，需要沿一次具体的写入，分别查看会话策略、执行工具和底层挂载。

本文依据 DeepSeek Harness 提交 `841f76d3c51966375ebed9b25512ebce4ac02079`。第 1 节使用 personalAgent 仓库里的 LongDS 启动配置，第 2 至 4 节说明 Harness 装配对应策略与执行后端时的行为。

## 1. 同一段分析代码，为什么能读题、能写临时结果，却改不了题目？

以“读取题目目录中的 CSV，生成一份分组汇总”为例。LongDS 启动器把题目目录只读挂载到容器的 `/workspace`，将会话工作目录设在这里，并明确把 `/tmp` 加入额外可写目录。在启用持久 Bash 的评测变体中，启动器还把固定技能目录只读挂载到 `/dsh-skills`。

| Agent 准备做的事 | 实际生效的条件 | 对这道题意味着什么 |
| --- | --- | --- |
| 读取 `/workspace` 下的 CSV | 挂载允许读取，文件工具或 Bash 在这个环境里能看到题目文件 | 可以把原始数据交给计算程序。 |
| 把汇总覆盖写回 CSV | 会话策略允许尝试在工作区写入，容器挂载仍为只读 | 写入会被底层拒绝。即使用户同意放宽本次 Harness 策略，挂载仍然只读。 |
| 把汇总写成 `/tmp/summary.csv` 再读回来 | 该评测配置让 Bash 与文件工具共享可写的 `/tmp` | 两个工具可以接力处理。在其他部署中要核对进程的临时目录是否对会话文件系统可见。 |
| 按技能说明运行随包脚本 | `/dsh-skills` 允许读取，启动配置另行选择执行工具和 runner | 可以读取脚本并把结果写入可写位置。进程的网络隔离来自该配置传给 `bwrap` 的 `--unshare-net`。 |

这些是从启动配置可核对的边界。某道题是否执行过上述每个操作，要查该题的会话记录。[LongDS 挂载与提示](../../evals/longDS/run_longds_harness.py) · [评测 profile](../../evals/deepseek_runtime.py) · [技能发现与加载](skills.md)

## 2. 文件工具和 Bash 都能写文件，谁来守住同一条边界？

用户允许修改仓库里的报表模板。模型既可以调用 `edit`，也可以启动生成脚本。策略服务按调用解析会话的有效模式和工作目录，两个入口各自落实同一决定。

| 入口 | 谁执行限制 | 出错时可以区分什么 |
| --- | --- | --- |
| `write`、`edit` 或移动文件 | 文件系统沙箱在变更前检查实际目标与允许的物理目录。移动要先检查来源与去向。读取、列目录走读取路径。 | 目标越出写入边界时，文件提供方可返回 `FS_SANDBOX_DENIED`。读得到一个模板，只能证明它可读。 |
| Bash 命令及其派生进程 | Bash 后端把命令交给进程沙箱。Linux 本地后端可选 bwrap、Landlock，macOS 使用 Seatbelt，Windows 使用受限令牌与 ACL。 | 后端会报告实际覆盖程度。Windows 文件工具可执行额外目录授权，受限子进程只得到其支持的工作区和私有临时目录。 |
| 启动受限命令时找不到 runner | 进程后端在启动命令前返回 `SANDBOX_UNAVAILABLE` | 先检查运行环境。上游会话样例里连 `true` 都得到该错误，随后查询作业得到 `JOB_NOT_FOUND`，此时没有业务程序的退出结果可查。 |

部署未指定时，策略插件默认 `read-only`。`workspace-write` 允许在工作区及适用的额外目录内修改文件。`danger-full-access` 放开 Harness 这一层的限制，进程仍使用执行环境本身的权限。工具出现在模型请求中，只能说明模型可以提出调用。[策略解析](../../evals/agents/deepseek-harness/packages/sandbox/sandbox-policy/src/index.ts) · [文件目标检查](../../evals/agents/deepseek-harness/packages/fs/fs-sandbox/src/containment.ts) · [Bash 后端](../../evals/agents/deepseek-harness/packages/shell/bash-sandbox/src/index.ts) · [本地进程后端](../../evals/agents/deepseek-harness/packages/sandbox/sandbox-local/README.zh.md) · [缺失 runner 的样例](../../evals/agents/deepseek-harness/snapshots/session/missing-sandbox-runner/session.v4.jsonl)

## 3. 任务中途换工作目录、开放输出目录，已有进程会怎样？

假设会话从主检出目录进入一个单独的 Git worktree，此后要把报表写入这棵 worktree，并向另一个专用目录导出数据。这里有三种生命周期。

| 变化 | 何时生效 | 对后续工作的影响 |
| --- | --- | --- |
| 会话切换工作目录 | 下一次解析受限调用时，策略从工作目录服务取当前根 | 后续写入按新 worktree 检查。位于根外的共享 Git 元数据目录需要单独授权。 |
| 宿主插件临时给这个会话注册可写目录 | `registerWritableRoot` 注册或释放后，后续策略解析反映变化 | 仅对该活跃会话的 `workspace-write` 有效。子会话与重启后的会话需要自行注册。已启动的持久进程保留启动时的权限。 |
| 用户将本会话整体切换为只读 | 记录 `sandbox/mode`，下次受限调用采用新模式 | 重启后可从会话日志恢复这次选择，其他会话仍按各自的模式运行。 |

因此，排查“授权后仍写不进去”时，要确认失败的是新发起的文件调用，还是授权前就已启动的终端进程。[会话策略与目录授权](../../evals/agents/deepseek-harness/packages/sandbox/sandbox-policy/README.zh.md) · [模式事件](../../evals/agents/deepseek-harness/packages/sandbox/sandbox-policy/src/session-mode.ts)

## 4. 用户只同意这一次覆盖，下一次写入还能用这份批准吗？

例如会话处于只读模式，用户愿意让 Agent 将最终报告写进工作区一次。支持提权的工具可以为这次调用提供 `sandbox_permissions` 和非空 `justification`。目标模式比本次有效模式更宽时，Harness 为具体调用请求审批。拒绝、取消或缺失审批通道都会在执行前结束这次尝试。获准时，执行方用获准模式执行这一次操作。

随后再次写入，要重新按会话模式判断。若用户希望后续多次编辑都可写，应查看第 3 节的会话模式记录。若失败来自第 1 节的只读挂载，批准请求成功也无法改变挂载属性。[单次提权流程](../../evals/agents/deepseek-harness/packages/sandbox/sandbox/src/escalation.ts) · [审批与用户交互](interaction.md)
