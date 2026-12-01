# Open RAGBench 检索组件评测

本目录评估公开 Open RAGBench 数据集的检索候选、排序与证据选择。

## 数据与边界

- 数据加载器从 Hugging Face 下载数据集的 `pdf/arxiv` 目录。
- `--corpus-mode relevant` 只加载抽样问题的相关文档，`full` 加载完整语料。
- 报告包含 MRR、Recall@k、运行时间和部分策略的逐题排序诊断。

## 主要策略

- `keyword` 按文档与章节的关键词重合度排序。
- `structural` 按语料中的文档和章节关系调整排序。
- `doc_first_section` 先排文档，再排入选文档的章节。
- `ask_retrieve_shared_evidence_selector_lexical` 使用共用证据选择器，以词法与支持度为证据排序。

运行 `--help` 可查看策略与参数。

```powershell
uv run --extra dev --dev python -m evals.open_ragbench.runner --help
```

## 示例

```powershell
uv run --extra dev --dev python -m evals.open_ragbench.runner --strategies keyword,structural,doc_first_section --num-queries 30 --corpus-mode relevant --output .tmp/open-ragbench/component-comparison.json
```

## 解释结果

策略提升只能准入“检索机制候选”。若要改变生产 Context/Tool/Agent 行为，必须先用相同自然用户目标运行当前 Conversation baseline；目标改动完成后仍由 Product E2E 证明用户结果、scope、零写入和关键反事实。
