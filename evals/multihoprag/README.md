# MultiHopRAG 检索组件评测

本目录衡量公开 MultiHopRAG 数据集的多跳证据召回与排序。

## 与 Open RAGBench 的区别

- 一个多跳问题通常关联 2–4 篇证据文章。
- 评测按问题类型报告 MRR、Recall@k 和 NDCG@k。
- 比较时固定语料范围、抽样种子和样本数。

## 策略

`keyword` 按完整文章的标题和正文计算词法命中，输出排序后的证据文章 ID。该策略沿用旧版 `parent_only` 的文章级候选范围，结果标记为 `keyword_parent_only_v1`。

## 示例

```powershell
uv run --extra dev --dev python -m evals.multihoprag.runner --strategies keyword --num-queries 30 --output .tmp/multihoprag/component-comparison.json
```

运行 `--help` 可查看策略与参数。

```powershell
uv run --extra dev --dev python -m evals.multihoprag.runner --help
```

组件指标改善后，若要接入生产，仍需执行 Conversation baseline 与目标 Product E2E；不能把 retrieval-only 分数直接解释为用户答案完成率。
