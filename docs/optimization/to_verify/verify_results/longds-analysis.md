# LongDS 连续任务验证记录

Netflix task3 中文用例包含 36 个连续用户轮次。早期采集用于定位执行与停止位置，后续完整轨迹的逐轮分数单独记录。[固定用例和验收条件](../longds-analysis.md)

## 1.2 独立能力 target 的结果与剩余边界

[正式采集](../../../../.tmp/longds-implementation-20261023/l1-python-target/report.json)已结束：原计划最多两轮，实际请求第 1 轮、完成回答 0，第 2 轮未发送；完整任务尚余 35 轮未请求。实际 Final 是达到执行预算上限的限制，具体停止项为 40 次主决策，累计 tokens 未达到 10M。独立官方 Judge 对这份实际 Final 判 0；不以此前草稿或工具统计替换它。[只读审计](../../../../.tmp/longds-implementation-20261023/python-target-audit.json)及[评分原件](../../../../.tmp/longds-implementation-20261023/judge/l1-python-target/report.json)均保留。

旧工具采集的第 1 轮有 7 次成功的 Python 执行。其最终答复为限制状态，独立评分为 0。

## 5. MiniMax medium 的完整36轮验证

该次配置在第 1 轮等待响应头时断连。真实请求约 285.5 秒后中断，未取得响应头或正文。重试收到了完整响应，旧请求的用量保持未知。该次未取得完整 36 轮成绩。[传输记录](../../model-provider-transport.md#2026-10-24-minimax-medium-完整流程的响应头前断连)

## 完整 task3 与恢复

后续独立的 task3 轨迹交付 36/36 轮，官方评分 27/36。第 17→18 轮形成进程恢复证据。逐轮错例按原报告判断，提前舍入、并列排序和成文取错列各有不同的最早责任。[原题错例审计](analysis-correctness.md) · [原规格与运行登记](../../../evals/02-current-case-inventory.md)

## 12. task2 完整前后验证

**完整比较已取得，新2/34，旧3/34。** 新正确轮次只有1、2；第24—34轮新增评分0/11。只对第三段新增11份答案发起评分，67,188tokens，原23份判断与原文件保持。新34轮总评分273,935tokens；加旧答案复评260,870及新预算资格6278，本次统一账本合计541,083／1M，未知0。[完整评分](../../../../.tmp/cf27/new-score-complete.json)、[完整逐轮表](../../../../.tmp/cf27/comparison-complete.md)及[结构化比较](../../../../.tmp/cf27/comparison-complete.json)与原23轮阶段文件分开保存。
