# ADR 0037：实验研究提交与完成

- 2026-10-22 按用户目标修正交付范围。旧文件交付证据保留原身份。
- 范围：经部署授权的检索实验。普通会话答复见[统一答复决定](0055-unified-conversation-answer.md)。
- 原决定依据：[提交与文件交付范围](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/research-experiment-protocol.md#L448)

## 问题与依据

真实 E1 已提交报告，随后批量下载 110 个资源时收到 HTTP 429，整例被计为失败。用户要求验证模型能否自主实验、消费实际结果并回答，交付范围只包括答复。

## 决定与责任

模型选择工具、程序、输入、实验和停止时机。Journal 先保存 `SubmittedFinal` 及已发生用量。Conversation 恢复确切正文和引用，实验 Completion 核对实际成功、查询覆盖、开发／冻结／最终评测次序、方案身份、权限及未决执行。发现缺口时将真实反馈交回模型。

检查通过后返回已提交的 `FinalMessage`。恢复提交和读取已完成结果使用同一完成规则。实验生成的程序、排名、输入和输出由 Artifact 保存，供执行对账。

## 验证与结论边界

通过生产 Web 入口分别恢复原 E1 的两份状态，`0140` 位于提交后、发布前，`0145` 已完成。两次恢复返回相同正文，`resources` 为空，执行记录和原用量保持不变。没有新增 Artifact、模型调用或实验。

这两次恢复只覆盖提交后的确定性边界。报告的语义正确性和完整研究能力仍需独立验证。
