# LongMemEval-S 五题对照

比较关闭 Goal 后，personalAgent 和 DeepSeek Harness 如何在新会话里从旧对话查证并回答。双方使用同一个只读历史查询工具，长期知识的写入与维护另有独立契约。本次属于评测接入和定向对照。

| 需求 | 输入与验收 |
| --- | --- |
| LME-1 样本可复现 | 固定 cleaned S 发布版本 `98d7416c24c778c2fee6e6f3006e7a073259d48f`。取知识更新题 `6a1eabeb`，以及发布顺序中首个可回答的跨会话综合题 `0a995998`、时间推理题 `gpt4_59149c77`、单会话事实题 `e47becba` 和首个缺证题 `0862e8bf_abs`。保留英文原题和问题日期。 |
| LME-2 共用历史 | 每题以完整的时间标注会话作为初始事实。工具提供 FTS5 搜索和按标识读取原会话。每方拥有独立实例和新会话。提供给工具的数据仅含原文、角色、日期与重新分配的会话号。参考答案、证据标签和对方结果留在评分进程。 |
| LME-3 真实决策 | 两边使用同一聊天模型和服务方。personalAgent 经正式 Conversation HTTP 入口并关闭 Goal，沿用评测核验配置。DeepSeek Harness 经官方 SDK 容器入口，只启用同一份 MCP 工具。预检双方实际模型工具声明和中立历史读回。 |
| LME-4 独立判分 | 保持上游题型 Prompt。当前环境用 `LONGDS_JUDGE_*` 指定的适配评分模型，记录实际模型。先用跑步题正反答案校准，封存答复后评分。分别记录正式答复、有效评分、通过、失败和未执行。 |

每题每方执行一次，默认累计 500,000 tokens、16 个模型步骤、单次输出 32,768 tokens、工具并发 1、工具调用总数不限、传输等待 1,800 秒。历史经搜索按需读取，预算覆盖若干次查询和原文比对。评测直接复用已装配 MCP 对照运行链。预检环境失败时先停止；真实题正常失分保留，继续其余题。用量与耗时达到停止线时，按完整原子样本记录。预算以[测试限制](../TEST_LIMITS.md)为准。

## 运行

从仓库根运行。需要已构建的 [DeepSeek Harness 评测镜像](../deepseek-harness-deployment.md)、Docker 中的 `pgvector/pgvector:pg17`、支持 FTS5 的 Python、`.env` 中的聊天及独立评分模型配置，以及 [BrowseComp-Plus 共用运行器](../BrowseComp-Plus/README.md)和上游评分器的 Python 依赖。

```powershell
$cache = '.tmp/lme-20261127/source'
$run = '.tmp/lme-20261127/run-01'
.venv/Scripts/python.exe -B -X utf8 -m evals.LongMemEval-S.run collect --source $cache
.venv/Scripts/python.exe -B -X utf8 -m evals.LongMemEval-S.run run --source $cache --output $run
.venv/Scripts/python.exe -B -X utf8 -m evals.LongMemEval-S.run grade --source $cache --capture $run --output '.tmp/lme-20261127/grade-01'
```

`--source` 下放固定版本的 [longmemeval_s_cleaned.json](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/98d7416c24c778c2fee6e6f3006e7a073259d48f/longmemeval_s_cleaned.json)。评分另读固定版本的 [evaluate_qa.py](https://raw.githubusercontent.com/xiaowu0162/LongMemEval/9e0b455f4ef0e2ab8f2e582289761153549043fc/src/evaluation/evaluate_qa.py)。使用独立输出目录保存计划、实际双方轨迹、搜索调用、校验和及逐题判分。

## 2026-11-27 五题结果

双方均执行 5 题，交付 4 份正式答复，各通过 3 题。双方实发配置一致采用 MiniMax-M3.1-Flash、16 个主模型步骤和 500,000 累计 tokens。personalAgent 的正式轨迹确认 Goal 关闭，DeepSeek Harness 的有效工具清单只有两个 MCP 操作。评分采用上游提示词和 MiniMax-M3.1-Flash，两个校准样本判分符合预期。[运行计划](../../.tmp/lme-20261127/run-01/plan.json) · [逐题评分](../../.tmp/lme-20261127/grade-01/summary.json)

| 用例 | personalAgent | DeepSeek Harness |
| --- | --- | --- |
| `6a1eabeb` 知识更新 | 通过，答 25:50 | 未通过，答 27:12 |
| `0a995998` 跨会话综合 | 未通过，答 2 件 | 通过，答 3 件 |
| `gpt4_59149c77` 时间推理 | 通过 | 通过 |
| `e47becba` 单会话事实 | 通过 | 通过 |
| `0862e8bf_abs` 缺证拒答 | 步骤耗尽，无正式答复 | 步骤耗尽，无正式答复 |

跑步题中，两边的搜索都命中了新旧会话。DeepSeek 的结果片段显示了新会话的标识，但未包含 25:50。它只读回旧会话就提交了答复。衣物题中，personalAgent 已列出取新靴、退旧靴和取外套，却把新旧两双靴子算作一件。缺证题在 16 步停止前，双方分别执行了 35 次和 58 次检索或读回操作。[跑步题 DeepSeek 轨迹](../../.tmp/lme-20261127/run-01/6a1eabeb/deepseek/turn.json) · [衣物题评分](../../.tmp/lme-20261127/grade-01/0a995998.json) · [缺证题评分状态](../../.tmp/lme-20261127/grade-01/0862e8bf_abs.json)

五题生成用量分别为 346,650 和 513,995 tokens，记录的模型步骤为 33 和 34，共用历史工具调用为 59 和 81 次。评分 10 次调用共 4,656 tokens，其中两次用于校准。本次是共用检索工具下的定向对照，证据范围为已选的五道公开英文题。[采集校验和](../../.tmp/lme-20261127/run-01/checksums.sha256) · [评分校验和](../../.tmp/lme-20261127/grade-01/checksums.sha256)
