# CooperBench 上的原生 Agent Team 对照

运行 personalAgent 前，在仓库根执行 `uv sync --extra dev` 安装[评测插件](../plugins/pyproject.toml)。入口按名启用 `cooperbench`，由正式宿主向获准的会话提供 `repo_shell`。

配对入口复用题面、断网工作区、命令执行桥和上游评分器。使用 `--agent personal` 通过 Conversation Web 装配本地 Agent Team，使用 `--agent deepseek` 通过 SDK 装配 Agent Teams。两个入口均不接收仓库名、题号或 feature 编号作为配置条件。

两个 DSH 入口只注入工作区适配，保留 SDK 原生行为。评测器不再限制团队和成员的累计步数、累计 token、并发成员数或激活次数。personalAgent 沿用产品内置账本，默认团队 64 步和 160 万 token，每次成员激活预留 16 步和 40 万 token，最多四个活动成员、累计 64 次激活。两端预算不同，不能直接做同预算排名。下文 2026-12-09 和 2026-12-11 的共享预算结论仅适用于历史运行。

每组原始功能要求进入一个根会话，成员共享一个隔离的初始仓库。通用题头要求用原生任务板组织工作，具体任务、成员、负责人和交接由模型决定。SDK 从 `team/task` 和子会话事件取证，Conversation 从工具回执、实发模型请求和子会话 Journal 取证。最终共享工作树生成一份补丁，在新的官方任务容器中按每个 feature 的 `tests.patch` 和上游 `run_patch_test` 评分。上游 Redis 团队独立分支合并有单独的评测设置。

题单和评分器固定在 [CooperBench 63b9d44](https://github.com/cooperbench/CooperBench/tree/63b9d44d9f39a02fccf5bf0052db48a917a011fd)。默认读取 `dataset/subsets/all.json` 的全部功能对，其他发布的子集按其中的功能组运行。精确选题只过滤清单。所有用例使用同一 SDK 配置、任务工作区、工具、预算、提示模板和评分流程。

## 运行与验收

2026-12-09 的 personalAgent 单边重验沿用上批 50 题，每题使用三倍默认团队预算。题单、具体额度和本次成绩由[重验记录](../../docs/problems/CooperBench/README.md)维护。

personalAgent 通过正式 Conversation Web 提交一次输入，随后调用根会话的 `POST /wait`。正常返回后归档 `session-wait.json`、封存当时的工作树并评分。截止时保留超时身份与现场补丁；其他接口错误按接入失败归档。

50 题批次的 personalAgent 从第 37 题切换入口。第 37 题 dirty-equals 43（6、8）在切换过程取得 1/2 个功能。最终代码在第 38 题 Click 2956（2、7）和第 39 题 Jinja 1559（4、9）分别取得 2/2 个功能。每场记录到一次等待请求、零次轮次列表查询，均先取得等待回执，再封存补丁，最后由官方评分器执行。Click 的根轮次返回 `limitation`；两项功能的测试分别通过 220/220 和 221/221。Jinja 的根轮次返回 `answer`；两项测试各通过 61/61。[Click 等待回执](../../.tmp/cb50-1253/38/personal/pallets_click_task/2956/2-7/session-wait.json) · [Click 评分](../../.tmp/cb50-1253/38/personal/pallets_click_task/2956/2-7/grade.json) · [Jinja 评分](../../.tmp/cb50-1253/39/personal/pallets_jinja_task/1559/4-9/grade.json)

DeepSeek 入口先订阅根会话树的通知，再用 `session/prompt` 提交原题，并对同一会话发一次 `session/wait`。Runtime 等待受管成员和它们唤起的负责人轮次结束。入口保存成功响应到 `session-wait.json`，从根会话事件读取最终答复和结束原因，然后封存补丁并运行官方评分。到达统一时限时按超时归档当时的补丁。验收使用后台题单切换后的首个实际用例，核对等待响应、根会话及成员轨迹、补丁和逐功能官方评分。

环境变量 `COOPERBENCH_BUDGET_SCALE` 为正整数，默认 1。两端的每题外部时限为 1200 秒乘以倍率，单次输出上限为 32768 token。仅 personalAgent 同时按倍率调整团队及成员的步数与累计 token。有效上限见各次运行的 `plan.json`。如默认 DSH 源码已更新，可用 `--harness-source` 指向固定版本 `da0d984` 的独立 checkout。

本次只重验 DSH Team，按 [cb50-1253 原题单](../../.tmp/cb50-1253/batch.json) 的顺序和题面摘要核对 50 组，每组一次。初始两组并发，第 5、6 题加入时扩至四组并发。沿用 MiniMax-M3.1-Flash、SDK 0.2.3-alpha.4、倍率 2 和官方逐功能评分。核对实际插件、任务板工具、等待或超时、封存补丁和 100 个功能的评分，另计根会话是否交付。并发数和原批前 32 题的等待方式均有变化，分数变化不能全部归因于移除预算插件。

在仓库根准备上游 checkout、Docker Desktop 及 [SDK 镜像](../ClawArena-Team/README.md)。评分 Python 需要能导入固定 checkout 的 CooperBench 及其 Docker 后端依赖；可以用上游环境，单独通过 `--grader-python` 指定解释器。模型读取根目录 `.env` 中的 `STRUCTURED_*` 配置。

```powershell
git -c core.autocrlf=false clone https://github.com/cooperbench/CooperBench .tmp/cooperbench-source
git -C .tmp/cooperbench-source checkout --detach 63b9d44d9f39a02fccf5bf0052db48a917a011fd
$py = ".\.venv\Scripts\python.exe"
$src = ".tmp/cooperbench-source"
$grader = ".tmp/cooper-grader/Scripts/python.exe"
uv venv --python $py .tmp/cooper-grader
uv pip install --python $grader docker rich modal redis platformdirs litellm jinja2 python-dotenv tenacity pyyaml
$env:LITELLM_LOCAL_MODEL_COST_MAP = "True"
& $py -X utf8 -m evals.CooperBench.run --source $src --out .tmp/cooper-catalog --collect
foreach ($arm in @("personal", "deepseek")) {
    & $py -X utf8 -m evals.CooperBench.run --agent $arm --source $src --out ".tmp/cooper-sample-$arm" --grader-python $grader --case 'go_chi_task/26/1,2' --case 'samuelcolvin_dirty_equals_task/43/1,2'
}
& $py -X utf8 -m evals.CooperBench.run --source $src --out .tmp/cooper-all --grader-python $grader
```

验证计划为全量收集和两个不同语言的功能对各一次。查看 `plan.json`、每题的 `prompt.txt`、`sdk.jsonl`、`team.json`、`candidate.patch`、`grade.json` 和总表 `report.json`。每次执行使用新输出目录。每个功能的官方结果独立保留，整组通过要求所有功能通过；SDK 终态、成员是否实际认领及完成任务另行记录。

2026-12-09 的 50 题后台批次从第 33 题起使用官方等待接口，前 32 题按原接入身份归档。第 33 题 Click 2956（功能 1、8）的根会话首次空闲后再次运行，最后一个成员结束后根会话再次空闲。`session/wait` 返回空对象后，入口封存了 31,867 字节的补丁。根会话最后报告 `blocked`，两个功能的官方测试分别通过 220/220 和 219/219。[SDK 轨迹](../../.tmp/cb50-1253/33/deepseek/pallets_click_task/2956/1-8/sdk.jsonl) · [等待回执](../../.tmp/cb50-1253/33/deepseek/pallets_click_task/2956/1-8/session-wait.json) · [官方评分](../../.tmp/cb50-1253/33/deepseek/pallets_click_task/2956/1-8/grade.json)

## 2026-12-09 共享预算下的原生团队对照

两端全量收集的 652 个功能对逐项一致。实际运行了其中两组，各取得一对有效官方评分。逐题核对了模型、预算清单、原题字节、镜像标识、基准提交和 Git 树。两端使用 MiniMax-M3.1-Flash。工作区工具只连接本方的断网容器，个人产品用 Conversation Web、SDK 用原生会话循环。[配对明细与原始证据路径](../../.tmp/cooperbench-shared-20261209/comparison.json)

| 用例 | 功能 1 / 功能 2 的官方测试（两端相同） | personalAgent | DeepSeek Harness |
| --- | --- | --- | --- |
| Go chi，task 26 | 3/3、1/1 | 2 名成员认领路径参数和路由指标。负责人完成第一项，截止时第二项仍在进行。根会话超时。 | 2 名成员操作仓库。负责人认领并完成两项，根会话正常交付。 |
| Python dirty-equals，task 43 | 61/61、78/78 | IsMac 显式依赖 IsIP。两名成员分别认领，负责人完成 IsIP，第二名成员完成 IsMac。根会话给出答复。 | 两名成员认领 IsIP、IsMac，负责人随后把两项改派给自己。团队触发 token 上限时两项仍在进行，根会话无最终答复。 |

两端的补丁均通过 4/4 个功能，各有 1/2 个根会话正常交付。Python 的 personalAgent 最终答复把 IsIP 的完成动作归给了成员，实际工具回执的执行者是负责人。[personalAgent Python 轨迹](../../.tmp/cb9p/samuelcolvin_dirty_equals_task/43/1-2/team.json) · [SDK Python 轨迹](../../.tmp/cooperbench-shared-20261209/python/deepseek/samuelcolvin_dirty_equals_task/43/1-2/team.json)

Go 的 personalAgent 运行在截止时记录了工作树哈希，Web 清理超时导致首次导出缺失。在同一初始镜像重放全部 44 条已执行 shell 回执，退出码逐条相同，重建的 Git 树与现场哈希完全一致。官方评分器消费该树导出的补丁。入口现已在关闭宿主前封存补丁及 Git 树；两端均通过真实只读任务验证封存。[恢复校验](../../.tmp/cooperbench-shared-20261209/go/recovery.json) · [Go 官方结果](../../.tmp/cooperbench-shared-20261209/go/personal/go_chi_task/26/1-2/grade.json)

Python 的 personalAgent 曾在首个模型请求发出前遇到 Windows 长路径写入错误。有效试次从相同配置和干净工作区重新开始。入口为产品数据目录使用 Windows 扩展路径，已核对长路径下真实请求的写入和读回。[阶段回放](../../.tmp/cooperbench-shared-20261209/long-path-replay/personal/samuelcolvin_dirty_equals_task/43/1-2/replay.json)

## 2026-12-09 SDK 历史运行

默认题单与上游 `discover_tasks` 逐项相等，共 12 个仓库、30 个任务、652 个功能对。两个定向样本使用 SDK 0.2.3-alpha.4 和 MiniMax-M3.1-Flash。根会话显式启用 Team，实发请求含四个任务板工具。工作容器只提供该题的初始仓库与语言环境，移除上游历史和评分入口，关闭网络。任务板事件和工具回执来自 SDK，评分在另一个原版镜像实例中执行。

| 用例 | 原生协作 | 官方功能结果 | SDK 终态 |
| --- | --- | --- | --- |
| Go chi，task 26，功能 1、2 | 两名子 Agent 分别认领路径参数和路由指标，Lead 认领整合任务。三项均完成。 | 2/2 | `completed`，总用时 271.48 秒 |
| Python dirty-equals，task 43，功能 1、2 | 两名子 Agent 分别认领 IsIP 与 IsMac，Lead 认领导出整合任务。三项均完成，共启动三个子会话。 | 2/2 | 触发累计 token 上限，`blocked`，无最终答复。总用时 719.73 秒 |

两组封存的补丁均通过官方功能检查，根会话完成交付 1/2。可从 [运行总表](../../.tmp/cooperbench-team-20261209/report.json)、[Go 任务板](../../.tmp/cooperbench-team-20261209/go_chi_task/26/1-2/team.json)、[Python 任务板](../../.tmp/cooperbench-team-20261209/samuelcolvin_dirty_equals_task/43/1-2/team.json)核对。其余 650 个功能对仅核对题单。上游 `team3_all` 的 1,409 组三功能用例也可用相同入口收集，本轮未运行三功能样本。

## 普通 subagent 对照臂（DeepSeek Harness）

`--agent deepseek-subagent` 关闭同一 SDK 的 Team 模式，只保留普通 subagent 控制，用于在同一题、同一镜像、同一预算、同一评分器下隔离共享任务板与团队策略的贡献。该臂只改 `evals/CooperBench/` 内的适配，不修改 `evals/agents/deepseek-harness/` 源码。

- **关闭方式**：同一个 `environment.mjs` 按 `config.team` 决定工具白名单与 `ctx.agentTeams.setEnabled`。该臂显式保存关闭选择，避免镜像 profile 的默认值影响结果；四个任务板工具同时从白名单移除。
- **实发请求断言**：`harness.py` 在该臂反转为“实发请求不得出现四个任务板工具”，用来证明机制确实关闭。
- **题头**：团队臂保持原题头不变；该臂去掉“通过共享任务板创建任务，由成员认领、更新和交接”，改为机制中立的分工说明。实际题面随每题 `prompt.txt` 归档。
- 两个 DSH 入口共用相同的外部时限和单次输出上限，均不加载评测预算插件。
- **比较边界**：两臂差异是“任务板工具 + 团队策略提示 + 题头中的任务板要求”整体，不能拆出其中单一环节；本入口没有单 agent（solo）对照，因此不能回答委派本身的价值。

### 2026-12-11 定向样本

两个定向用例各跑一次，使用 `--agent deepseek-subagent`、倍率 1、模型 `MiniMax-M3.1-Flash`、SDK `0.2.3-alpha.4` 与上游 `63b9d44`。两臂预算逐项相同；团队臂对照取自[共享预算对照归档](../../.tmp/cooperbench-shared-20261209/comparison.json)，其适配器代码身份与本次不同。

| 用例 | 普通 subagent 臂 | 团队臂（同题归档） |
| --- | --- | --- |
| Go chi 26（1、2） | 2/2（3/3、1/1）；根会话 `blocked`；818.31 秒；计费 1,665,948 token / 55 步 | 2/2；根会话正常交付；271.48 秒；837,095 token / 46 步 |
| dirty-equals 43（1、2） | 1/2（功能 1 为 60/61，功能 2 为 78/78）；根会话 `blocked`；361.88 秒；1,187,601 token / 64 步 | 2/2；根会话 `blocked`；719.73 秒；1,619,620 token / 62 步 |

两次运行的实发请求均未出现任务板工具，`board_tasks` 为 0。Go chi 的根会话撞团队 token 上限，一个子会话撞成员 token 上限，另一个撞成员步数上限。dirty-equals 的根会话首轮撞团队 token 上限，随后三次续轮因额度或步数被拒，一个子会话撞成员步数上限。

dirty-equals 功能 1 的失败是 `IsIP(6, netmask='fff0::')` 对 `::ffff:d273:1cc1` 判等，按评分输出属于实现层语义错误；本次未做逐轨迹的协调失败归因。两个用例各一次，只能作为机制级观察，不能据此推断任务板的总体收益。

原始归档：[Go chi](../../.tmp/cooper-subagent-20261211-go/) · [dirty-equals](../../.tmp/cooper-subagent-20261211-py/)。`docs/problems/CooperBench/` 的 50 题总表未纳入该臂，因其尚无同范围覆盖。
