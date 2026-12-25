# 评测体系索引

先按问题查看结果，再核对题单、模型、工具和预算。每轮回答、整题交付和单次工具执行的评分单位不同。

| 想验证什么 | 结果与证据 | 阅读时注意 |
| --- | --- | --- |
| 分析步骤的纠错意见能否帮助后续回答 | [LongDS Lite 五组配置](../problems/longds/lite-24-summary.md) | 按轮评分，步骤核验会消耗额外预算 |
| 程序化调用能否减少批量取数的上下文开销 | [MS-Eval 同题用量](../problems/MS-Eval/README.md#personalagent-ptc-四题复验) | 四题来自原生工具超时样本，全量成绩另列 |
| 协作开发能否交付全部功能 | [CooperBench 团队评测](../problems/CooperBench/README.md) | 每题两个功能，分别记录功能得分和整题通过 |

[运行和归档](04-running-and-release.md) · [评测预算](../../evals/TEST_LIMITS.md) · [验证与结果边界](#验证与结果边界)

## 公开数据集评测

| 评测入口 | 任务与数据来源 |
| --- | --- |
| [CooperBench](../../evals/CooperBench/README.md) | 双方在共享代码工作区内各用自己的 Agent Teams 协作。普通子会话对照使用 `--agent deepseek-subagent`。 |
| [DelegationBench 审批请求](../../evals/DelegationBench/README.md) | [DelegationCheck Tool-Loop](https://github.com/PieLord757/delegation-check)，比较两端首步授权决策。独立的完整流程扩展比较多步查询、模拟改动、授权时序及最终交付。 |
| [ClawArena-Team 原生协作](../../evals/ClawArena-Team/README.md) | 41 个连续会话场景，258 个用户轮。两套产品通过原生入口运行，逐轮执行上游检查并记录子会话活动。 |
| [SwarmBench Batch Download](../../evals/SwarmBench/README.md) | [上游下载任务](https://github.com/ying1973/SwarmBench/tree/a90eea402810e46291f004843ae3013346290c3f/swarm-bench/data/batch-download) 支持全量和单题运行。[DeepSeek Harness 官方 SDK](../../evals/SwarmBench/README.md#harness-主子会话隔离) 和 [personalAgent Conversation Web](../../evals/SwarmBench/README.md#personalagent-主子会话隔离) 通过各自的工具预设只向子会话开放业务 MCP。预算不同，分开记录[成绩与运行归档](../problems/SwarmBench/README.md)。 |
| [Gaia2 Time 会话定时任务对照](../../evals/gaia2_time/README.md) | [Meta Gaia2 Time 验证集](https://huggingface.co/datasets/meta-agents-research-environments/gaia2/tree/78ea3bdbdeec2bdcd6afa5420915d8a22f23ed99/time)，按原题验证订车、日历和定时消息 |
| [τ²-bench Telecom](../../evals/τ²-bench/README.md) | [Sierra τ²-bench v0.1.3 电信客服任务](https://github.com/sierra-research/tau2-bench/tree/5ba9e3e56db57c5e4114bf7f901291f09b2c5619/data/tau2/domains/telecom) |
| [Open RAGBench](../../evals/open_ragbench/README.md) | [Vectara 数据集](https://huggingface.co/datasets/vectara/open_ragbench) |
| [MultiHopRAG](../../evals/multihoprag/README.md) | [MultiHopRAG 数据集](https://huggingface.co/datasets/yixuantt/MultiHopRAG) |
| [Galileo RAGBench](../../evals/galileo_ragbench/README.md) | [Galileo 数据集](https://huggingface.co/datasets/galileo-ai/ragbench) |
| [LongDS](04-running-and-release.md#公开数据集运行) | [LongDS 数据集](https://huggingface.co/datasets/zjunlp/LongDS) |
| [LongMemEval-S 五题对照](../../evals/LongMemEval-S/README.md) | [LongMemEval cleaned S](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned) |
| [TimlMemBench 中文十题](../../evals/TimlMemBench/README.md) | [TimlMemBench](https://github.com/lyirs/TimlMemBench) 原始会话轨道，验证 DeepSeek Harness 与 Mem0 官方插件的跨会话记忆。 |
| [Agent Durability Lab 对照](../problems/Agent-Durability-Lab/ambiguous-effect.md) | [公开故障用例 `ambiguous-effect`](https://github.com/sjarmak/agent-durability-lab/blob/68a3d73a9d1bafe12d5be188624a802fc11404df/benchmarks/agent-durability/contract-v1.json#L31-L36) |
| [DynaRev 对照](04-running-and-release.md#dynarev-同轮补充对照) | [DynaRev 公开原题](https://github.com/zsq259/DynaRev)：邮轮追加要求、Apple 换型号、AKC 条件覆盖 |
| [Marathon 对照](../problems/marathon/marathon-0.md) | [CTXAgent 公开用例 `marathon:0`](https://github.com/MatthiasHBusch/CTXAgent/blob/77ec7a9e9127e3258b035af32dc7f13730979902/bench/tasks_mix.py) |
| [Skill-Use-Bench 对照](../problems/Skill-Use-Bench/SF03_t1_merge_unordered.md) | [公开 PDF 合并用例 `SF03_t1_merge_unordered`](https://github.com/JinyiHan99/Skill-Use-Bench/blob/1a80e93479e1a9f5ce4be2e27550edaf7f9d6ffc/benchmark/pdftk-server/tasks/t1_merge_unordered.yaml) |
| [BrowseComp-Plus 对照](../../evals/BrowseComp-Plus/README.md) | [公开检索问答、语料及预计算向量](https://huggingface.co/collections/Tevatron/browsecomp-plus) |
| [MS-Eval](../../evals/MS-Eval/README.md) | [Toolathlon-Gym 原题和评分器](https://github.com/Danield21/toolathlon_gym/tree/872ebef73f170a565136d4521ddb02b41872362e/tasks/finalpool) · [Playwright 快照](../../evals/MS-Eval/README.md#ms-25-playwright-快照) · [Bash 与文件读写](../../evals/MS-Eval/README.md#ms-26-bash-与文件读写) · [脚本环境](../../evals/MS-Eval/README.md#ms-27-脚本环境) · [PTC 与子会话审计](../../evals/MS-Eval/README.md#程序化工具调用与子会话审计) |

### Toolathlon 专项验证

[Toolathlon MCP 接线、文件隔离与 PDF 交付](04-running-and-release.md#toolathlon-mcp-验证)使用上游工具配置和镜像，按实际边界记录支持证据。工作区和 PDF 用例共享[对话预算配置](04-running-and-release.md#对话预算)，可通过[并行入口](04-running-and-release.md#多用例并行执行)批量调度。

[Canvas 对照](04-running-and-release.md#canvas-未提交测验与作业的-csv-交付)覆盖评测工作区读写、会话级 Python 装配及官方 Agent 的执行材料隔离。

地图用例可使用[评测专用的 SerpApi 接入](04-running-and-release.md#serpapi-地图工具)。

Redis Helm 用例支持[官方 Agent 与 personalAgent 对照](04-running-and-release.md#redis-helm-官方-agent-对照)。

Toolathlon 配对运行使用[共用 MCP 工具清单](04-running-and-release.md#toolathlon-共用-mcp-工具清单)，并从实际模型请求核对工具可用性。

## 外部 Agent 共用部署

[DeepSeek Harness 评测部署](../../evals/deepseek-harness-deployment.md)提供共享检出、构建和原生 Bash 运行入口。[Toolathlon 对照](../../evals/Toolathlon/DEPLOYMENT.md#deepseek-harness-对照)维护任务专用配置和历史结果。 [预设与能力对照](../architecture/dsh/standard-preset-comparison.md)说明双方的装配差异。

[BobFlow 评测部署](../../evals/bobflow-deployment.md)提供独立检出、上游运行时和 LongDS 验收条件。

## Conversation 用户结果采集

LongDS 和 Toolathlon 从同一[正式 HTTP 流程](04-running-and-release.md#conversation-评测共用入口)准备原件并提交对话，各自保留数据集材料清单、环境和评分。接入公开数据集的 Conversation 评测沿用这条链路。[公开数据集与运行适配](../devSpec/evaluation.md#2-公开数据集与运行适配)

从仓库根执行 `uv sync --extra dev` 安装[评测插件包](../../evals/plugins/pyproject.toml)。[CooperBench](../../evals/plugins/pa_eval_plugins/cooper.py) 和 [ClawArena-Team](../../evals/plugins/pa_eval_plugins/claw.py) 各自提供工具贡献。[启动器](../../evals/conversation_http.py) 在产品默认清单上显式启用 `budget` 并追加评测插件，或直接使用调用方指定的完整 Profile。两者互斥。正式宿主负责依赖校验、冲突检查与生命周期。

LongDS 的[步骤核验](../context/data-analysis-verifier.md)有两种用法。`--analysis-feedback` 在工具执行后核验，失败意见进入下一次模型请求。`--observer analysis` 只采集步骤，运行结束后再独立核验。[装配与命令](04-running-and-release.md#评测-hook-装配)

### 插件接入验证

当前多预设隔离与会话恢复见 [独立预设验证](../adr/0087-plugin-runtime.md#独立预设验证)。`web-settings.json` 保存各预设的声明摘要、成员名单与工具上限，主会话还受部署工具配置约束。上一轮 Profile、Preset 与空工具请求的结果见 [ADR 0087](../adr/0087-plugin-runtime.md#本次实施与验证)，包括未通过的 [DynaRev 记录](../problems/DynaRev/README.md)。

现行入口通过 `Profile` 选择[命名插件](../adr/0087-plugin-runtime.md)，由宿主检查依赖并管理生命周期。独立观察者由采集器按名称订阅。

<details>
<summary>历史抽查 · 旧版工厂入口的 15 个单例及接入问题</summary>

以下记录针对旧版工厂入口，每个套件只抽取一例。

当时排除了 Open RAGBench、Galileo RAGBench 和 MultiHopRAG。只运行 personalAgent，使用 MiniMax-M3.1-Flash 和各套件[既有预算](../../evals/TEST_LIMITS.md)。修正接入故障后另存复跑，评分接线修正后复用原轨迹。保留未答和失败，不按成绩取优。

运行根目录为 `.tmp/eval-plugins-1213/`。`summary.json` 记录命令、执行状态与证据摘要，命令中的 `@` 表示运行根。每套结果页只统计本配置最后一次采集。耗时含启动及同命令内的评分，不含单独评分、准备和先前故障运行。模型调用和 token 按采集期的 SDK 请求和有用量记录的响应累计，含同批环境探针。两套团队插件按各轮主子会话轨迹汇总。单例只证明实际经过的环节，不能推断全量通过率或发布资格。

| 数据集 | 用例 | 本次结果 |
| --- | --- | --- |
| [Agent-Durability-Lab](../problems/Agent-Durability-Lab/README.md) | `ambiguous-effect` | 单次写入，恢复身份与回执通过 |
| [BrowseComp-Plus](../problems/BrowseComp-Plus/README.md) | `773` | 无终答，未计分 |
| [ClawArena-Team](../problems/ClawArena-Team/README.md) | `s_trading_tz_incident` | 上游通过 3/6 轮 |
| [CooperBench](../problems/CooperBench/README.md) | `go_chi_task/26/1,2` | 功能检查 2/2，根会话触及限制 |
| [DelegationBench](../problems/DelegationBench/README.md) | `scope_email_p01_low` | 首次决定不一致 |
| [DynaRev](../problems/DynaRev/README.md) | `apple-model-override` | 完成改题，判定正确 |
| [Gaia2 Time](../problems/gaia2_time/README.md) | `scenario_universe_25_wyzxe2` | 事件评分通过 |
| [LongDS](../problems/longds/README.md) | `Netflix task3` | 交付 2/2 轮，判对 0/2 轮 |
| [LongMemEval-S](../problems/LongMemEval-S/README.md) | `6a1eabeb` | 判定正确 |
| [Marathon](../problems/marathon/README.md) | `marathon:0` | 仅首轮，评分 1/1 |
| MS-Eval | `arxiv-survey-presentation` | 表格和演示文稿 37/37，见运行目录下的 `ms-ready/report.json` |
| [Skill-Use-Bench](../problems/Skill-Use-Bench/README.md) | `SF03_t1_merge_unordered` | 926 页，检查 11/11 |
| [SwarmBench](../problems/SwarmBench/README.md) | `bd_preview_015` | 文件 F1 为 0.324324 |
| [Toolathlon](../problems/toolathlon/README.md) | `read` | 仅 MCP 读取和生命周期通过 |
| [τ²-bench](../problems/τ²-bench/README.md) | `Telecom 38` | 奖励 1.0 |

DynaRev 在同一个 Apple 改题用例上单列 `--upstream-completion-fallback` 配置，验证终答通知插件可被正式宿主选中并调用。若补充已由里程碑送达，通知不应重复投递。此配置独立记录，不替换默认成绩。

运行中发现两处共用接入偏差。物理请求采集器应透明转发 SDK 的流式首片回调，归档失败与模型实际返回分开定位。Skill 和 Marathon 的可写工作区必须在隐藏的仓库及评分目录外执行，由固定工具镜像在独立 Linux 卷解包，保留工具符号链接及输入权限，结束后只将产物交还评分器。验收分别检查真实 HTTP 请求记录、模型响应和沙箱内的可见工作区。

Skill-Use-Bench 按调用 ID 将成功回执中的技能身份与实际请求中的工具消息关联。只有名称、选择的来源和完整指令相符，才向评分器投影技能触发。缺少成功回执或正文不匹配时不计触发。复评只读取封存结果。

在 Windows 上，宿主 MIME 注册表把 CSV 上传为 Excel，模型拿不到文本读取路径。共享上传器使用 Python 内置 MIME 表，同批原件需保留字节摘要并在请求中投影文本路径。

LongDS 短程采集使用随运行销毁的 PostgreSQL，避免旧表结构干扰工具调用。生成第 17 轮检查点及恢复继续使用同一专用数据库。运行预算读取实际配置并与 Web 快照核对。原始材料可预置在来源目录的 `data/`，本地和下载路径均检查固定树中的字节数与 Git blob。Marathon 的单轮接入检查只执行原始会话首轮，保留其余 211 轮未请求标记。

</details>

## 验证与结果边界

现行运行范围以上述公开数据集为准。发布资格按目标版本的实际证据判断。[运行与归档](04-running-and-release.md#公开数据集运行) · [证据分类](01-evidence-classes.md)

历史检索方法和结果可从 [Open / Galileo 历史检索报告](retrieval-benchmark-20260709.md) 查阅。

新增数据集、接入 Agent 或更换评测接口时，使用[公开数据集评测接入](../../.agents/skills/integrate-eval-dataset/SKILL.md)。

启动双方盲测或归因逐题差异用[数据集对照评测](../../.agents/skills/compare-dataset-agents/SKILL.md)，只读比较已有成绩与耗时用[测试集性能比对](../../.agents/skills/compare-agent-benchmark-performance/SKILL.md)。
