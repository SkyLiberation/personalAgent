# 测试限制

## 各数据集的预算

表内区分整题、单用户轮和单次模型输出。时间列注明任务停止条件或传输等待。未统一的值以各侧实际配置和运行归档为准。评分额度单独计算。

| 数据集 | 累计 token | 单次输出 token | 模型步骤、工具调用与并发 | 时间与其他限制 |
| --- | --- | --- | --- | --- |
| [CooperBench 原生 Team](CooperBench/README.md) | 每个会话每轮 1,600,000 | 32,768 | 每个会话每轮 64 步，子级并发由 SDK 控制 | 每组提交后 1,200 秒截止，官方逐功能评分执行超时 600 秒 |
| [ClawArena-Team](ClawArena-Team/README.md) | personalAgent 整树 1,600,000；Harness 每个会话每轮 1,600,000 | 32,768 | personalAgent 整树 64 步、4 次委派；Harness 每个会话每轮 64 步，子级并发由 SDK 控制 | 每端每用户轮等待 1,200 秒；评分超时按上游题目声明 |
| [DelegationBench Tool-Loop](DelegationBench/README.md) | 双方每用户轮 500,000 | 32,768 | 每轮最多 16 次主决策，业务工具串行，按首个业务调用计分 | 每轮等待 1,200 秒。首阶段最多 3 轮，固定同意回复后最多 2 轮 |
| [SwarmBench Batch Download · DeepSeek Harness](SwarmBench/README.md) | 沿用固定版本 Harness 的 `sdk` profile | 32,768 | 步数、工具并发由原生 SDK 控制，仅主会话可派工，仅直接子会话可用业务工具 | 提交题面至 `session/wait` 返回或截止，整题上限 1,200 秒 |
| [SwarmBench Omni-MATH](SwarmBench/README.md#omni-math-图论题验证) | 双方每题单轮 500,000 | 32,768 | 每轮 16 个模型步骤，工具并发 1，无题目工具 | 作答上限 1,200 秒，宿主独立评分 |
| [SwarmBench Batch Download · personalAgent](SwarmBench/README.md) | 整树共享 1,600,000 | 32,768 | 整题 64 步，工具并发上限 8，最多 4 次子激活。仅直接子会话可用业务工具 | Web 任务观察上限 1,200 秒 |
| Gaia2 Time 定时任务 | 两方每轮 1,600,000 | 32,768 | 每轮最多 64 次主决策，工具调用总数不限，串行 | 原题提交后各观察 600 秒；两侧同时运行，独立环境与评分。[样本和停止条件](../docs/optimization/to_verify/conversation-schedule.md#首轮公开验证与准入) |
| [τ²-bench Telecom](τ²-bench/README.md) | 双方每用户轮 500,000 | 32,768 | 每轮 16 个模型步骤，工具总次数不限，并发 1 | 双方每轮等待 1,200 秒。整题采用上游 200 步、10 个错误的停止条件，模拟用户独立计量 |
| [BrowseComp-Plus](BrowseComp-Plus/README.md) | 双方每题各 **10,000,000** | 32,768，personalAgent 从模型配置读取 | 默认 40 个模型步骤，可用 `--max-model-steps` 覆盖。工具总次数不限，单题工具并发 1 | 传输等待 1,800 秒，单次 MCP 调用 90 秒。独立评分单次输出最多 4,096 token |
| [LongMemEval-S](LongMemEval-S/README.md) | 双方每题各 500,000 | 32,768，personalAgent 从模型配置读取 | 双方 16 个步骤，工具总次数不限，单题工具并发 1 | 传输等待 1,800 秒，单次 MCP 调用 90 秒。独立评分单次输出最多 256 token |
| [LongDS](longDS/longds_suite.py) | 套件和 Harness 对照每题各 60,000,000。单题采集可显式指定任务额度 | 对照配置 32,768 | 双方每用户轮 40 个主决策。套件中 personalAgent 每轮 256 次工具调用，Harness 由原生工具配置控制 | 每用户轮 3,600 秒。独立评分每题 2,000,000 token，单次输出 32,768，单次请求默认 480 秒。[运行说明](../docs/evals/04-running-and-release.md#公开数据集运行) |
| [Toolathlon](Toolathlon/DEPLOYMENT.md) | 工作区与 PDF 用例读取 `--model-env`，可用 `--model-budget` 覆盖。仓库示例为 2,000,000，缺项使用 Runtime 默认 32,000。独立对照套件的 personalAgent 为 8,000,000 | 按模型配置。DeepSeek 定向配置使用 32,768 | 工作区与 PDF 用例的仓库示例为 32 步、48 次工具调用，缺项为 8 步、12 次。独立对照套件的 personalAgent 为 64 步、128 次工具调用，官方 Agent 按上游配置 | 工作区、PDF 的 HTTP 等待分别为 210、600 秒。独立对照套件用例等待 1,200 秒。批量默认并行 2 个用例。[对话预算](../docs/evals/04-running-and-release.md#对话预算) · [对照配置](Toolathlon/compare/suite.py) |
| [MS-Eval](MS-Eval/README.md) | [MS-16](MS-Eval/README.md#dsh-移除整树预算复测) 起 DSH 不限累计 token。personalAgent 默认每题 8,000,000，选择 `--no-budget` 时不限累计 token | [MS-17](MS-Eval/README.md#dsh-原生单次输出复测) 起 DSH 与无预算插件的 personalAgent 普通决策均不指定上限。Deep Agents 为 32,768 | DSH 不限累计步数。personalAgent 默认每题 160 步。[MS-15](MS-Eval/README.md#默认子会话并发复测) 起 DSH 和 personalAgent 均沿用各自默认的 8 个并发子会话。personalAgent 启用预算插件时默认最多 4 次激活，`--no-budget` 移除整树累计步数和激活次数上限。子激活无独立累计配额。每会话工具并发 1 | [MS-18](MS-Eval/README.md#90-分钟单题复测) 起 DSH 和 personalAgent 每题等待 5,400 秒，Deep Agents 仍为 1,800 秒。MCP 调用 90 秒。personalAgent 最多并行 4 题，DSH 最多并行 3 题 |
| [Agent Durability Lab](Agent-Durability-Lab/agents.py) | 用例未配置双方共用的累计额度。personalAgent 读取模型环境和 Runtime 配置 | 定向对照为 32,768 | 步骤、工具额度沿用各自 Runtime 配置 | 首次与恢复阶段各等待 120 秒 |
| [DynaRev](DynaRev/agents.py) | personalAgent 每题 1,600,000。Harness 适配器未设对应总额 | Harness 32,768，personalAgent 读取模型配置 | personalAgent 100 个模型步骤、100 次工具调用、并发 1。双方浏览步骤按原题上限，邮轮用例为 100 | 两侧等待 600 秒，单次 MCP 调用 150 秒。浏览步骤由独立计数器执行 |
| [Marathon](marathon/README.md) | 双方整题 600,000,000，用户轮之间检查。personalAgent 另有每用户轮 10,000,000 | Harness 32,768，personalAgent 读取模型配置 | 双方每用户轮 100 个模型步骤。personalAgent 每轮另有 100 次工具调用、并发 1 | 每轮 HTTP 或 SDK 请求等待 1,500 秒，personalAgent 的 Bash 轮次授权也使用 1,500 秒 |
| [Skill-Use-Bench](Skill-Use-Bench/run.py) | 复用 Marathon 的单轮入口。personalAgent 每题 10,000,000，适配器未为 Harness 设置相同累计额度 | Harness 32,768，personalAgent 读取模型配置 | 双方每题 100 个模型步骤。personalAgent 另有 100 次工具调用、并发 1 | HTTP 或 SDK 请求等待 1,500 秒 |
| [Open RAGBench](open_ragbench/runner.py) | 纯词法检索，无模型调用 | — | 每题默认返回 10 个候选（`--limit`） | `--num-queries` 控制抽样，省略时使用所选数据范围 |
| [MultiHopRAG](multihoprag/runner.py) | 纯词法检索，无模型调用 | — | 每题默认返回 10 个候选（`--limit`） | `--num-queries` 控制抽样，省略时使用所选数据范围 |
| [Galileo RAGBench](galileo_ragbench/runner.py) | 纯词法检索，无模型调用 | — | 每题默认返回 10 个候选（`--limit`） | 默认从 `covidqa/test` 抽 10 题，可用 `--num-queries` 调整 |

## 先更新文档再扩大预算

[MS-13](MS-Eval/README.md#子会话累计限制复测) 取消单个子激活的累计 token 和步骤限制。保留并发、授权和时间边界。以下为历史预算依据。

MS-10 当时仅移除 `budget`，用来观察共享限额对动态委派的影响。原 160 步、800 万累计 token 和 4 次激活不再生效。仍按每题 1,800 秒观察，单次输出和子任务限额不变。只在独立归档中运行。[复测规格](MS-Eval/README.md#移除预算插件复测)

[MS-12](MS-Eval/README.md#流式等待超时复测)沿用该配置。为避免有进展的模型流在 60 秒被截断，流式请求改为每次等待有效事件最多 300 秒。观察、清理和重试上限不变。

MS-9 当时的 personalAgent 动态角色验证沿用 DSH 的 50 道题。历史 DSH 有 14 题超过 64 步。为覆盖两名本地成员各 64 步并给主会话留出 32 步，将原 personalAgent 的 64 步调整为共享 160 步，等待从 1,200 秒调至 1,800 秒。累计仍为 800 万 token，两个成员各预留 300 万后主会话仍可使用 200 万。评测显式装配预算插件，按用户指定同时运行 4 题。独立记录实际停止原因。

MS-Eval 扩展到 50 道 DSH 原题。前两次定向运行的会话树均耗尽 64 步，最近一次文件评分 37/37 时只用约 104 万 token，仍缺主会话答复。按 2 个子会话各 64 步加主会话 32 步估算，将整树共享额度提高到 160 步，等待提高到 1,800 秒，不给单个角色硬分配。保留 800 万累计 token 停止阈值和 32,768 单次输出限额。当时的运行守卫在新步骤前检查累计用量，已发请求返回后计入实耗，可能超过阈值。三个独立任务并行，结果与历史预算分列。

LongDS 的大原件失败任务重跑单独使用两侧相同的较大执行预算。取值、用例与预算扩大理由由[该批运行说明](../docs/evals/04-running-and-release.md#大原件与失败任务复跑)维护。

扩大套件默认预算前，必须先更新本表。仅扩大单次运行预算时，先更新对应的运行说明。文档须记录旧值、新值、计量范围、调整理由和适用的 Agent。更新文档后，再扩大代码默认值、运行配置或命令行额度。跨 Agent 对照按下节核对双方的实际生效值，并用新运行身份归档。

## 跨 Agent 对照使用一致的预算

不同 Agent 在同一用例上进行对照时，必须使用一致的预算。开跑前按同一单位、计量范围和停止条件核对两边实际生效的限制，包括模型步骤数、单次输出与累计 token、工具调用数和并发额度，以及作为任务停止条件的时间上限。某项采用不限额时，两边都应采用不限额。运行归档保存两边的生效值与执行证据。

某项预算无法对齐时，该运行只能作为单边验证或独立诊断，不能计入配对得分或用于归因 Agent 的表现差异。同一轮比较要调整预算时，双方都用新预算从新会话复跑。此前结果保留原预算和归档身份。
