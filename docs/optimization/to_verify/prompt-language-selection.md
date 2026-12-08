# Prompt 语言及模型配置的验证范围

2026-10-27 的实验同时替换了工程提示语言、生成模型和独立评分模型。题面与材料沿用该次封存版本。组间差异只用于解释这套组合配置的结果。双语 Prompt 的正文与反馈分别由[排版完成记录](../completed/prompt-markdown-presentation.md)和[英文动态反馈完成记录](../completed/english-owned-feedback.md)维护。

## 2. 需求与验收

核对英文请求里模型实际收到的工程提示、Schema 和修复反馈，确认用户输入保真。生成与评分分别冻结配置、预算和原始响应。对同一组历史答案重新评分时记录新的评分器身份，原分数保留。[双语及 MiMo 验证](verify_results/prompt-language-mimo.md)

## 原题结果与边界

MiMo 引用参数修订后的两段 task2 运行累计交付 7/34 轮，其中 6/7 轮答对；后段仍有两次对象参数作为字符串被拒。该次组合未完成全题。[分段成绩](verify_results/tool-schema-reference.md#最新task2完整测试)

MiniMax 另一次采集在第 25 轮遇到套餐限额，原段交付 24/34 轮，4/24 轮答对。各次接续、评分及其用量以对应原件为准。[评测盘点](../../evals/02-current-case-inventory.md)
