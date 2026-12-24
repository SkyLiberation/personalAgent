# 会话沙箱、文件访问与 Bash 执行

2026-12-06 接入正式 Web 与评测装配。此前，`tool_read_file` 和 `tool_edit` 的任务盘分支把参数编译成 Python，再经 Bash 调度；工作区移动另有清单审批和挂载配置。现在一次调用的目录授权由工作区能力解析，直接文件操作、Bash 和审批派发分别执行同一约束。工作区文件读写绕开 Bash 进程及执行额度。部署用单份配置，删除旧 Bash 工作区配置、文件脚本和命令字段。[决定与责任](../../adr/0076-session-workspace-sandbox.md) · [部署说明](../../env.md#会话工作区沙箱) · [会话接口](../../api.md#会话沙箱与任务盘)

## 采用与取舍

参照 DeepSeek Harness `841f76d3c51966375ebed9b25512ebce4ac02079`。其基础组合同时装配策略、文件层和进程沙箱。它在调用时选择有效模式，文件提供方在变更前核对路径，Bash 将授权交给本地进程沙箱。personalAgent 采用这三处边界，继续使用原生 `bwrap`。部署为会话提供命名目录和权限上限。逐次授权复用原有清单审批。文件执行器通过已打开的目录句柄复核物理身份和版本，共享目录声明单写者后可直接精确编辑。[基础组合](../../../evals/agents/deepseek-harness/packages/bundle/base/cordis.patch.yml) · [策略](../../../evals/agents/deepseek-harness/packages/sandbox/sandbox-policy/src/index.ts) · [文件权限](../../../evals/agents/deepseek-harness/packages/fs/fs-sandbox/src/index.ts) · [进程权限](../../../evals/agents/deepseek-harness/packages/shell/bash-sandbox/src/index.ts)

DeepSeek Harness 要求先关闭仍存活的终端才能切换模式，文件写锁作用域为提供方进程。personalAgent 用会话执行锁协调模式切换、派发和直接编辑。空闲持久 Bash 会先退出，任务盘仍在。关闭任务盘使用独立的 Web 操作。存储以绑定 ID 和认证会话定位，部署模式变化只改变授权。该设计增加一处会话选择存储、一个共享执行边界及工作区文件端口，移除 Bash 的编辑脚本、文件动作类型、专用额度和分支。LongDS、Marathon 和 Toolathlon 在各自正式启动器中显式配置权限。[上游终端切换](../../../evals/agents/deepseek-harness/packages/terminal/terminal-bash/src/index.ts#L37-L59) · [上游本地写锁](../../../evals/agents/deepseek-harness/packages/fs/fs-local/src/index.ts#L270-L293) · [工作区装配](../../architecture/code-map.md#工作区与作业)

## 决定性证据

| 需求 | 实际结果 |
| --- | --- |
| R1　授权、会话模式和作用域 | 正式 Web 中两轮真实模型各自给出正确金额，覆盖会话隔离、修订冲突和重启恢复。CSV 会话选择只读后再次请求修改，模型报告任务盘只读，目标字节不变。该轮的 Artifact 副本经独立资源授权创建。复用两份会话做 12 项关闭检查，确认忙碌拒绝、重复关闭、仅收紧部署后的选择和任务盘状态。另确认派发前收紧的前台与排队命令均未启动。[两份 Web 会话](../../../.tmp/session-sandbox-r1-20261206/run-b023d018/report.json) · [只读后续轮](../../../.tmp/session-sandbox-20261206/csv-r1-r2-final/readonly-report.json) · [任务盘关闭](../../../.tmp/session-sandbox-r1-20261206/close-7b7404a9/report.json) · [原生派发](../../../.tmp/session-sandbox-20261206/native-r5-final/report.json) |
| R2　共享目录边界与用户交付 | 正式 Web 上传 CSV，真实模型经 Bash 生成汇总，经直接文件工具读和改，交付 `group,net`、`A,15`、`B,8`，上传原件摘要不变。原生回放确认任务盘跨轮留存、普通 `/tmp` 隔离、共享根和任务盘的读权限一致、两个执行入口均无法写只读根。原先点名的两条 LongDS 命令原件缺失，改用同一生产链路的另两条封存 LongDS 命令。两条均以 0 退出，stdout 和 stderr 与归档逐字节一致。[CSV 交付](../../../.tmp/session-sandbox-20261206/csv-r1-r2-final/report.json) · [WSL2 原生回放](../../../.tmp/session-sandbox-20261206/native-r5-final/report.json) |
| R3　直接文件业务 | 用 5,598 字节的封存 LongDS 文件验证 Bash 未装配时直接读写，启动进程为零。分页、长行续读、CRLF、精确替换、版本过期、未读拒绝、回执复读和未知恢复通过。另在读取后用原生 Bash 改变 CSV，先前版本的编辑被拒绝，修改后的字节完整保留。[文件阶段回放](../../../.tmp/session-sandbox-r3/final-report.json) · [实际 Bash 改动后的过期版本](../../../.tmp/session-sandbox-20261206/native-stale/report.json) |
| R4　清单审批 | 单份工作区移动清单分别验证批准、拒绝和提供方断开。批准移动一次，目标字节与原件一致，最终答复给出目标位置。拒绝、重复批准、过期策略及未知执行均未新增派发。WSL2 使用同一份样本，`workspace-write` 下 Bash 和直接文件仍只能读取 `/case`；关闭任务盘后保留共享根的读取。[批准](../../../.tmp/session-sandbox-20261206/workspace-approve/report.json) · [拒绝](../../../.tmp/session-sandbox-20261206/workspace-reject/report.json) · [断开](../../../.tmp/session-sandbox-20261206/workspace-disconnect/report.json) · [恢复](../../../.tmp/session-sandbox-20261206/workspace-recovery-replay/report.json) · [审批根回放](../../../.tmp/session-sandbox-20261206/approval-root/report.json) |
| R5　旧 Bash 退出及运行事实 | WSL2 用原生 `bwrap` 验证同策略跨轮保留变量，忙碌拒绝切换，空闲先确认旧进程退出，新进程受新模式保护。进程退出、双流、超时、缺少 runner 及未知执行分别保留对应事实。故障回放中，封存命令成功退出后注入一次结果保存错误，该命令恢复为 `unknown` 并且只启动一次。[原生回放](../../../.tmp/session-sandbox-20261206/native-r5-final/report.json) |

这些结果覆盖定向 Web 行为和原生阶段契约。Toolathlon 的固定清单报告以 `unverified_flow_capture` 归档。完整公开题集和发布门禁由正式评测流程验收。

## 本轮修正与重开条件

复核发现旧实现用完整策略摘要定位任务盘，部署收紧后会创建新盘。任务盘现按稳定绑定定位，执行摘要继续包含策略。早期实现还把回执落盘故障归为沙箱授权变更。现在权限错误仅在进入执行锁时分类，运行后缺少结果证据按原派发恢复。两处均在封存样本上复测。后续真实 E2E 或同轨迹阶段记录若出现同一受保护目标可从另一入口写入、已关闭任务盘重新出现、获准的盘丢失跨轮状态，或原命令由恢复重复派发，重开此问题。

## 共享目录并行派发

2026-12-24 关闭普通多写者工作区的父子派发互斥问题。[MS-Eval 的八道超时题](../../problems/MS-Eval/README.md)中，129 次 Bash 和 21 次写入因占用未启动。旧实现把模式变更所需的独占锁用于每次派发，前台进程还要取得后端总锁。固定同一组调用，子级执行期间父级 Bash 与文件新建由 0/2 成功变为 2/2 成功。

[四个宿主插件](../../architecture/code-map.md#工作区与作业)已接入正式组合根。策略插件在所属会话上选择共享或独占锁，本地插件执行隔离，Bash 与文件插件分别落实委托和物理目录校验。实现取舍见[会话沙箱 ADR](../../adr/0076-session-workspace-sandbox.md)。独立输出路径仍由任务分工保证，参见[工作树与并行执行](../../interviewExercise/2026-11-26.md#q5-design)。

[验收记录及校验和](../../../.tmp/sandbox-20261224/verification.json)覆盖一组基线和五组目标配置，固定响应共 43 次，24 项检查通过。复用原始派工内容、命令和文件字节，另设一个运行 9 秒的子级命令控制交错。使用真实 Linux Web、PostgreSQL、SQLite、Bubblewrap 和文件系统。回放范围限于执行机制。

- [基线回执](../../../.tmp/sandbox-20261224/base/web.log)记录 Bash 未启动且写入占用。[父级命令](../../../.tmp/sandbox-20261224/shared_final/wire-3.json)在子级运行时看到标记，[子级回读](../../../.tmp/sandbox-20261224/shared_final/wire-5.json)取得父级新建文件的原始摘要。已有目标、路径穿越和输入根写入被拒绝。执行中切换模式返回 409，退出后可切换，过期修订返回 409。
- [任务盘](../../../.tmp/sandbox-20261224/task_final.log)拒绝未读覆盖和过期版本，重读后允许编辑，重复关闭成功。[只读部署](../../../.tmp/sandbox-20261224/ro_final.log)拒绝进程写入、文件写入和越级切换。[仅授予文件](../../../.tmp/sandbox-20261224/file_final.log)时可新建并回读。[无绑定](../../../.tmp/sandbox-20261224/none_final.log)时不提供 Bash 和工作区新建。

后续真实 E2E 或同轨迹产物再次证明普通共享目录上的独立操作因同一执行锁互斥时重开。此次未评价整题得分、总耗时或模型自主调度。
