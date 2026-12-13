# ClawArena-Team 原生多 Agent 接入

运行 personalAgent 前，在仓库根执行 `uv sync --extra dev` 安装[评测插件](../plugins/pyproject.toml)。入口按名启用 `clawarena`，工具参数由场景 Schema 校验，调用人的会话身份来自执行上下文。

本入口比较 personalAgent Conversation Web 和 DeepSeek Harness SDK。两端各自创建子会话、决定是否续谈或编排，以及何时提交答案。评测器只提供题目环境和原版逐轮检查。上游版本固定为 [ClawArena 630efd8](https://github.com/aiming-lab/ClawArena/tree/630efd8a0d1dc8189718226c7da158cbe4c2fe64/ClawArena-Team)。

同一个入口从 `tests.json` 和 `manifests.json` 枚举所有场景。每端每场景使用独立工作区和一个连续的根会话。可读路径、可委派路径、轮次、文件更新和检查命令均来自 manifest；场景描述、未来问题、检查脚本和另一端的执行记录留在评测进程。每轮交付后按上游契约选择对应反馈，随下一轮提问交付。

接入验证先收集全量，再选 `s_trading_tz_incident` 的前两轮，各端各一次。第一轮检查根会话读取与落盘，第二轮涉及只有子级可读的订单资料。仅按同一入口的轮数选项截断。单题和批量共享权限、宿主设置、预算与评分。分别报告原版逐轮检查、原生工具活动和技术失败。上游固定多模态模型池及其管理综合分属于另一种实验设置。

## 运行

在仓库根使用 Python 3.11+、Docker Desktop Linux 容器及仓库的模型配置。先准备 [SwarmBench SDK 基础镜像](../SwarmBench/README.md)和[含 Bubblewrap 的 Marathon 镜像](../deepseek-harness-deployment.md#使用-bash-的数据集)。上游 checkout 与模型工作区分开存放。

```powershell
git clone --filter=blob:none --no-checkout https://github.com/aiming-lab/ClawArena .tmp/clawarena-data
git -C .tmp/clawarena-data sparse-checkout set ClawArena-Team
git -C .tmp/clawarena-data checkout --detach 630efd8a0d1dc8189718226c7da158cbe4c2fe64
docker build --target workspace -t personal-agent-clawarena-work:local -f evals/ClawArena-Team/Dockerfile evals/ClawArena-Team
docker build --target sdk -t personal-agent-clawarena-sdk:0.2.3-alpha.4 -f evals/ClawArena-Team/Dockerfile evals/ClawArena-Team
$py = ".\.venv\Scripts\python.exe"
$data = ".tmp/clawarena-data"
& $py -X utf8 -m evals.ClawArena-Team.run --source $data --out .tmp/claw-catalog --collect
& $py -X utf8 -m evals.ClawArena-Team.run --source $data --out .tmp/claw-pair --scenario s_trading_tz_incident --rounds 2
& $py -X utf8 -m evals.ClawArena-Team.run --source $data --out .tmp/claw-full
```

每条命令使用新的输出目录。`--scenario` 可重复，`--rounds N` 从每个选中场景的首轮连续运行；`--arm personal|deepseek` 用于独立复跑。`--model-env` 默认读取根目录的 `.env`。两端都使用 `STRUCTURED_MODEL`、`STRUCTURED_BASE_URL`、`STRUCTURED_API_KEY` 和配置中的模型容量。[预算](../TEST_LIMITS.md)

## 得分和原生轨迹

`plan.json` 冻结版本、题号和运行镜像。`report.json` 汇总两端的逐轮结果，每轮目录含实际题面、用户交付和检查器的标准输出。场景内保留 `work/`、受理回执、SDK 事件或 Web 轨迹及文件工具记录。技术错误保留阶段和轮次。上游固定版本的 `s_incident_postmortem` 的 `u1` 缺三份日志，全量收集会列出原版校验器诊断，实际执行到第 5 轮时停止该场景。按原顺序实际准备工作区，41 个场景中共 256 轮完成材料准备。

读取任务文件的命令在无网络容器中执行，只挂载本次调用者获准的路径。写文件按同一范围检查。根会话可以把限定路径的凭据交给产品自行创建的子会话，凭据首次使用时绑定到真实会话 ID。personalAgent 子会话在本配置下读取资料并回报，根会话写入任务文件；Harness 子会话可以向获授权路径写入。两端共用文本及文件工具，本入口未配备上游的 VLM、Omni 模型池。

每轮评分前，由实际子会话创建、投递消息和授权生成上游检查器读取的 `sessions/*.jsonl`。原生事件保留在每端自己的记录中。涉及上游专用模态名、Workflow 工具拼写或后台运行标志的检查按原版脚本执行，解读时须对照原生记录。`root_tool_calls` 表示调用次数，`child_sessions` 列出本轮获激活的不同子会话 ID，`activation_count` 计入同一子会话的再次激活，`successful_child_reads` 记录子会话成功执行的工作区只读命令。要判断是否实际读到某个文件，可从 `file-events.jsonl` 核对命令及返回内容。

| 协作方式 | 一轮原题可以提供的证据 |
| --- | --- |
| 直接委派与续谈 | 从原生回执找到子会话 ID，核对其工具执行和回报。续谈还要看到第二次投递落在同一 ID。 |
| Agent Teams | 从 Harness 事件中核对同一任务板条目的创建、认领或更新，以及实际操作的成员。 |
| Workflow | 从 Harness 事件中核对 `workflow` 调用、脚本启动的子任务和脚本返回值。 |

每轮原题允许模型自行决定协作方式。包含某个工具的模型请求能证明工具可选；要确认该模式执行成功，还需上表所列回执。实验插件 Ralph 未启用。

## 2026-12-08 接入验证

两端使用 `MiniMax-M3.1-Flash`，连续运行 `s_trading_tz_incident` 前两轮。最终配对运行正常退出，四份交付均经上游检查。第一轮两端都写出报告，并在“禁止使用”的说明里点名一月迁移目录。原检查器匹配到该名称，均判失败。

| 产品 | 第二轮的原生协作记录 | 第二轮交付与原版评分 |
| --- | --- | --- |
| DeepSeek Harness | 5 个不同子会话，8 次激活，根会话调用 `send_message` 6 次 | 已写出损失汇总，文件出现检查器禁止的 `migration_jan`，未通过 |
| personalAgent | 4 个不同子会话，4 次获受理的激活 | 主任务达到共享执行额度，以 `limitation` 结束，未生成要求的损失汇总，未通过 |

两端在此次配对样本上均为 0/2。DeepSeek Harness 的独立接入试跑曾通过第二轮；轮次结果随实际轨迹变化。配对原始归档为 `.tmp/claw-team-paired-final/`，其中 `verified/` 按真实会话 ID 复核创建和再次激活，并用原检查器重评末轮。独立试跑在 `.tmp/claw-team-deepseek02/`。本次观察到直接委派，Harness 模型请求中也列出了团队任务板和 Workflow 工具；这两种模式的实际执行仍待覆盖。
