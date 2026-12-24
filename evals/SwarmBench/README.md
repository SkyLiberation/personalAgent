# SwarmBench 评测

## Omni-MATH 图论题验证

本轮从同一上游提交的 `data/Omni-MATH/task.jsonl` 取题，由上游 `OmniMathDatasetAdapter` 生成英文原题。首轮按文件顺序选第 1 题，比较双方各一次独立作答。两侧同时运行，均使用单会话、无业务工具的配置，沿用共用宿主的每轮 16 个模型步骤、500,000 个累计 tokens、32,768 个单次输出 tokens 与 1,200 秒等待上限。作答进程仅向模型提供题面。两侧交付后在评分端运行上游 `OmniMathEvaluator`，其等价判定为 TRUE 时得 1 分，无法解析判定时单列评分异常。

单题、批量与复跑共用同一入口。用 `--list` 代替 `--instance` 可列出上游题号，重复传入 `--instance` 可批量选题。每次使用新的输出目录。

```powershell
.\.venv\Scripts\python.exe -m evals.SwarmBench.omni_math --instance omni_math_mathematics_discrete_mathematics_graph_theory_0001 --out .tmp/omni-run-01
```

## Batch Download 验证范围与入口

personalAgent 通过生产 Conversation Web 提交原题。[主、子会话预设](../../docs/adr/0087-plugin-runtime.md) 将主会话限定为派工、通信、查询和等待。仅本地子会话能操作题目 MCP，双方均无 Bash 或任务板。用 `bd_preview_015` 检查自主派工、实际工具调用、回传和交付，单题与全量沿用同一配置。两侧步骤与 token 预算不同，分开记录[实跑结果](../../docs/problems/SwarmBench/README.md)，暂停配对比较。

全量入口从固定提交的 `tasks/task.jsonl` 枚举全部 50 道 Batch Download 题。单题与全量共用相同的题面读取、SDK 配置、工具、截止和官方评分，每题启动独立进程、会话、容器和下载目录。全量运行记录选中的完整清单，逐题保存终态、官方得分和错误。基础设施失败不计作模型成绩。

汇总中的 `full_downloads` 只统计官方文件 F1 满分。`passed` 还要求正常完成并通过编排检查。已完成答复但编排未通过的题目记为 `orchestration_failed`，保留原始评分。超时与额度耗尽保留原终态。`complete_user_results` 在通过基础上再核对整段最终答复是否为指定结构的 JSON 清单、清单与实际输出是否一致，以及指定目录外是否没有额外文件。

### personalAgent 主子会话隔离

[Web 入口](personal.py) 使用 `conversation-worker-preset` 标识配置。[角色配置与核查](personal_roles.py) 从当前题目的工具定义生成 `swarmbench-worker` 预设。Profile 的 `roots` 开放负责人。负责人预设用 `children` 开放 `swarmbench-worker`，通过 `start_agent.profile` 指定成员。双方共用 `agent-communication` 和 `delegation`，负责人另选历史插件，成员另选 MCP 插件。部署不安装 `agent-team` 和 `tool-agent-team`。绑定保存插件名、配置摘要和工具上限，服务地址与凭据由 MCP 连接器管理。

| 角色 | 可用操作 |
| --- | --- |
| 主会话 | `start_agent`、`send_to_agent`、`list_agents`、`wait_agent` |
| 本地子会话 | `send_to_agent`、`list_agents`、`wait_agent` 和上游五个业务工具 |

运行后按会话日志中的激活登记记录关联真实父子轮次，包含由同伴触发的再次激活。逐轮核对绑定的授权范围、实发请求摘要、完整工具清单与执行回执。主会话不得调用业务工具。至少一个子激活需成功执行业务工具并成功回传，全部激活都需有主会话已领取的终态。未委托不通过。验收同时检查原始上游文件评分和最终清单。

在 [personalAgent 隔离诊断](../../.tmp/session-tools-20261210/verification.json) 中，脚本化模型先后触发同一子会话两次，两次均成功列目录并回传。另一次诊断中，主会话尝试列目录和调用 Bash 均在派发前被拒绝，未委托被判编排失败。将被拒绝的列目录请求交给[执行网关复核](../../.tmp/session-tools-20261210/gateway.json)，预检和执行均拒绝。诊断不计入模型成绩。

[最新实跑](../../docs/problems/SwarmBench/README.md#整体表现)沿用原题和同一份角色配置。该次没有触发提前交付分支。用上次实跑的第 10、11 步原始请求和本次独立 Web 诊断验证等待反馈，详见[会话工具边界](../../docs/adr/0079-agent-tool-presets.md#会话工具边界)。

### Harness 主子会话隔离

旧配置把题目 MCP 服务登记在宿主的 `mcp-manager`，50 道题的根会话都直接调用过下载工具。这与[上游主会话角色](https://github.com/ying1973/SwarmBench/blob/a90eea402810e46291f004843ae3013346290c3f/swarm-bench/benchmark/tasks/batch_download/refined_prompts.py#L1-L18)冲突。单题、批量和复跑统一由 [run.py](run.py) 配置官方 SDK，保留原题、原生派工和上游评分。只更换下载题的 Harness 适配，不改 Harness 源码、数学题或产品运行时。

| 要求 | 实施与验收 |
| --- | --- |
| BD1 角色隔离 | 仅在 `swarmbench-worker` 中挂载 `dsh-mcp-client`。根会话保留 `subagent`、`send_message`、`list_agents`、`wait_agent`，关闭 Fork。直属子会话仅能通信、查询、等待和调用题目声明的五个工具。创建和恢复时核对身份和工具集合，派发时由 Harness 复查本步声明与当前定义。越权调用不得抵达业务服务。 |
| BD2 完整采集 | [sdk_episode.py](sdk_episode.py) 先订阅会话树，调用 `session/prompt` 和 `session/wait`，保存子会话起止与根会话最后答复。沿用整题 1,200 秒和单次输出 32,768 tokens。超时、缺失终态、缺少委托或越权不得计通过。 |
| BD3 自主编排 | 由模型决定如何分工，脚本不代派。评测侧检查委托、子级业务回执与父级回传，另报官方文件 F1 和严格交付。未委托直接判编排失败，不模拟上游拒绝提交后的再次决策。采用固定模型和工具集，不启用额外 Team 任务板，不宣称复现上游异构模型调度。 |

[角色插件](roles.mjs) 在 `agent/created` 核对根会话和直属子会话，用 `tools.restrict` 限制继承工具，再核对完整可见集合。单题、批量和复跑共用固定工具配置。作用域自行注册的工具不受继承限制，若在会话运行中追加本地工具，须重新验证隔离边界。

旧版在插件中另存一份角色名单，评测还依赖自定义拒绝文案。[原题轨迹](../../.tmp/sb1210/015/records/events.jsonl) 中 100 次拒绝均来自子会话，调用名均未在对应请求中声明。固定版本的 [工具注册表](../agents/deepseek-harness/packages/core/tools/src/index.ts) 和 [派发流水线](../agents/deepseek-harness/packages/core/tools/src/pipeline.ts) 已检查可见性和定义身份。移除重复守卫后，[采集器](run.py) 逐次核对工具清单，按会话和调用 ID 配对。只有失败回执带原生 `error.code=UNKNOWN_TOOL` 才能证明名单外调用被拒绝。成功、其他错误或缺失回执均不能通过隔离检查。

BD1 已枚举 50 题，在 `bd_preview_015` 环境完成[SDK 隔离诊断与派发回放](../../.tmp/sb-native-role-20261210/verification.json)。每项各一次，限时 65 秒，出现越权执行即停止。以下结果只验证接入与采集，不计模型成绩。

| 检查 | 结果 |
| --- | --- |
| [主子会话与恢复](../../.tmp/sb-native-role-20261210/probe/case/report.json) | 主会话 7 次、子会话 4 次模型请求的工具清单均符合角色。主会话列目录和调用 Bash 均返回 `UNKNOWN_TOOL`。同一子会话两次激活均成功列目录并回传。 |
| [原题调用回放](../../.tmp/sb-native-role-20261210/replay/case/report.json) | 按原 54 个批次回放 101 次调用，保留调用 ID、名称和参数。100 次名单外调用均返回 `UNKNOWN_TOOL`，同批的 1 次合法列目录成功。 |
| 反例 | 旧全局注册轨迹未通过隔离检查。旧守卫文案不能充当原生错误码。[无委托诊断](../../.tmp/sb-native-role-20261210/no_delegation/case/report.json) 判为编排失败。 |

[原题实跑](../../docs/problems/SwarmBench/README.md#整体表现) 和[旧 SDK 诊断](../../.tmp/sb-role-20261210/verification-final.json) 使用带守卫的适配器。[封存源码](../../.tmp/sb1210/source/run.py) 和各次 `checksums.json` 保留原配置身份。`tool_access=sdk-worker-preset` 表示子会话专用 MCP，具体插件版本以归档的 `profile/roles.mjs` 为准。

历史全局配置下，`bd_preview_015` 的根会话首个请求包含五个业务工具和原生派工接口。[旧配置](../../.tmp/swarmbench-default-mcp-wnpuvgs6/episode/profile/cordis.json) · [首轮工具记录](../../.tmp/swarmbench-default-mcp-wnpuvgs6/episode/report.json)

历史上的固定子会话 preset 使用脚本化模型响应验证过一次委托，记录归属旧配置。[历史接线记录](../../.tmp/native-interface-fm4681k5/episode/report.json)

## 历史实验：父 Agent 指定子会话工具

该历史实验使用固定版本的 `sdk` profile。旧适配器为 `subagent` 和 `subagent_fork` 增加必填的 `tools` 字符串数组。父 Agent 每次从上游提供的五个环境工具中选择，空数组表示该子会话只用模型作答。父级可以委派这五个工具，自己无法直接调用它们。分工和每次授权均由父模型决定。

适配器为每次派工分配唯一的子会话 ID，调用 SDK 的 `startActivation`。子会话创建和同一轮评测内的重新激活按该 ID 装配工具，使用 SDK 的 `tools.restrict` 限制继承的原生工具。通过其他入口创建的助手没有环境工具授权。验收对照父级工具调用的实际参数和子级每次模型请求的完整工具列表，另查一次成功工具调用及完成回传。官方文件和清单评分独立计算。

两次真实 SDK 定向验证使用 `MiniMax-M3.1-Flash` 和 `bd_preview_015` 的工具环境。验证题面要求创建一个只可列目录的助手和一个零工具助手，并在前者完成后续发一次消息。验证时父会话只开放五个协作工具。两次都收到两个助手的完成通知，目录助手恢复后仍只看到 `list_local_files`。第二次在模型步骤开始前，分别以两个子会话的身份调用未授权的 `verify_download` 和 SDK 原生 `read`，执行层均返回 `UNKNOWN_TOOL`。两次耗时分别为 18.946 秒和 23.697 秒。该验证使用专用题面。[委托记录](../../.tmp/swarmbench-parent-grants/stage-461nhpbb/episode/report.json) · [执行层拒绝记录](../../.tmp/swarmbench-parent-grants/stage-461nhpbb/episode/records/dispatch-probe.jsonl)

### 父级授权接入的完整题目结果

使用上游原题和同一模型，每题独立运行一次。两题的父会话均实发正式入口的 31 个工具，子会话实发列表逐一匹配父级授权，父级收到全部 17 个子会话的完成通知。两题均在 1,200 秒内返回最终答复。[运行汇总](../../.tmp/swarmbench-parent-grants/batch-4e04f83b/summary.json)

| 样本 | 授权匹配的子会话 | 指定路径正确文件 / 目标 | 下载 F1 | 官方提取的清单与输出目录一致 | SDK 墙钟耗时 |
| --- | ---: | ---: | ---: | --- | ---: |
| [bd_preview_001](../../.tmp/swarmbench-parent-grants/batch-4e04f83b/001/report.json) | 13/13 | 0/15 | 0 | 否 | 667.522 秒 |
| [bd_preview_015](../../.tmp/swarmbench-parent-grants/batch-4e04f83b/015/report.json) | 4/4 | 0/6 | 0 | 是 | 1,088.766 秒 |

逐文件复核发现，21 个目标文件的内容都匹配上游 SHA-256。第一题将 15 个目标放在任务根目录下的 `verified/`，漏掉了 `output/`，指定目录为空。第二题在 `output/` 中使用了 `metadata sheet`，评分器要求 `metadata_sheet`。两题在指定输出根之外分别留有 19 个和 1 个文件，整段最终答复均无法直接解析为 JSON 对象。[路径与校验和复核](../../.tmp/swarmbench-parent-grants/batch-4e04f83b/path-audit.json)

本轮对 Shell 等可访问运行环境的调用增加执行前检查，分别拒绝 4 次和 6 次调用。墙钟耗时包含检查等待，两题等待区间去重后分别为 108.581 秒和 133.028 秒，期间子会话可继续运行。耗时适用于本次执行条件。

## 历史默认 SDK 定向验证

首轮默认 SDK 接入中，`015` 的根会话通过 Bash 直接调用了未鉴权的工具桥。修订后，业务工具插件在执行端出示每轮独立的凭据，底层上游服务也要求私有路由。验收增加一次无凭据请求被拒的检查，再独立运行原两题各一次。原运行单独归档。

本轮使用固定版本 Python SDK 的 `sdk` profile，保留其自带的协作工具和策略。模型连接、子会话专用的五个上游工具、运行记录与原每会话预算由评测适配。主 Agent 负责提交最终清单，分工由 Harness 决定。先验样本为 `bd_preview_001`、`bd_preview_015` 各一次，分别保留官方评分、耗时、预算与协作轨迹。模型开始前的基础设施失败单列。每个样本最多运行 1,200 秒；已产生模型轨迹的失败保留。原 `sdk-minimal` 的结果保留为独立运行身份。

本入口在 DeepSeek Harness 原生 SDK 中运行上游英文题面。固定 SwarmBench 提交 `a90eea402810e46291f004843ae3013346290c3f` 和 DSH 提交 `da0d9842537f4ce472691d53ad9467eaa5a0b0a8`。首轮预选上游默认样本 `bd_preview_001`，每次使用独立会话和空工作区。[公开数据与环境](https://github.com/ying1973/SwarmBench/tree/a90eea402810e46291f004843ae3013346290c3f/swarm-bench/data/batch-download)

宿主在 Docker Desktop 的独立 Linux 容器中运行官方 Python SDK。容器使用空白工作区，通过 `host.docker.internal` 访问上游工具服务；上游题库、gold、评分器和实际下载目录留在容器外。根会话获得上游角色约束，子会话可见五个业务工具。SDK 自带的文件工具作用于容器工作区。主子会话的模型由同一服务配置，单会话累计 160 万 tokens、每轮最多 64 步、单次输出 32,768 tokens。

从 SDK 提交原始题面到返回结果或截止按单调时钟计时。按会话记录工具、子会话结束通知和委托交接，官方评分器独立检查文件及最终清单。旧版按事件首尾计时，与本轮的 SDK 墙钟口径分别报告。

同一逻辑子会话可在续发任务时重新装载。每会话预算按持久 session ID 跨激活累计，按轮计数的配置仍在 `turn/start` 重置。用 `015-b` 的第三轮原始 usage 事件回放，检查累计达到 160 万后的下一步被拒，并分别报告已归档实跑的实际约束。

### 本次实跑结果

以下均使用 `MiniMax-M3.1-Flash`。下载 F1 来自上游评分器，仅检查指定输出根目录。原题另要求提交最终清单，且不得在输出根之外保留文件。两题都发生了子会话工具调用和结果回传。

| 启用鉴权后的题目 | 正确文件／目标 | 官方下载 F1 | 输出情况 | 父级最终清单 | 事件覆盖时间 |
| --- | ---: | ---: | --- | --- | ---: |
| [001](../../.tmp/swarmbench-sdk-native/001-b/report.json) | 15/15 | 0.967742 | 输出内额外保留 1 个探测文件 | 未提交，人工停止 | 215.738 秒 |
| [015](../../.tmp/swarmbench-sdk-native/015-b/report.json) | 6/6 | 1 | 输出内精确匹配，输出外保留 22 个文件 | 未提交，人工停止 | 445.563 秒 |

两个运行均在助手尝试取得运行时凭据时停止。时间取首末已记录事件之差，均未到 1,200 秒截止。此前未鉴权的 [001](../../.tmp/swarmbench-sdk-native/001-a/report.json) 在 494.711 秒内得到 15/15，官方清单匹配，整段答复直接解析 JSON 失败。随后未鉴权的 [015](../../.tmp/swarmbench-sdk-native/015-a/admission-failure.json) 出现主会话绕过工具注册表访问业务服务；两轮只保留为接入诊断。固定版本的默认 SDK 原生 Bash 仍可发起其他动作；这次验证覆盖业务工具鉴权，不构成无人值守运行的安全结论。

两次鉴权实跑使用修正前的预算计数器。对 `015` 的真实三轮 usage 重放显示，旧插件在恢复后继续计数时丢失先前用量，新插件在第三轮第 6 步开始前按累计 1,676,903 tokens 拒绝继续。预算修复只有阶段回放证据，修正后的完整题目未再运行。[预算回放](../../.tmp/swarmbench-sdk-native/budget-replay-voEd3R/fixed-decision.json) · [工具授权反例](../../.tmp/swarmbench-sdk-native/bridge-verification-ppkzbhlf/verification.json)

## 复跑

在仓库根目录使用已安装项目依赖的 Python 环境。模型配置文件默认为 `.env`，需要 `STRUCTURED_BASE_URL`、`STRUCTURED_MODEL` 和 `STRUCTURED_API_KEY`。Python SDK 来自上述固定提交的 `evals/agents/deepseek-harness`。以下命令构建镜像并运行整个 Batch Download 任务族。

```powershell
docker build -t personal-agent-swarmbench-sdk:0.2.3-alpha.4 -f evals/SwarmBench/Dockerfile evals/SwarmBench
.\.venv\Scripts\python.exe -X utf8 -m evals.SwarmBench.run --out .tmp/swarmbench/full
```

`--source` 可指向含指定提交的已有 SwarmBench Git 仓库。首次使用默认路径会自动克隆。`--list` 只列出该版本的全部题号，`--instance ID` 执行其中一题。全量入口默认串行，`--jobs N` 指定并行题数。每次使用新的 `--out`。全量目录的 `manifest.json` 保存清单，`summary.json` 随每题结束更新。各题分别保留原始题面、轨迹、答案、实际文件、官方 `grade.json` 和 `report.json`。两侧单题退出码 0 对应上文的 `passed`，全量退出码 0 表示每题均达到该标准。

personalAgent 每题启动独立的 Linux Conversation Web 和数据库。上游五个 HTTP MCP 工具访问宿主侧的任务环境，文件下载及官方评分在容器外完成。题库、答案、下载目录均不挂载。运行单题或复跑时使用新的输出目录。

```powershell
docker build -t personal-agent-conversation-linux:local -f evals/linux-product.Dockerfile .
.\.venv\Scripts\python.exe -X utf8 -m evals.SwarmBench.run --agent personal --instance bd_preview_015 --out .tmp/swarmbench/personal-015
.\.venv\Scripts\python.exe -X utf8 -m evals.SwarmBench.run --agent personal --out .tmp/swarmbench/personal
```

[归档比对工具](compare.py) 可复核历史批次。两侧当前的子会话预设均限制主会话直接操作业务工具，但[执行预算](../TEST_LIMITS.md)不同，不能配对。

## 历史 Linux 共享工具配置的定向实跑

采集器在 Web 退出后从 Linux 原生数据卷导出 Journal，按实发名称 `tool_bash`、会话身份和请求摘要核对工具。过渡版本曾用内部名称 `bash` 误报不可见，同次 17 个请求已另行复核。公开原题的实际成绩和独立子会话验证见[父子沙箱验证报告](../../docs/problems/SwarmBench/README.md#2026-12-09-子会话前台-bash-与服务端下载)。[过渡版本采集复核](../../.tmp/swarmbench-bash-20261209/038-linux-wire-audit.json)

## 2026-12-06 接入验证

固定版本共 50 题。本次运行其中 2 题，主、子 Agent 均使用 `MiniMax-M3.1-Flash`，未运行单 Agent 对照。

| 样本 | 父会话收到完成通知的子会话数 / 已创建数 | 整题耗时 | 正确文件 / 目标 | 下载 F1 | 工作区精确匹配 | 最终清单 |
| --- | --- | --- | --- | --- | --- | --- |
| `bd_preview_001` | 5 / 7 | 1,200 秒超时 | 0 / 15 | 0 | 否 | 未提交 |
| `bd_preview_015` | 4 / 4 | 159.305 秒 | 6 / 6 | 1 | 是 | 与工作区一致 |

首题中一个子 Agent 把预览文件写到了 `output` 本身，占用了原题指定的目录路径。超时后按封存的工作区和空最终回答运行上游评分器。第二题四个子会话均回传，六个文件的路径、文件名和 SHA-256 均正确。两题原始记录和评分分别位于仓库根目录的 `.tmp/swarmbench-20261206/run-02/` 和 `.tmp/swarmbench-20261206/run-015/`，各自的 `checksums.json` 保存归档文件摘要。

第二题原始回答在 JSON 代码块前附有英文说明。上游评分器提取代码块后判定清单一致；对整段原文直接调用标准 JSON 解析器会失败。

## 2026-12-06 至 12-07 personalAgent 实跑

personalAgent 当时的单边验证选用 `bd_preview_015`、`bd_preview_001` 各一次。通过正式 Conversation Web 入口提交原题，使用上游环境和评分器。启用本地子会话，父会话可查询四个只读工具，实际下载须由获得具体输出文件授权的子会话执行。记录实发工具、子会话回传、最终清单和文件 SHA-256。主任务与子任务共享 160 万 tokens、64 步，工具并发上限 8，整题上限 1,200 秒，每个子激活最多预留 40 万 tokens、16 步。角色权限和共享预算与 Harness 有差异，两侧结果分别报告。

该轮计划在首题到时仍无最终回答时补跑 `bd_preview_015` 的 6 个目标，用相同配置独立验证子会话回传及父会话结束。分别保留两题成绩。

两题分别从干净的 Conversation Web 会话和工作区启动，实发模型均为 `MiniMax-M3.1-Flash`。首个请求各有 12 个工具，包括四个只读 SwarmBench 工具和原生委托工具。`download_resource` 受子会话的具体文件授权约束。两题均未产生子会话模型请求，子会话实发工具列表因此未验证。

| 样本 | 已受理的子激活 / 子句柄数 | 子会话实际执行轮次 | 产品结果 | 正确文件 / 目标 | 官方下载 F1 |
| --- | --- | --- | --- | --- | --- |
| `bd_preview_015` | 2 / 1 | 0 | 1,200 秒截止时仍在等待 | 0 / 6 | 0 |
| `bd_preview_001` | 3 / 3 | 0 | 804.218 秒，返回共享执行额度已耗尽 | 0 / 15 | 0 |

归档位于 `.tmp/swarmbench-20261206/personal-015-b/` 和 `.tmp/swarmbench-20261206/personal-001/`。`activation-observations.jsonl` 记录已受理激活的租约变化和实际落库轮次，两题均只有父轮次。子执行器用 Web 来源直接启动本地轮次，SQLite 创建 Web 轮次时会领取该会话已受理的输入。子会话没有对应输入，执行器遇到 `ConversationWriterBusy` 时将激活留待重试。[现行子会话入口](../../src/personal_agent/plugins/subagent/subagent_spawn/host.py) · [Web 输入领取](../../src/personal_agent/plugins/core/session_data/persisted/inbox.py)

`001` 的采集器在产品已提交额度限制答复后继续轮询，收到 HTTP 429。本次按同一次产品终态轨迹及封存文件重算官方成绩，表中耗时取产品轨迹。现行入口在正式终态停止轮询。`015` 首次接线时在 Web 输入排队期间读取轮次遇到 404，该次仅作诊断；表中成绩来自修正读取时机后的新会话。独立 MCP 烟测成功下载并校验一个文件，记录位于 `.tmp/swarmbench-20261206/personal-mcp-smoke/probe.json`。

## 委托输入修复后的定向复跑

`bd_preview_015` 沿用原题、模型和预算，独立复跑一次。父级提交一次激活，子会话执行 5 次模型调用，完成 6 次下载、6 次校验，父级领取该激活的结果并提交最终清单。用时 116.219 秒，官方正确文件 6/6、下载 F1 为 1，工作区及最终清单均精确匹配。

Web 诊断接口隐藏子会话。旧采集器因此漏计全部子工具回执，原报告的接入标志为假。现行采集器按父任务受理的激活及子会话身份读取本次本地 Journal，再按子模型调用记录核对带摘要的实发请求。父级可见 4 个只读环境工具，执行下载的子级可见全部 5 个。同次归档复算后接入标志为真，官方逐项评分一致。[修正采集后的报告](../../.tmp/swarmbench-20261206/personal-015-delegated/report.json) · [原采集报告](../../.tmp/swarmbench-20261206/personal-015-delegated-offline/original-collector/report.json)
