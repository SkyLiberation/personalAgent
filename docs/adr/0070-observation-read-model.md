# ADR 0070 会话观察读模型与证据来源

## 背景

任务页漏掉聊天已经收到的进度。步骤诊断用正文相等猜测冻结请求里的回执。部分归档评测用原通过成绩补足缺失的材料。三处读端都能取得带身份的运行事实，可以在现有写入职责内修正。[原始失败与验收用例](../optimization/completed/observation-read-model.md)

## 决定

会话、任务、步骤、请求历史与指标的读模型归入 `application/conversation/observation/`。聊天和任务页共用带首次可见位置的消息条目。任务索引随会话提交登记新增槽位，在固定水位按 `(seq, ordinal, item_no)` 翻页。任务归属继续由原任务绑定和实际领取证明。

会话在发生工具拒绝的写入处记录阶段及精确调用。步骤诊断只结合模型声明、会话处置、网关实际尝试与下一主步骤的冻结请求。直接结果、修剪版、摘要来源及协议修复按历史区块角色解释。管理员指标读取固定 Journal 修订后独立封存一份授权审计样本，步骤诊断与聚合复用该批关联。普通用户读取获准视图。Web 和 CLI 共用计算入口。

评测用同一范围的运行事实、实际程序输出与浏览器观察逐项检查。原评分保留为归档信息。来源缺失保留证据不足。完成仍由各自的生产契约决定。

DeepSeek Harness 固定版本 `841f76d3c51966375ebed9b25512ebce4ac02079` 用工具开始事件建立结果来源，查询复用历史折叠。沿用在来源确定处绑定身份及共用解释的做法。任务消息索引是同库派生索引。网关、模型原件、会话 Journal 及浏览器的事实分别由原入口拥有，避免为一致查询改造执行和恢复协议。[固定版工具批次](../../evals/agents/deepseek-harness/packages/core/tools/src/batch.ts) · [固定版历史查询](../../evals/agents/deepseek-harness/packages/session-query/session-query/src/tracing.ts)

## 切换与验证

前后端、CLI、评测消费者和存储格式同版切换，使用新库及新原件目录。回退使用原代码和独立的原目录。切换前以固定归档核对消息身份、跨任务归属、审计权限、原件缺失和评分反事实。Web 和离线指标从同一封存样本读出相同结论。[Web 协议](../api.md#原任务与交付) · [观测口径](../topics/observability-governance.md#13-按模型步骤查看工具调用) · [验收记录](../optimization/completed/observation-read-model.md#6-验证结果)
