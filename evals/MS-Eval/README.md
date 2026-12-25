# MS-Eval 动态角色与专家预设评测

`arxiv-survey-presentation` 要求从模拟 arXiv 数据和研究方法指南整理文献，交付 `Survey_Data.xlsx` 和 `NLP_Survey.pptx`。本入口固定 [MS-Eval `4c1bbd3`](https://github.com/LINs-lab/MS-Eval/tree/4c1bbd3dc0d736623bba563e56cfd8666f85daac) 及其 [Toolathlon-Gym `872ebef` 原题、原件和评分器](https://github.com/Danield21/toolathlon_gym/tree/872ebef73f170a565136d4521ddb02b41872362e/tasks/finalpool/arxiv-survey-presentation)。

## 50 题范围与验收

原接入只支持一题的 21 个工具。批量入口按题目环境声明装配模拟服务，两端复用同一选题、环境与评分流程。公开题面来自 `tasks/finalpool/<id>/docs/task.md`，选择范围来自 `data/oracle166` 的文件名。委派参考和评分逻辑对模型不可见。

| 编号 | 规格 | 验收 |
| --- | --- | --- |
| MS-5 | 保留原论文题。其余从服务仅含文件系统、Excel、邮件、日历、Snowflake、Word、Notion、Canvas、PDF、表格、PPT 和表单的 53 题中，按题号的 UTF-8 SHA-256 升序取 49 题。 | 50 个不同 ID，预先固定题面和评分器摘要，按上游类别统计 20 道需要委派、30 道无需委派。只在评分阶段消费类别。 |
| MS-6 | personalAgent 最多并行 4 题，DSH 最多并行 3 题。每题独占离线数据库、工具容器、会话树和工作区，执行上游预处理和确定性评分。 | 记录每题起止、工具权限、模型调用、终态、原始评分和校验和。单题与批量复用同一适配。技术错误单列，禁止用其他题替换。 |
| MS-7 | 沿用 7 种角色。主模型决定是否委派。工具按上游服务和操作名对齐。 | 单列角色核查、文件或业务状态评分和完整交付。未委派不计为选角通过。按各题原评分器判断结果，另核查论文题的两份交付物归属。 |

[额度依据](../TEST_LIMITS.md#先更新文档再扩大预算)来自两次 64 步耗尽的实跑。历史扩展组每题整树共享 160 步和 800 万 token，等待 1,800 秒。personalAgent 的会话日志改为 JSONL 后，显式启用的预算插件对各运行分别计量。传入 `--no-budget` 关闭累计限制，保留截止时间与并发名额。详见[子会话计量](../../docs/adr/0100-child-activation.md)。DSH 当前限额见[移除整树预算复测](#dsh-移除整树预算复测)。以历史单题约 201 秒估算，三路采集约 57 分钟，另计启动和预处理。先预检、再以首批实跑核对接入，遇到公共环境错误暂停派发。失败复跑独立归档，不因得分低而换题。

## 专家预设与运行环境

| 编号 | 规格 | 验收 |
| --- | --- | --- |
| MS-1 | 根模型自行决定是否派工、创建几个子会话和选择什么角色。 | 归档题面、模型、预算、终态。禁止按题号或参考分工配置角色。 |
| MS-2 | [环境适配](gym.py) 只启动题目需要的模拟服务。 | 每题从固定数据库转储开始，在无外网的 Docker 网络中预处理，模型工具容器不挂载评分器和参考答案。 |
| MS-3 | 同一数据库和工作区在模型结束后交给上游评分器。按 Python 模块启动 `evaluation.main`，让相对导入能找到同包的检查器，保留评分脚本目录的导入路径。 | 保存退出状态和评分日志。`canvas-pdf-grade-gsheet` 必须执行 Excel、在线表格和邮件三项检查。模型提交、技术故障、未完成和得分分列。 |
| MS-4 | [预设装配](presets.py) 读取[官方专家配置](https://github.com/Danield21/toolathlon_gym/tree/872ebef73f170a565136d4521ddb02b41872362e/kimi_harness/assets/subagents_spec)。 | 预检 7 个注册项。核对根会话 `agent_preset` 枚举、模型选择、子会话绑定、系统提示和请求工具清单。 |

`plan` 使用上游的只读匹配规则。`academic-literature-researcher`、`web-domain-researcher`、`enterprise-data-analyst`、`financial-market-analyst`、`office-report-builder`、`external-workflow-operator` 分别取上游工具白名单和本题实际工具的交集。角色缺少对应服务时不补充其他权限。通过 DSH 的 `persona` 插件挂载角色正文，[运行守卫](roles.mjs) 要求根会话显式选择预设，子会话不能继续派工。主模型可以多次选择同一角色。

接入沿用 DSH 的 SDK 委派和完成协议。DSH 的 MCP 工具使用 `mcp__mseval__服务名__操作名`。本地脚本与文件能力见 [MS-26](#ms-26-bash-与文件读写)。论文题的网页工具限本地指南。未接入 Kimi 的 `python_execute` 和 `claim_done`。任务后台均为隔离的模拟服务。未实现官方 Kimi 全套生命周期，原评分脚本通过和正常提交同时成立也只作为本适配的结果，不计算官方 DA、OU 或 MSQ。

## personalAgent 动态角色验证

MS-8。原 personalAgent 入口只允许论文题，工具组也未启用委派。单题、批量和续跑改用与 MS-5、MS-6 相同的任务清单和评分器，移除独立论文题宿主。使用正式 Web 入口、英文原题与英文指令。评测 Profile 在现有评测插件上增加 `dynamic-role`，启用 `delegation`、`extensions` 和 `conversation_control`，工作区能力见 [MS-26](#ms-26-bash-与文件读写)。按 [ADR 0089](../../docs/adr/0089-dynamic-role.md) 由模型选择独自处理或指定角色与工具。预检和实发请求均要求动态启动可用、普通启动不可见。历史双入口运行保留原身份。禁止注入委派标签、角色建议和答案。

MS-9。按[额度依据](../TEST_LIMITS.md#先更新文档再扩大预算)运行一次固定 50 题，最多同时 4 题。预检检查独立环境、正式装配和能力清单，不提交题面。正式运行核对主模型实发工具、派工回执、子请求角色与工具范围、主会话最终答复及上游成绩。技术中断单列，仅补跑缺分或无效题，正常耗尽保留成绩。首批两题出现观察或关闭中断，Web 宿主的 15 秒清理期内仍有模型请求在结束。补跑将本机状态查询的单次 30 秒上限改为剩余观察时间，独立的进程清理上限改为 150 秒，允许在途请求结束。模型请求仍限 60 秒，题目采集仍限 1,800 秒。按上游委派标签分组统计。两端子任务预算和权限不同，各自报告，不能据此推断动态角色的独立收益。[关键结果](../../docs/problems/MS-Eval/README.md)

### 移除预算插件复测

MS-10。上次 8 道有效动态派工题有 6 道耗尽共享额度。用 `--agent personal --no-budget` 从同一评测 Profile 去掉 `budget`，保留 `dynamic-role` 和普通委派。固定 MS-5 的全部 50 题，按 MS-6 四路并行。每题新建 Web 会话，检查实发工具、角色范围和上游评分，另统计激活次数、拒绝、停止原因、用量、耗时和主会话终答。按同题有效交集比较两次历史运行，未控随机性、服务负载与采集清理差异单列。技术中断只补跑一次，任何有效零分均保留。四路共同故障暂停派发，先核对环境。

`plan.json` 的 `budget` 和 `max_agent_calls` 为空表示没有累计上限。启用 Bash 时也遵循这一规则。[ADR 0088](../../docs/adr/0088-budget-plugin.md) 记录了旧版沙箱额外限制累计 token 的原因。Web 设置快照中的部署参数仅在选择对应预算插件时限制累计用量。MS-10 当时的子激活、模型单次输出、并发、授权、后台截止和观察时间仍有边界，见[评测限额](../TEST_LIMITS.md#先更新文档再扩大预算)。预检与续跑沿用同一参数，汇总命令只传入相同配置的归档。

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
docker build -t personal-agent-conversation-linux:local -f evals/linux-product.Dockerfile .
$locks = (Resolve-Path .tmp/ms-eval/upstream/docker/locks).Path
docker build --build-context "locks=$locks" -t personal-agent-ms-native:0.2.3-alpha.4-ms4c1bbd3-rg16 -f evals/MS-Eval/Native.Dockerfile evals/MS-Eval
```

## personalAgent 30 分钟全量复测

MS-20。对 [ADR 0120](../../docs/adr/0120-tool-declarations.md) 后的 personalAgent 重新运行固定 50 道原题，包括已做单题诊断的薪资表。每题独立运行一次。模型为 MiniMax-M3.1-Flash，沿用英文、动态角色、原生输出上限、默认子会话并发、无预算插件和四路隔离环境。personalAgent 的 Web 观察与后台任务截止均为 1,800 秒，DSH 保留 MS-18 的 5,400 秒。工具和单次模型超时不变。

先收集题单，核对原题、评分器、配置及论文题预检。按 MS-12 的有效采集时间和 7 次超时估算，四路并行仅采集约需 2.1 小时，另计环境准备、排队和评分。上游有效 0 分和用户指定的 30 分钟超时均保留。只在环境故障排除后补跑受影响题一次，未启动题接续原清单。历史结果不填补本轮缺分。汇总报告有效评分和全题通过数、交付、模型用量、时长及失败原因。

## MS-21 未验证的 50 题

截至选样时，409 份本地运行计划中有 42 份 MS-Eval 计划未明确标为预检，含旧格式的单题预检。核对批量和单题字段后，题号并集与原清单完全相同。新组 `fresh` 使用固定 oracle166，排除原 50 题（包括中断、零分和只运行过一次的题目），再排除 64 道需要终端的题目。与原组相同，按题号 UTF-8 字节的 SHA-256 升序取前 50 题，另外两题不补位。[选样依据](../../.tmp/ms-fresh-50/selection.json)记录历史清单和摘要。样本一经确定不因模型结果、难度或环境故障重抽。默认组 `original` 保留原清单，汇总按计划区分组别。

复用 MS-20 的 personalAgent 代码快照、正式 Web 入口、英文、无预算插件、默认子会话并发 8、四路独立环境、MiniMax-M3.1-Flash 和 1,800 秒观察窗。预计采集和评分约需 2 至 4 小时，上轮已知用量约 3.66 亿 Token。按原上游预处理、题面和独立评分器验收，保留缺分。直接用首题验证模型可用性，成功后只执行其余题。遇到服务商明确报告额度耗尽则暂停派发，核实恢复后再续跑。技术性环境故障修复后只补受影响题一次，不补有效零分或观察超时。

[扩展镜像](Fresh.Dockerfile)基于原镜像安装同一版本 Gym 的本地服务。依照 YAML 解析别名、路径和入口。WooCommerce 还需按 Gym 的 `run_sh_eval/gpt-5.6-sol/spec/runner.sh` 启动 `pg-rest-server.js`。接入模型前只读探测本题的商品接口，响应体不进入模型。工具容器与本题数据库共享无外网的命名空间，网页仅通过预处理解出的模拟页面和题面声明的 localhost 端口提供。仅工具工作区、必要的模拟资料和配置挂载给工具容器，评分资料独立。先收集和预检，核对 50 个唯一新题号、服务清单、模型与时限。新组使用下面的命令，汇总从计划读取组别。原组命令保持不变。

```powershell
$py = ".\.venv\Scripts\python.exe"
$src = ".tmp/ms-eval/upstream"
$gym = (Resolve-Path "$src/toolathlon_gym").Path
docker build --build-context "gym=$gym" -t personal-agent-ms-fresh:872ebef -f evals/MS-Eval/Fresh.Dockerfile evals/MS-Eval
$common = @("--agent", "personal", "--no-budget", "--cohort", "fresh", "--jobs", "4", "--upstream", $src)
& $py -B -X utf8 -m evals.MS-Eval.run @common --collect
& $py -B -X utf8 -m evals.MS-Eval.run @common --preflight-only --case gsheet-woocommerce-inventory --output .tmp/ms-eval/fresh-check
& $py -B -X utf8 -m evals.MS-Eval.run @common --output .tmp/ms-eval/fresh-01
& $py -B -X utf8 -m evals.MS-Eval.summary --upstream $src --output .tmp/ms-eval/fresh-summary.json .tmp/ms-eval/fresh-01
```

## MS-22 剩余 66 题

固定 [剩余清单](../../.tmp/ms-remaining-66/selection.json)，排除前两组的 100 个不同题号。先运行未入选的 2 题，再运行其余 64 道含终端的题。各部分按题号 UTF-8 字节的 SHA-256 升序排列。使用 `--cohort remaining`，单题与批量共用正式 Web 入口和原评分器。沿用移除翻译限制后的 personalAgent 快照、英文、MiniMax-M3.1-Flash、无预算插件、默认子会话上限 8、工具并发 1、最多 4 题并发和单题 1,800 秒观察窗。依据 MS-21 和定向复测，预计约 3 至 6 小时、约 2 亿 Token。先收集和预检，核实声明的服务和工作区，再按清单各执行一次。服务商额度耗尽时暂停。环境故障修正后只补受影响的无效尝试，保留有效零分、超时和原始记录。

沿用 Gym 的终端命令白名单、路径和超时。仅为声明终端的题提供独立无网容器，挂载本题工作区，不提供数据库连接、模型凭据或评分材料。Fetch 与浏览器限于题面给出的本地站点，静态服务只发布本题模拟页面。第 18 题在绑定目录创建 Linux 符号链接，Windows 封存时无法读取。自第 26 题起，含终端任务在预处理后将输入复制到独立 Docker 卷。工具与评分器共享这个卷，评分时只读。归档中 `workspace/` 保留预处理输入，`workspace.tar` 保存最终文件和链接，宿主机不展开链接。预检与正式运行分别封存。按每题最后一次实际记录核对提交、评分、耗时和已知用量。

先构建 MS-21 的基础镜像，再沿用上节的 `$py`、`$src` 和 `$gym`。工作区归档保留 Linux 权限，终端生成的私有文件可能无法由其他工具读取。

```powershell
docker build --build-context "gym=$gym" -t personal-agent-ms-remaining:872ebef -f evals/MS-Eval/Remaining.Dockerfile evals/MS-Eval
$common = @("--agent", "personal", "--no-budget", "--cohort", "remaining", "--jobs", "4", "--upstream", $src)
& $py -B -X utf8 -m evals.MS-Eval.run @common --collect
& $py -B -X utf8 -m evals.MS-Eval.run @common --preflight-only --case canvas-quiz-item-analysis-word-gcal-email --output .tmp/ms-eval/remaining-check
& $py -B -X utf8 -m evals.MS-Eval.run @common --output .tmp/ms-eval/remaining-01
& $py -B -X utf8 -m evals.MS-Eval.summary --upstream $src --output .tmp/ms-eval/remaining-summary.json .tmp/ms-eval/remaining-01
```

## MS-24 会话事件等待

MS-20 至 MS-22 中，14 道 DSH 有评分、personalAgent 报 `ReadTimeout` 的题都耗尽了 1,800 秒。原采集器每两秒读一次全部轮次，最后一次状态读取与任务截止竞争。验收目标是消除重复查询并准确区分观察截止和传输异常。任务本身仍可能超时。

参考 DeepSeek Harness `9e7a0955` 的 [SDK 通知与 session/wait](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/sdk/server/src/server.ts#L477-L493)。[主循环](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L256-L261)等待当前活动结束，[子任务管理器](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/subagent/subagent/src/manager.ts#L272-L304)等待成员及激活，SDK 再核对根状态和序号。单次 `agent/status` 或 `subagent.finished` 不能证明整树空闲。

personalAgent 复用[正式会话等待](../../docs/adr/0068-web-session-observation.md#会话空闲等待)。[公共 HTTP 入口](../conversation_http.py)校验输入回执，向同一根会话发一次 `POST /wait`。服务端先订阅提交事件再读状态，复核成员结果送达和后续轮次。客户端无需额外订阅 SSE。单题、批量和续跑均由 [personal](agents.py) 保存 `input-receipt.json` 和 `session-wait.json`，按空闲回执的轮次读取一次轨迹，核对会话和轮次后才进入原评分流程。

从提交前开始计时，服务端等待只使用 1,800 秒内的剩余时间。HTTP 读取额外预留 15 秒传递响应，不延长任务执行。观察截止或等待接口返回 408 时记录超时，不送评。连接故障、其他 HTTP 错误和身份错误保留实际异常。以 `arxiv-conference-prep` 验证提交、空闲回执、轨迹和上游评分，检查访问日志中无轮次列表轮询。独立验证短等待截止后会话仍可正常交付。

[采集验证](../../.tmp/ms-wait-1221/verification.json)中，同题原记录有 51 次轮次列表读取。新记录仅提交一次、等待一次、按轮次读取一次轨迹，题目通过上游评分。本次题目没有委派。[独立 Web 验证](../../.tmp/ms-wait-1221/web-probe2/audit.json)实际派发 1 次子任务，短等待返回 408 后，再次等待取得正确结果，重复读取一致，未知会话返回 404。该验证只核对等待协议，不改写 166 题历史成绩。

## MS-25 Playwright 快照

在 `pw-wc-review-analysis-excel-notion` 的复跑中，导航回执只显示了 8 件商品中的 6 件。旧网关手写启动参数，沿用每段 2,000 字符的默认值，仅暴露 `browser_navigate`，模型无法按回执提示读取下一段。

各评测端共用 [Gym 固定版本的 Playwright 配置](https://github.com/Danield21/toolathlon_gym/blob/872ebef73f170a565136d4521ddb02b41872362e/configs/mcp_servers/playwright_with_chunk.yaml)。[服务装配](gym.py)读取 Chromium 启动参数、用户代理、工作与输出目录、每段 5,000 字符和 120 秒会话超时。容器保留镜像内的 Chromium 路径、无沙箱启动参数和本题来源限制。[网关](gateway.py)按题缓存工具清单，只开放本地导航、当前页快照、搜索、按行或分段定位、首段、末段、上一段和下一段。快照工具沿用当前页面，无需提供 URL。其他工具的调用时限和单题观察窗保持原值。

[商品评论题复测](../../docs/problems/MS-Eval/README.md#personalagent-两道超时题复测)中，personalAgent 首次导航已读到全部 8 件商品。该题未触发跨段搜索、翻页和站外导航拒绝，相关行为仍待单独验证。

## MS-26 Bash 与文件读写

`canvas-quiz-performance-gcal-gform` 的两端历史请求均缺少脚本执行和工作区写入。沿用 [LongDS 的实跑依据](../../docs/problems/longds/lite-24-summary.md)和现有插件，在单题、批量、复跑共用的入口开放 Bash 与脚本编写，不修改两个 Agent 的内核。历史成绩沿用原工具环境。

- [工作区装配](gym.py)为每题建立独立 Linux 卷。预处理后将输入复制到卷内，两端各自在自己的运行中使用 `/workspace/shared`。本题 MCP、原生工具和只读评分器共享该目录。保留题目声明的 MCP 终端和文件服务。无文件服务的题给两端补齐目录、读取、写入和编辑。卷结束时封存 `workspace.tar`，宿主目录 `workspace/` 仅保存预处理输入。
- [personalAgent](agents.py) 使用[通用 Linux Web 宿主](../linux_product.py)，为根会话绑定可写目录，启用 Bash 和文件工具组。MCP 也能写入，故不声明单写者。用文件服务或 Bash 创建和修改脚本，沿用动态角色的授权检查。
- [DSH](presets.py) 以 [sdk-minimal](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/sdk-minimal/cordis.patch.yml) 为基础，采用 [LongDS 的逐命令 Bash 配置](../deepseek_runtime.py)，启用受沙箱约束的 `read`、`write` 和 `edit`。专家只按上游白名单映射本地能力。两端命令均禁网，单次默认 60 秒。模型与 MCP 由宿主连接，不向命令传入模型凭据。

验收使用上述 Canvas 题。先核对两端能启动、工作区挂载与工具清单，再检查脚本写入、执行、MCP 读取与归档的一致性。单题观察窗和上游评分契约不变。环境预检不计入成绩。

[首次预检](../../.tmp/ms-shell-config/pa1/canvas-quiz-performance-gcal-gform/web.log)中，Web 清单已包含 Bash，执行器却无法启动。该题的 MCP 环境变量在序列化所有默认值时约 143 KB，超过当前 Linux 单个参数的 128 KiB 上限。省略默认值和多余空白后约 69 KB。[按历史工具清单复算](../../.tmp/ms-shell-config/mcp-sizes.json)的 166 题均能还原相同配置。当前预检同时检查启动警告和工具注册。

[personalAgent 预检](../../.tmp/ms-shell-config/pa2/report.json)与 [DSH 预检](../../.tmp/ms-shell-config/ds1/report.json)通过。另以本地固定响应驱动两端真实工具，分别通过 [MCP 写入和原生 Bash](../../.tmp/ms-shell-config/pa-diag.log)、[原生写入、编辑和 Bash](../../.tmp/ms-shell-config/ds-diag.log)运行 Python 脚本。MCP 回读和最终归档均得到相同内容。后续 [personalAgent 两题实跑](../../docs/problems/MS-Eval/README.md#personalagent-两道超时题复测)已覆盖主会话调用 Bash 和真实评分。商品评论题的子会话只查询店铺数据，未验证子会话执行脚本。

## MS-27 脚本环境

使用 `-rg16` 镜像前，按上面的顺序先重建 Linux 产品宿主，再构建共用镜像。personalAgent 的[文件搜索插件](../../docs/adr/0024-plain-source-tools-and-inline-citations.md#文件搜索插件与引擎交付)从宿主的锁定依赖加载 `rg`，无需修改官方 Harness 的 Python 依赖或 Bash 的 PATH。旧镜像的历史成绩保持原运行身份。

[两题复测](../../docs/problems/MS-Eval/README.md#personalagent-两道超时题复测)中，原生 Bash 找不到 `openpyxl` 和 `unzip`。Canvas 题还出现了 Bash 无权覆盖 Excel MCP 新建文件的情况。两题虽已通过，模型仍需额外处理工作簿格式与文件权限。

- [共用镜像](Native.Dockerfile)参照 MS-Eval `4c1bbd3` 的[环境安装](https://github.com/LINs-lab/MS-Eval/blob/4c1bbd3dc0d736623bba563e56cfd8666f85daac/docker/install-runtime.py#L39-L55)和[镜像检查](https://github.com/LINs-lab/MS-Eval/blob/4c1bbd3dc0d736623bba563e56cfd8666f85daac/docker/verify-image.py#L39-L50)。从固定版本的 `docker/locks` 读取 Python 版本和 Harness 依赖，按清单摘要及实际安装版本核验。Bash 优先使用 `/opt/venv/bin`，Web 宿主继续使用 `/opt/runtime/.venv`。MCP 服务、浏览器和评分器保持各自的运行环境。
- [工作区](gym.py)仅在本题卷内给原生工具与 MCP 服务配置共享读写权限，保留命令禁网和评分阶段只读挂载。评测端不额外注册 `python_execute`。

镜像 `c3aeb939a9da` 已核验 Python 3.13.13 和 81 个锁定依赖。[两端离线诊断](../../.tmp/ms-basic-env/verification.json)使用本地固定响应驱动 Canvas 题的真实工具。personalAgent 和 DSH 均能导入办公与 PDF 库、读写压缩包，并用 `openpyxl 3.1.5` 原地更新 Excel MCP 创建的工作簿。MCP 回读与最终归档均包含写入的标记和 3,920 条 CSV 记录的行数。反向写入、脚本网络接口和指定凭据隔离检查也通过。此次未调用真实模型或评分器，不计入题目成绩。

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

## 程序化工具调用与子会话审计

[ADR 0125](../../docs/adr/0125-ptc.md) 覆盖 personalAgent 入口。所有组别、单题和重跑统一使用 `tool-registry-ptc`、`ptc-runtime-node` 和 `tool-result-spill`。原始 MCP 盘点保持完整，从实发系统消息的 TypeScript SDK 核对授权工具和唯一的 `run_code` 入口。其余模型、权限、观察时限和上游评分不变。

DSH 在同一正式入口加载 Node PTC、MCP、本地 Spill（12,500 Token），关闭 Node API，程序内部串行调用，保留角色守卫和沙箱。单题、批量、重跑都使用相同装配。评测从父程序、派发开始和结束事件还原内部调用，核对 SDK 目录、预设绑定和完成通知。personalAgent 以程序内受理回执关联动态角色和激活，逐次核对实发请求的 SDK 工具与角色指令。没有委派时不记作委派通过。文件作者取内部调用，不解析程序文本。

2026-12-25 定向重验。两端分别运行原组成绩汇总、迟交名单和剩余组成绩公平性、风险干预，每题一次，先收集和预检。沿用 MiniMax-M3.1-Flash、上游评分器、两题并发、无累计预算，DSH 观察 5,400 秒，personalAgent 观察 1,800 秒。历史同组约 427 万与 583 万 Token，耗时合计约 567 与 1,517 秒。分组检查认证、权限、耗时与审计完整性，异常暂停新增派发。按各自配置更新[结果总表](../../docs/problems/MS-Eval/README.md#整体表现)，不比较不同时限下的性能。原始评分、无效运行、未观察到委派分别记录。用真实阶段副本核对缺少结束事件、目录越权和归属错误。

工作区实测中，模型首次提议顶层 `todo_write`，运行时按 `provider_action_unknown` 拒绝，后续按 SDK 正常委派。审计只在同轮同 ID 和名称匹配明确的拒绝反馈时排除未执行提议，保留反馈原件。仍要求实发目录只有 `run_code`，未知父程序和无拒绝依据的其他调用不得通过。
