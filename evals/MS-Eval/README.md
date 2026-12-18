# MS-Eval 动态角色与专家预设评测

`arxiv-survey-presentation` 要求从模拟 arXiv 数据和研究方法指南整理文献，交付 `Survey_Data.xlsx` 和 `NLP_Survey.pptx`。本入口固定 [MS-Eval `4c1bbd3`](https://github.com/LINs-lab/MS-Eval/tree/4c1bbd3dc0d736623bba563e56cfd8666f85daac) 及其 [Toolathlon-Gym `872ebef` 原题、原件和评分器](https://github.com/Danield21/toolathlon_gym/tree/872ebef73f170a565136d4521ddb02b41872362e/tasks/finalpool/arxiv-survey-presentation)。

## 50 题范围与验收

原接入只支持一题的 21 个工具。批量入口按题目环境声明装配模拟服务，两端复用同一选题、环境与评分流程。公开题面来自 `tasks/finalpool/<id>/docs/task.md`，选择范围来自 `data/oracle166` 的文件名。委派参考和评分逻辑对模型不可见。

| 编号 | 规格 | 验收 |
| --- | --- | --- |
| MS-5 | 保留原论文题。其余从服务仅含文件系统、Excel、邮件、日历、Snowflake、Word、Notion、Canvas、PDF、表格、PPT 和表单的 53 题中，按题号的 UTF-8 SHA-256 升序取 49 题。 | 50 个不同 ID，预先固定题面和评分器摘要，按上游类别统计 20 道需要委派、30 道无需委派。只在评分阶段消费类别。 |
| MS-6 | personalAgent 最多并行 4 题，DSH 最多并行 3 题。每题独占离线数据库、工具容器、会话树和工作区，执行上游预处理和确定性评分。 | 记录每题起止、工具权限、模型调用、终态、原始评分和校验和。单题与批量复用同一适配。技术错误单列，禁止用其他题替换。 |
| MS-7 | 沿用 7 种角色。主模型决定是否委派。工具按上游服务和操作名对齐。 | 单列角色核查、文件或业务状态评分和完整交付。未委派不计为选角通过。按各题原评分器判断结果，另核查论文题的两份交付物归属。 |

[额度依据](../TEST_LIMITS.md#先更新文档再扩大预算)来自两次 64 步耗尽的实跑。历史扩展组每题整树共享 160 步和 800 万 token，等待 1,800 秒。DSH 当前限额见[移除整树预算复测](#dsh-移除整树预算复测)。以历史单题约 201 秒估算，三路采集约 57 分钟，另计启动和预处理。先预检、再以首批实跑核对接入，遇到公共环境错误暂停派发。失败复跑独立归档，不因得分低而换题。

## 专家预设与运行环境

| 编号 | 规格 | 验收 |
| --- | --- | --- |
| MS-1 | 根模型自行决定是否派工、创建几个子会话和选择什么角色。 | 归档题面、模型、预算、终态。禁止按题号或参考分工配置角色。 |
| MS-2 | [环境适配](gym.py) 只启动题目需要的模拟服务。 | 每题从固定数据库转储开始，在无外网的 Docker 网络中预处理，模型工具容器不挂载评分器和参考答案。 |
| MS-3 | 同一数据库和工作区在模型结束后交给上游评分器。按 Python 模块启动 `evaluation.main`，让相对导入能找到同包的检查器，保留评分脚本目录的导入路径。 | 保存退出状态和评分日志。`canvas-pdf-grade-gsheet` 必须执行 Excel、在线表格和邮件三项检查。模型提交、技术故障、未完成和得分分列。 |
| MS-4 | [预设装配](presets.py) 读取[官方专家配置](https://github.com/Danield21/toolathlon_gym/tree/872ebef73f170a565136d4521ddb02b41872362e/kimi_harness/assets/subagents_spec)。 | 预检 7 个注册项。核对根会话 `agent_preset` 枚举、模型选择、子会话绑定、系统提示和请求工具清单。 |

`plan` 使用上游的只读匹配规则。`academic-literature-researcher`、`web-domain-researcher`、`enterprise-data-analyst`、`financial-market-analyst`、`office-report-builder`、`external-workflow-operator` 分别取上游工具白名单和本题实际工具的交集。角色缺少对应服务时不补充其他权限。通过 DSH 的 `persona` 插件挂载角色正文，[运行守卫](roles.mjs) 要求根会话显式选择预设，子会话不能继续派工。主模型可以多次选择同一角色。

接入沿用 DSH 的 SDK 委派和完成协议。工具使用 `mcp__mseval__服务名__操作名`。无文件服务的题额外提供只读目录和文件读取。论文题的网页工具限本地指南。禁用原生终端和 Kimi 本地工具，包括 `python_execute` 和 `claim_done`。任务后台均为隔离的模拟服务。未实现官方 Kimi 全套生命周期，原评分脚本通过和正常提交同时成立也只作为本适配的结果，不计算官方 DA、OU 或 MSQ。

## personalAgent 动态角色验证

MS-8。原 personalAgent 入口只允许论文题，工具组也未启用委派。单题、批量和续跑改用与 MS-5、MS-6 相同的任务清单和评分器，移除独立论文题宿主。使用正式 Web 入口、英文原题与英文指令。评测 Profile 在现有评测插件上增加 `dynamic-role`，启用 `delegation`、`extensions` 和 `conversation_control`。仅开放本地成员和本题隔离的 MCP 服务。模型自主选择普通派工、指定角色与工具或独自处理。禁止注入委派标签、角色建议和答案。

MS-9。按[额度依据](../TEST_LIMITS.md#先更新文档再扩大预算)运行一次固定 50 题，最多同时 4 题。预检检查独立环境、正式装配和能力清单，不提交题面。正式运行核对主模型实发工具、派工回执、子请求角色与工具范围、主会话最终答复及上游成绩。技术中断单列，仅补跑缺分或无效题，正常耗尽保留成绩。首批两题出现观察或关闭中断，Web 宿主的 15 秒清理期内仍有模型请求在结束。补跑将本机状态查询的单次 30 秒上限改为剩余观察时间，独立的进程清理上限改为 150 秒，允许在途请求结束。模型请求仍限 60 秒，题目采集仍限 1,800 秒。按上游委派标签分组统计。两端子任务预算和权限不同，各自报告，不能据此推断动态角色的独立收益。[关键结果](../../docs/problems/MS-Eval/README.md)

### 移除预算插件复测

MS-10。上次 8 道有效动态派工题有 6 道耗尽共享额度。用 `--agent personal --no-budget` 从同一评测 Profile 去掉 `budget`，保留 `dynamic-role` 和普通委派。固定 MS-5 的全部 50 题，按 MS-6 四路并行。每题新建 Web 会话，检查实发工具、角色范围和上游评分，另统计激活次数、拒绝、停止原因、用量、耗时和主会话终答。按同题有效交集比较两次历史运行，未控随机性、服务负载与采集清理差异单列。技术中断只补跑一次，任何有效零分均保留。四路共同故障暂停派发，先核对环境。

`plan.json` 的 `budget` 和 `max_agent_calls` 为空表示没有累计上限。Web 设置快照保留同样的部署数字，须结合装配清单判读。MS-10 当时的子激活、模型单次输出、并发、授权、后台截止和观察时间仍有边界，见[评测限额](../TEST_LIMITS.md#先更新文档再扩大预算)。预检与续跑沿用同一参数，汇总命令只传入相同配置的归档。

### 流式等待超时复测

MS-12。按 [ADR 0098](../../docs/adr/0098-model-stream-idle.md)重测 MS-10 首轮或补跑发生过模型超时的 `sf-hr-compensation-pdf-notion`、`sf-hr-satisfaction-analysis`、`ppt-snowflake-executive`、`sf-sales-trend-word-pdf`，以及观察超时的 `canvas-grade-summary`、`canvas-quiz-analysis-ppt`、`canvas-grade-distribution-gform`、`canvas-quiz-performance-excel`、`canvas-late-submission-gcal`、`canvas-course-feedback`。

沿用 MS-10 的模型、上游、无预算插件、2 个活跃子会话和四路并行。按历史 6 题用满观察窗、其余约 6 至 15 分钟估算，预留三批观察时间及环境开销。先收集、预检，再逐题各跑一次。连续 4 次技术中断先查环境，仅接续未启动题。核对实发配置、长响应、重试、终答及原始评分。模型等待与观察窗口分别统计。按题替换旧结果，保留未复测题的原身份，不用随机两次任务得分推断机制收益。

### 子会话累计限制复测

MS-13。按 [ADR 0100](../../docs/adr/0100-child-activation.md) 对 MS-12 的 `canvas-grade-summary` 做一次定向验证。沿用 `--agent personal --no-budget`、2 个活跃子会话和 1,800 秒观察窗口。取消每次子激活的累计 token 和步数配额，按实发模型请求核对越过旧阈值后的动作和交回。独立归档，原 50 题成绩保持历史配置身份。

### 默认子会话并发复测

MS-15。按 [ADR 0100](../../docs/adr/0100-child-activation.md) 移除两端的子会话数覆盖。personalAgent 只传本地委派开关和截止时间，计划记录解析后的默认值。DSH 加载默认的 `subagent` 配置。两端均默认最多同时活跃 8 个子会话，保留 DSH 深度 1 和各自的题间并行度。

固定 `canvas-grade-summary`，沿用 MiniMax-M3.1-Flash、原题、独立环境和上游评分器。两端先收集和预检，再并行各跑一次，分别封存。每端观察 1,800 秒。personalAgent 继续使用 `--no-budget`，无整树累计上限，上次约 4,620 万 token。DSH 沿用 160 步、800 万 token 的整树停止阈值。检查默认值、实际并发、压缩、终答、工作簿和评分。技术中断与有效零分分列，单题结果不并入 50 题，不据此推断并发收益。

### DSH 移除整树预算复测

MS-16。MS-15 的 DSH 在第 84 步达到整树 token 上限，未交付工作簿。移除 MS-Eval 给 DSH 添加的累计 token 和步数拦截，保留角色和工具授权。DSH 默认不再装配该预算，运行计划的 `budget` 为空。按原生会话的 `step/start` 和模型用量事件统计，旧归档仍按原预算记录核对。

对 `canvas-grade-summary` 先收集并预检，再独立跑一次 DSH。沿用 MS-15 的镜像、模型、题目、工具、角色、默认并发 8、单次输出 32,768 token 和 1,800 秒等待。上一轮 118.84 秒消耗 9,329,106 token，本轮用量可能显著增加。检查预算配置与实际停止原因、越过旧阈值后的动作、子会话交回、上下文压缩、主会话终答和上游评分。技术中断与有效零分分列。独立归档，不合并到历史 50 题。

### DSH 原生单次输出复测

MS-17。MS-16 的两个子会话末次输出各达到 32,768 token。按用户要求，MS-Eval 不再给 DSH 指定单次输出上限。省略 [SDK 初始化](../deepseek_runtime.py)和[模型配置](../mcp_harness_profile.py)中的 `maxTokens`。按 DSH 固定版本的[模型适配器](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/llm/llm-pi-ai/src/adapter.ts#L398)，模型目录的能力估值不直接充当请求上限。`plan.json` 中 `output_tokens` 为空表示评测未指定，由底层模型和服务决定实际边界。其他数据集的 DSH 调用保留原设置。

DSH 与 personalAgent 并行重跑 `canvas-grade-summary`，隔离环境、独立封存。DSH 沿用 MS-16 的模型、镜像、工具、角色、默认并发 8、无整树预算和 1,800 秒等待。上轮已知用量约 5,606 万 token，本轮可能更高。personalAgent 沿用 MS-15 的 `--no-budget`、默认并发 8 和相同观察窗，前次约 2,249 万 token。按 [ADR 0100](../../docs/adr/0100-child-activation.md) 在普通主子决策中省略输出限制，检查实际请求和容量预留。先收集与预检，再各运行一次。核对运行计划、模型配置、主子会话请求头、最长输出、终态、工作簿和上游评分。保留技术中断，独立归档，不按结果重抽。

### 90 分钟单题复测

MS-18。用户将 DSH 和 personalAgent 的单题等待上限改为 90 分钟。MS-15 的 personalAgent 和 MS-16 的 DSH 都曾在 30 分钟截止，后者当时仍在复核数据。MS-17 启动时已固定原期限，保留原运行身份。MS-17 首次 Web 采集在发送前发现尝试记录合并丢失 `requested_output_tokens` 的显式空值。用该次修订回放，核对合并时保留嵌套字段，再从隔离代码快照运行。

对 `canvas-grade-summary` 按同一修复后版本预检，再并行各跑一次。DSH 的 SDK 等待、personalAgent 的 Web 观察和后台任务截止统一为 5,400 秒。保留 MS-17 的模型、角色、权限、默认并发 8、无整树预算和原生输出策略。按此前 30 分钟记录估算，完整运行两端已知用量合计可能超过 2 亿 token。单次模型流空闲、工具超时和清理等待不变。核对实发输出参数、终态、用量、交付与独立评分。单题归档与此前 30 分钟配置分列。

## Deep Agents 单题诊断

MS-11 要核对另一个可直接运行的 Agent 在大量成绩明细下如何分工和交付。固定 `canvas-grade-summary`，使用与历史定向运行相同的 MiniMax-M3.1-Flash、原题、服务和上游评分器。先预检，真实运行一次，不按结果重抽。只作单题设计分析，不能并入 50 题排名。

通过独立 Python 进程调用 [LangChain Deep Agents](https://docs.langchain.com/oss/python/deepagents/overview) 的 `create_deep_agent`，使用默认通用子智能体和内存文件系统。统一告知模型内部草稿与 MCP 交付的边界，不指定分工、解法或题目专用工具。每题核对 MCP 名单与模型实发声明，记录模型用量、工具调用、委派、终态和上游原始评分。按 MS-6 的环境隔离要求运行，限制整树 160 次模型请求、已报用量达到 800 万 token 后停止新请求、单次最多输出 32,768 token、运行 1,800 秒。执行图设置 `max_concurrency=2`。超时、技术异常和未交付分别记录。

以仓库 Python 启动评测，单独安装 [SDK 适配](deepagents_adapter.py) 校验的五个包。[执行进程](deepagents_worker.py) 通过标准输入接收连接配置。模型走非流式 Chat Completions，未传采样参数和 seed，读取超时 60 秒，SDK 最多重试两次。工具回调记录调用，`sdk/` 记录实发请求、响应和传输异常。统计委派以 `task` 工具启动为准，不能据此确认交付。预检和实跑分别使用新目录，汇总只读取实跑。

```powershell
$py = ".\.venv\Scripts\python.exe"
$src = ".tmp/ms-eval/upstream"
$da = ".tmp/ms-eval/da-env"
uv venv $da --python $py
$worker = "$da/Scripts/python.exe"
uv pip install --python $worker deepagents==0.7.53 langchain==1.7.0 langgraph==1.3.4 langchain-openai==1.8.10 langchain-mcp-adapters==0.3.2
$arm = @("--upstream", $src, "--agent", "deepagents", "--deepagents-python", $worker, "--jobs", "1", "--case", "canvas-grade-summary")
& $py -B -X utf8 -m evals.MS-Eval.run @arm --collect
& $py -B -X utf8 -m evals.MS-Eval.run @arm --preflight-only --output .tmp/ms-eval/da-check
& $py -B -X utf8 -m evals.MS-Eval.run @arm --output .tmp/ms-eval/da-01
& $py -B -X utf8 -m evals.MS-Eval.summary --upstream $src --output .tmp/ms-eval/da-summary.json .tmp/ms-eval/da-01
```

## 准备

从仓库根执行，确保 Docker、仓库 Python 环境和模型配置就绪。

```powershell
git clone https://github.com/LINs-lab/MS-Eval.git .tmp/ms-eval/upstream
git -C .tmp/ms-eval/upstream checkout --detach 4c1bbd3dc0d736623bba563e56cfd8666f85daac
git -C .tmp/ms-eval/upstream submodule update --init toolathlon_gym
$gym = (Resolve-Path .tmp/ms-eval/upstream/toolathlon_gym).Path
docker build --build-context "gym=$gym" -t personal-agent-ms-batch:872ebef -f evals/MS-Eval/Batch.Dockerfile evals/MS-Eval
docker build -t personal-agent-swarmbench-sdk:0.2.3-alpha.4 -f evals/SwarmBench/Dockerfile evals/SwarmBench
```

## 运行

```powershell
$py = ".\.venv\Scripts\python.exe"
$src = ".tmp/ms-eval/upstream"
& $py -B -X utf8 -m evals.MS-Eval.run --agent personal --no-budget --upstream $src --jobs 4 --output .tmp/ms-eval/no-budget-01
& $py -B -X utf8 -m evals.MS-Eval.run --agent personal --upstream $src --collect
& $py -B -X utf8 -m evals.MS-Eval.run --agent personal --upstream $src --jobs 4 --preflight-only --case arxiv-survey-presentation --output .tmp/ms-eval/pa-check
& $py -B -X utf8 -m evals.MS-Eval.run --agent personal --upstream $src --jobs 4 --output .tmp/ms-eval/pa-01
& $py -B -X utf8 -m evals.MS-Eval.summary --upstream $src --output .tmp/ms-eval/pa-summary.json .tmp/ms-eval/pa-01
& $py -B -X utf8 -m evals.MS-Eval.run --agent deepseek --upstream $src --collect
& $py -B -X utf8 -m evals.MS-Eval.run --agent deepseek --upstream $src --preflight-only --case arxiv-survey-presentation --output .tmp/ms-eval/preflight-01
& $py -B -X utf8 -m evals.MS-Eval.run --agent deepseek --upstream $src --jobs 3 --output .tmp/ms-eval/run-01
& $py -B -X utf8 -m evals.MS-Eval.summary --upstream $src --output .tmp/ms-eval/summary.json .tmp/ms-eval/run-01
```

每次运行使用新目录。单题、批量和技术失败复跑共用入口，重复传入 `--case` 可选取清单子集。personalAgent 默认 4 个进程，DSH 默认 3 个进程，空闲进程补入下一题。连续达到并发数的技术错误会暂停新任务，已启动的任务继续收尾。预检只初始化模型宿主和工具，不提交题目。`--model-env` 默认使用仓库根目录的 `.env`。

`plan.json` 记录题目、镜像、预算与代码身份。`report.json` 随每题结束更新。每题保留预处理、环境与工具清单、会话树、角色审计、用户答复、工作区和 `evaluation.log`。评分器退出码 0 和 1 分别记通过和未通过，异常退出单列。校验清单在单题和整组结束后封存。汇总命令按先后顺序接受多份独立归档，只允许补充未运行或技术失败的题。模型用量按全树记录，采集耗时排除环境准备和独立评分。

### 暂停后续跑

模型服务拒绝请求时，评分器可能已经给残留产物打分。汇总保留原分，只把 `finished` 且已获 0 或 1 分的样本计入有效分母。正常达到步骤或 token 上限仍按原分计，不因没答复重跑。汇总核对固定版本的输入、归档校验和与运行配置，`pending` 按原清单顺序列出技术中断及未启动题。单列全部尝试的已知用量，未上报用量的调用保留缺失数。

Web 超时退出时，SQLite 可能还有已提交的记录只保存在预写日志（WAL）中。汇总先校验归档。若 WAL 非空，将会话库和 WAL 一起复制到临时目录，由 SQLite 只读打开副本并检查完整性，失败则停止汇总。核对前后原件校验和必须一致。恢复的派工记录仅用于审计，不补记终答或分数。

确认服务恢复后，在上面的 PowerShell 会话中运行以下命令。personalAgent 续跑用 `--agent personal --jobs 4` 及对应的汇总和运行目录。若有多次暂停，汇总时按先后传入所有运行目录，下一次使用最新汇总和新目录。

```powershell
$pending = (Get-Content -Raw .tmp/ms-eval/summary.json | ConvertFrom-Json).pending
if ($pending.Count -gt 0) {
    $cases = foreach ($id in $pending) { "--case"; $id }
    & $py -B -X utf8 -m evals.MS-Eval.run --upstream $src --agent deepseek --jobs 3 --output .tmp/ms-eval/run-02 @cases
    & $py -B -X utf8 -m evals.MS-Eval.summary --upstream $src --output .tmp/ms-eval/summary-02.json .tmp/ms-eval/run-01 .tmp/ms-eval/run-02
}
```

## 历史定向验证

使用 `MiniMax-M3.1-Flash` 和同一上游题面，两边各完成 1 次，共 1 组有效文件评分。实际模型请求均包含预检确认的 21 个题内 MCP 工具。personalAgent 运行快照确认 Goal、Goal Verifier、Answer Verifier 均关闭。

| Agent | 上游文件评分 | 主模型步骤 | 运行耗时 |
| --- | ---: | ---: | ---: |
| DeepSeek Harness | 37/37 | 39 | 89.70 秒 |
| personalAgent | 37/37 | 43 | 148.02 秒 |

两边均交付一个含三张工作表的 Excel 文件和一个含九页幻灯片的 PowerPoint 文件。两份工作簿的汇总值列均为字面值。运行耗时包括各侧 Agent 启动，单次样本只报告实测结果。评测使用双方共有的题内工具子集，未验证子智能体委派。personalAgent 使用 `4aab772` 上的当前工作树，补丁摘要随运行归档。

本地归档位于 `.tmp/ms-eval-20261201/run-01/`，校验清单 SHA-256 为 `01eb6f17a351b24801ce01d5a9e94cb9f32016a7dc9df132ee4b18c05d6bd95f`。

## 历史通用子智能体验证

原题要求把两份最终文件的写入交给指定子智能体。每个文件可以由同一个或不同的子智能体完成。同一文件的写入归属于唯一子会话，父会话和其他子会话不能写入该文件。依据实际会话、委派回执、子会话工具结果和最终文件检查，分别记录两个文件的写入归属及上游文件评分。

本轮对 DeepSeek Harness 独立执行一次原题。复用上次的题内工具与隔离预检，在 SDK profile 装配上游进程内委派和结果控制工具。模型、工具数据和评分器沿用上次配置。整棵会话树共享 800 万 token 和 64 个主模型步骤，单次模型输出上限为 32,768 token，运行等待上限为 1,200 秒。最多两名子智能体同时运行。若委派能力、轨迹或文件证据缺失，按实际阶段记录。委派写入检查覆盖原题的交付约束，`DA`、`OU` 和 `MSQ` 不在本轮评分范围内。

personalAgent 继续使用关闭 Goal、Goal Verifier、Answer Verifier 的正式 Web 进程。先核对启用委派后的已注册能力是否能接收本题子任务并写入同一工作区。若唯一注册能力只提供外部研究报告，本轮记录为委派能力不可达，同时保留上次文件评分。

首轮 DeepSeek Harness 已取得两份文件的唯一子会话写入证据。父会话和两个子会话分别用掉 21、11、32 个模型步骤，树级 64 步上限在父会话形成最终答复前耗尽。独立接续一次复跑，把树级步骤上限从 64 提到 96，给子级收尾与父级交付留出额度。保留原题、模型、工具、数据、token 和时间上限以及原评分器。首轮结果独立保留。复跑完成后停止新增试次。

| DeepSeek Harness 步骤上限 | 文件写入归属 | 上游文件评分 | 父会话终态 |
| --- | ---: | ---: | --- |
| 64 | 2/2 | 36/37 | `blocked`，达到步骤上限 |
| 96 | 2/2 | 37/37 | `PI_AI_ERROR`，会话树累计 89 步 |

两轮均在查过 5 篇论文的 LaTeX 后指派写入。`excel-writer` 独立写入 `Survey_Data.xlsx`，`pptx-writer` 独立写入 `NLP_Survey.pptx`。父会话和其他子会话未对这两份文件发起写入。原 37/37 的单智能体样本由父会话写入两份文件，写入归属检查拒绝该样本。首轮 Excel 的方法列缺少上游判据要求的 `Self-Consistency` 表述。复跑两份文件通过全部上游检查，两轮父会话均未返回最终答复。

personalAgent 的正式 Web 能力清单确认，启用委派后只注册 `gpt_researcher` A2A 研究报告能力。该次装配没有可写入本题共享工作区的子智能体，记录为委派能力不可达。本次能力预检未发起模型调用。上次 37/37 的文件评分来自无委派运行。

本地归档位于 `.tmp/ms-delegation-20261201/`。`deepseek-01` 和 `deepseek-02` 保存父子会话、工作区与上游评分，`ownership-01-final` 和 `ownership-02` 保存写入归属审计，`personal-01` 保存正式 Web 能力清单。采集和审计各有独立校验清单。
