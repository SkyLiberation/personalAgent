# SwarmBench Batch Download

## 验证范围与入口

personalAgent 对照使用同一份固定版本题单、题面、独立任务环境和官方评分器，按同一套文件与原始答复判据统计。通过生产 Conversation Web 提交原题，在生产 MCP 配置中注册同一组上游工具。开启原生本地委托能力，工具投影和调用沿用产品策略。两个入口均允许直接作答，委托次数只作观察。每侧每题运行一次，启动阶段发生且无模型调用的基础设施故障可另存重试；保留原始故障。比较结果归档到 [SwarmBench 对照报告](../../docs/problems/SwarmBench/README.md)。

本轮全量验证覆盖固定提交的 Batch Download 任务族。入口从上游 `tasks/task.jsonl` 枚举全部 ID。单题与全量共用相同的题面读取、SDK 配置、工具、截止和官方评分，每题启动独立进程、会话、容器和下载目录。全量运行记录选中的完整清单，逐题保存终态、官方得分和错误；报告区分已评分题、满分题、到时退出和基础设施失败。完整覆盖要求清单内每道题都有可追溯结果，基础设施失败不能记作模型成绩。

汇总中的 `passed` 统计正常完成且官方下载得分为 1 的题目。`complete_user_results` 还核对所有题面共同的交付要求：整段最终答复须是指定结构的 JSON 清单，清单与实际输出一致，指定目录外没有额外文件。两项都沿用原始答复和封存工作区。

评测在官方 `sdk` profile 自带的 `mcp-manager.config.servers` 中登记本题的 Batch Download MCP 服务。Harness 自行发现服务提供的工具，并按默认规则向会话公开。根会话可以直接使用题目工具，模型也可以通过原生派工接口创建助手。上游多 Agent 模式另有主会话只能委派的限制，两种运行条件应分别报告。

入口提交上游原题，使用独立工作区、1,200 秒截止、32,768 tokens 单次输出上限和官方评分。报告根据 SDK 事件记录各会话实际看到和调用的工具，以及实际发生的委托。入口成功条件为 SDK 返回最终答复且官方任务得分为 1。

在 `bd_preview_015` 的工具环境中，SDK 自动请求 MCP 工具目录，根会话发出的首个模型请求中包含五个业务工具和原生派工接口。接线检查在接收该请求后结束，未执行模型决策或整题评分验收。[默认 MCP 配置](../../.tmp/swarmbench-default-mcp-wnpuvgs6/episode/profile/cordis.json) · [首轮工具记录](../../.tmp/swarmbench-default-mcp-wnpuvgs6/episode/report.json)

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

`--source` 可指向含指定提交的已有 SwarmBench Git 仓库。首次使用默认路径会自动克隆。`--list` 只列出该版本的全部题号，`--instance ID` 执行其中一题。全量入口默认串行，`--jobs N` 指定并行题数。每次使用新的 `--out`。全量目录的 `manifest.json` 保存清单，`summary.json` 随每题结束更新。各题分别保留原始题面、轨迹、答案、实际文件、官方 `grade.json` 和 `report.json`。单题退出码 0 表示 SDK 返回完成答复且官方得分为 1；全量退出码 0 表示每题均达到该标准。清单一致性与输出目录以外的文件另列。

personalAgent 入口需要 Docker 和 `pgvector/pgvector:pg17`。每次运行使用独立数据库、Web 进程和下载工作区。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m evals.SwarmBench.run --agent personal --out .tmp/swarmbench/personal
```

两侧全量运行结束后，可在宿主逐题核对题面、解压后的上游文件、评分、下载文件和归档摘要，并输出配对数据。需要合并模型启动前的失败重试时，通过 `--deepseek-recovery` 或 `--personal-recovery` 传入单独封存的批次。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m evals.SwarmBench.compare --deepseek .tmp/swarmbench/full --personal .tmp/swarmbench/personal --out .tmp/swarmbench/comparison.json
```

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

归档位于 `.tmp/swarmbench-20261206/personal-015-b/` 和 `.tmp/swarmbench-20261206/personal-001/`。`activation-observations.jsonl` 记录已受理激活的租约变化和实际落库轮次，两题均只有父轮次。子执行器用 Web 来源直接启动本地轮次，SQLite 创建 Web 轮次时会领取该会话已受理的输入。子会话没有对应输入，执行器遇到 `ConversationWriterBusy` 时将激活留待重试。[本地子会话入口](../../src/personal_agent/orchestration/local_child_agent.py) · [Web 输入领取](../../src/personal_agent/infra/storage/sqlite_session_inbox.py)

`001` 的采集器在产品已提交额度限制答复后继续轮询，收到 HTTP 429。本次按同一次产品终态轨迹及封存文件重算官方成绩，表中耗时取产品轨迹。现行入口在正式终态停止轮询。`015` 首次接线时在 Web 输入排队期间读取轮次遇到 404，该次仅作诊断；表中成绩来自修正读取时机后的新会话。独立 MCP 烟测成功下载并校验一个文件，记录位于 `.tmp/swarmbench-20261206/personal-mcp-smoke/probe.json`。

## 委托输入修复后的定向复跑

`bd_preview_015` 沿用原题、模型和预算，独立复跑一次。父级提交一次激活，子会话执行 5 次模型调用，完成 6 次下载、6 次校验，父级领取该激活的结果并提交最终清单。用时 116.219 秒，官方正确文件 6/6、下载 F1 为 1，工作区及最终清单均精确匹配。

Web 诊断接口隐藏子会话。旧采集器因此漏计全部子工具回执，原报告的接入标志为假。现行采集器按父任务受理的激活及子会话身份读取本次本地 Journal，再按子模型调用记录核对带摘要的实发请求。父级可见 4 个只读环境工具，执行下载的子级可见全部 5 个。同次归档复算后接入标志为真，官方逐项评分一致。[修正采集后的报告](../../.tmp/swarmbench-20261206/personal-015-delegated/report.json) · [原采集报告](../../.tmp/swarmbench-20261206/personal-015-delegated-offline/original-collector/report.json)
