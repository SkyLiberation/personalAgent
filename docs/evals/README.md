# 评测体系索引

工程用 `evals/` 的公开任务验证 Runtime 的核心能力。数据集提供题面、材料与评分参考，各套件负责运行适配、环境隔离与结果归档。主要对照 Agent 是 `evals/agents/deepseek-harness` 的独立检出。对照时记录双方实际使用的模型、工具、预算与评分条件，按题目核对用户交付。[DeepSeek Harness 部署](../../evals/deepseek-harness-deployment.md) · [能力源码对照](../vsDSH/README.md)

新增数据集、接入 Agent 或更换评测接口时，使用[公开数据集评测接入](../../.agents/skills/integrate-eval-dataset/SKILL.md)。

各套件的运行额度和扩大预算的更新顺序见[测试限制](../../evals/TEST_LIMITS.md)。启动双方盲测或归因逐题差异用[数据集对照评测](../../.agents/skills/compare-dataset-agents/SKILL.md)，只读比较已有成绩与耗时用[测试集性能比对](../../.agents/skills/compare-agent-benchmark-performance/SKILL.md)。

[Feature flag 实验组](feature-flag-experiments.md)登记开关语义、比较条件和执行证据。

## 公开数据集评测

| 评测入口 | 数据来源 |
| --- | --- |
| [CooperBench 原生 Agent Teams](../../evals/CooperBench/README.md) | personalAgent 和 DeepSeek Harness 各自在团队共享的代码工作区完成公开功能组，通过各自的会话等待接口确认收工，并归档协作轨迹和逐功能官方评分。 |
| [DelegationBench 审批请求](../../evals/DelegationBench/README.md) | [DelegationCheck Tool-Loop](https://github.com/PieLord757/delegation-check)，比较两端首步授权决策。独立的完整流程扩展比较多步查询、模拟改动、授权时序及最终交付。 |
| [ClawArena-Team 原生协作](../../evals/ClawArena-Team/README.md) | 41 个连续会话场景，258 个用户轮。两套产品通过原生入口运行，逐轮执行上游检查并记录子会话活动。 |
| [SwarmBench Batch Download](../../evals/SwarmBench/README.md) | [上游下载任务](https://github.com/ying1973/SwarmBench/tree/a90eea402810e46291f004843ae3013346290c3f/swarm-bench/data/batch-download) 支持全量和单题运行。DeepSeek Harness 通过官方 SDK 仅向子会话开放业务 MCP。personalAgent 沿用产品工具权限和独立 Linux 容器。两侧权限与预算不同，分开记录[成绩与运行归档](../problems/SwarmBench/README.md)。 |
| [Gaia2 Time 会话定时任务对照](../../evals/gaia2_time/README.md) | [Meta Gaia2 Time 验证集](https://huggingface.co/datasets/meta-agents-research-environments/gaia2/tree/78ea3bdbdeec2bdcd6afa5420915d8a22f23ed99/time)，按原题验证订车、日历和定时消息 |
| [τ²-bench Telecom](../../evals/τ²-bench/README.md) | [Sierra τ²-bench v0.1.3 电信客服任务](https://github.com/sierra-research/tau2-bench/tree/5ba9e3e56db57c5e4114bf7f901291f09b2c5619/data/tau2/domains/telecom) |
| [Open RAGBench](../../evals/open_ragbench/README.md) | [Vectara 数据集](https://huggingface.co/datasets/vectara/open_ragbench) |
| [MultiHopRAG](../../evals/multihoprag/README.md) | [MultiHopRAG 数据集](https://huggingface.co/datasets/yixuantt/MultiHopRAG) |
| [Galileo RAGBench](../../evals/galileo_ragbench/README.md) | [Galileo 数据集](https://huggingface.co/datasets/galileo-ai/ragbench) |
| [LongDS](04-running-and-release.md#公开数据集运行) | [LongDS 数据集](https://huggingface.co/datasets/zjunlp/LongDS) |
| [LongMemEval-S 五题对照](../../evals/LongMemEval-S/README.md) | [LongMemEval cleaned S](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned) |
| [Agent Durability Lab 对照](../problems/Agent-Durability-Lab/ambiguous-effect.md) | [公开故障用例 `ambiguous-effect`](https://github.com/sjarmak/agent-durability-lab/blob/68a3d73a9d1bafe12d5be188624a802fc11404df/benchmarks/agent-durability/contract-v1.json#L31-L36) |
| [DynaRev 对照](04-running-and-release.md#dynarev-同轮补充对照) | [DynaRev 公开原题](https://github.com/zsq259/DynaRev)：邮轮追加要求、Apple 换型号、AKC 条件覆盖 |
| [Marathon 对照](../problems/marathon/marathon-0.md) | [CTXAgent 公开用例 `marathon:0`](https://github.com/MatthiasHBusch/CTXAgent/blob/77ec7a9e9127e3258b035af32dc7f13730979902/bench/tasks_mix.py) |
| [Skill-Use-Bench 对照](../problems/Skill-Use-Bench/SF03_t1_merge_unordered.md) | [公开 PDF 合并用例 `SF03_t1_merge_unordered`](https://github.com/JinyiHan99/Skill-Use-Bench/blob/1a80e93479e1a9f5ce4be2e27550edaf7f9d6ffc/benchmark/pdftk-server/tasks/t1_merge_unordered.yaml) |
| [BrowseComp-Plus 对照](../../evals/BrowseComp-Plus/README.md) | [公开检索问答、语料及预计算向量](https://huggingface.co/collections/Tevatron/browsecomp-plus) |
| [MS-Eval 单题验证](../../evals/MS-Eval/README.md) | [Toolathlon-Gym `arxiv-survey-presentation` 原题和评分器](https://github.com/Danield21/toolathlon_gym/tree/872ebef73f170a565136d4521ddb02b41872362e/tasks/finalpool/arxiv-survey-presentation) |

[Toolathlon MCP 接线、文件隔离与 PDF 交付](04-running-and-release.md#toolathlon-mcp-验证)使用上游工具配置和镜像，按实际边界记录支持证据。工作区和 PDF 用例共享[对话预算配置](04-running-and-release.md#对话预算)，可通过[并行入口](04-running-and-release.md#多用例并行执行)批量调度。

[Canvas 对照](04-running-and-release.md#canvas-未提交测验与作业的-csv-交付)覆盖评测工作区读写、会话级 Python 装配及官方 Agent 的执行材料隔离。

地图用例可使用[评测专用的 SerpApi 接入](04-running-and-release.md#serpapi-地图工具)。

Redis Helm 用例支持[官方 Agent 与 personalAgent 对照](04-running-and-release.md#redis-helm-官方-agent-对照)。

Toolathlon 配对运行使用[共用 MCP 工具清单](04-running-and-release.md#toolathlon-共用-mcp-工具清单)，并从实际模型请求核对工具可用性。

## 外部 Agent 共用部署

[DeepSeek Harness 评测部署](../../evals/deepseek-harness-deployment.md)提供共享检出、构建和原生 Bash 运行入口。[Toolathlon 对照](../../evals/Toolathlon/DEPLOYMENT.md#deepseek-harness-对照)维护任务专用配置和历史结果。

[BobFlow 评测部署](../../evals/bobflow-deployment.md)提供独立检出、上游运行时和 LongDS 验收条件。

## Conversation 用户结果采集

LongDS 和 Toolathlon 从同一[正式 HTTP 流程](04-running-and-release.md#conversation-评测共用入口)准备原件并提交对话，各自保留数据集材料清单、环境和评分。接入公开数据集的 Conversation 评测沿用这条链路。[公开数据集与运行适配](../devSpec/evaluation.md#2-公开数据集与运行适配)

LongDS 可通过[评测 Hook](04-running-and-release.md#评测-hook-装配)采集工具步骤，随后独立运行[数据分析核验](../context/data-analysis-verifier.md)。

## 验证与结果边界

现行运行范围以上述公开数据集为准。历史自建用例、夹具、评分和晋级记录按原版本查阅。发布资格按目标版本的实际证据判断。[评测盘点](02-current-case-inventory.md) · [运行与归档](04-running-and-release.md#公开数据集运行) · [证据分类](01-evidence-classes.md)

历史方法和结果可从以下记录查阅。[baseline-first 审计](03-baseline-first-audit.md) · [旧 E2E 矩阵观测记录](05-observability-metrics.md) · [Open / Galileo 历史检索报告](retrieval-benchmark-20260709.md)
