# ADR 0038：按用户授权提前接入历史压缩

- 日期：2026-10-21
- 状态：实施例外。已有后续自然压力局部证据，完整产品验收未完成
- 原定复审日为 2026-11-21。原条件要求移除届时仍缺自然压力证据的未验收路径。已取得的局部证据见下文。现行压缩契约见[上下文管理](../context/context-management.md#1-历史压缩)。
- 设计：[主循环 §3.11](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/conversation-loop-boundaries.md#L453)

## 依据与决定

早期真实 E1 没有触发自然容量拒绝，用户授权先接入压缩。例外仅涉及实现前的自然压力证据；原文、授权、计量、恢复与完成仍由既有契约保障。

2026-11-03 替换为按完整交互压缩。检查点按 run、已覆盖决策及源 digest 绑定有序前缀；Journal 拥有原交互和费用，Artifact 保留可授权读取的原件，摘要只改变模型输入。复用原 Model Port 与容量门禁。只有成功提交费用、实际缩小、来源仍匹配且版本未变时才激活候选。保存失败、失效或仍超容量时沿原边界停止。[完整交互压缩](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/analysis-goal-maintenance.md#L1354)

## 验证与退出

2026-10-21 首个摘要因输出全为 reasoning 且 `finish_reason=length` 停止，113,273 tokens，未激活检查点。事后费用从真实 SDK 异常对账。2026-10-22 历史非思考样本验证局部生成、消费与恢复，摘要仍沿用原错误，未证明语义保真。后续配置改为继承部署 thinking。[历史评测](../evals/02-current-case-inventory.md#2026-10-22-非思考摘要的局部验证)

## 2026-10-25 LongDS补充证据

36 轮原运行完成交付，官方答案 27/36。五轮后段触发 1M 配置下的本地估算门禁，并观察到摘要激活、后续消费和单次计费。该证据属于该运行，实例最大实发输入为 298,355 tokens。原 C6 及压缩后跨进程复用另列，例外未据此自动退出。现行修订的两次自然压力、后继消费与外部中断详见[后续验证 §39](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/verify_results/analysis-correctness.md#L1152)。
