# ADR 0076　按会话解析工作区授权

日期　2026-12-06

部署从 `PERSONAL_AGENT_WORKSPACE_SANDBOX_CONFIG` 读取工作区绑定。`bindings` 声明主体、会话、默认模式、最高模式及目录用途。`bash` 按绑定 ID 声明独立的进程运行条件和预算。默认 `read-only`。用户可在部署上限内选择 `workspace-write`。SQLite 原子保存选择和会话事件，选择修订仅由认证会话的正式写入口修改。[部署配置](../env.md) · [会话接口](../api.md#会话沙箱与任务盘)

Application 从部署绑定、会话修订及目录身份解析 `EffectiveSandboxPolicy`。持久命令冻结该策略，实际派发再校验。模式变更与派发共用会话执行锁。锁内已有执行时返回占用，空闲持久 Bash 先退出再提交选项。明确关闭任务盘同样需要确认退出，关闭后释放暂存根和文件观察版本。正常重启保留未关闭的任务盘。跨轮复用核对任务前驱、当前输入授权及目录身份。[策略与会话切换](../../src/personal_agent/application/workspace/sandbox.py) · [装配与执行锁](../../src/personal_agent/orchestration/workspace_sandbox.py) · [任务盘](../../src/personal_agent/infra/workspace/directories.py)

工作区文件适配器直接在已绑定目录内读取和精确替换。它在 I/O 时校验物理目录和观察到的内容版本，共享目录须具备部署声明的单写者条件才开放精确编辑。Bash 把同一策略转换成 `bwrap` 挂载，独立结算进程退出、双流、限时和后台恢复。审批目录在常规执行入口至多只读，具名 MCP 仅派发用户批准的冻结清单。Artifact 继续按自身的资源授权读写文稿。已经发生且结果不明的写入返回 `unknown`，恢复不重发。[本地文件](../../src/personal_agent/infra/workspace/files.py) · [原生 Bash](0056-bash-workspace.md) · [清单审批](0053-workspace-change-approval.md)

新部署、会话和执行记录统一使用这套契约。旧配置、旧 Bash 文件脚本和旧任务盘记录格式随切换退役。[设计取舍与证据](../optimization/completed/session-sandbox-policy.md)
