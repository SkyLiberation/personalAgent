# Galileo RAGBench 检索组件评测

数据集每题提供候选文档和句子级标签。评测报告分别使用 `all_relevant_sentence_keys` 和 `all_utilized_sentence_keys` 计算相关与实际使用的证据召回指标。

## 策略

- `galileo_keyword_sentence` 按问题与候选句子的关键词重合度排序。
- `galileo_doc_first_lexical` 先按关键词排文档，再在每篇文档内排句子。
- `galileo_shared_evidence_selector` 使用共用证据选择器，以词法和支持度为候选句子排序。

## 运行

```powershell
uv run --extra dev --dev python -m evals.galileo_ragbench.runner --subset covidqa --split test --num-queries 30 --strategy galileo_keyword_sentence --strategy galileo_doc_first_lexical --strategy galileo_shared_evidence_selector --output .tmp/galileo-ragbench/lexical.json
```
