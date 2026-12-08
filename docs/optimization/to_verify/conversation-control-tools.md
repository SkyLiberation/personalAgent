# 会话控制工具与轮次交接

会话控制动作随步骤声明绑定处理器，按当次声明解码。澄清或限制操作的后果由对应的会话能力处理。方案送审和清单维护分别使用 Plan Mode 与 Todo。[控制工具实现](../../../src/personal_agent/application/conversation/control_tools.py) · [计划与清单契约](../../adr/0075-plan-mode-and-todo.md)

### 实施结果与验证

2026-12-02 的正式 Web 样本经历初审、修订和确认，确认前零写入，最终交付差额 −5。一次真实 MCP 写入后丢失回执，恢复时记为未知，远端执行一次。这些结果按当日协议解释。现行送审与执行清单的实际验证由[Plan Mode 与 Todo 完成记录](../completed/plan-mode-and-todo.md)维护。[原 Web 报告](../../../.tmp/conversation-control-tools-20261202/web-v3a/report.json) · [MCP 恢复回放](../../../.tmp/conversation-control-tools-20261202/unknown-mcp-v4/report.json)

### 无人值守评测的流程控制

LongDS Lite `t12` 第 15 轮的 Bash 已正常返回两组统计结果。模型把统计局限作为 `control_report_turn_status` 的 `limitation` 提交，HTTP 成功响应随之携带限制状态。评测入口跳过该轮评分并停止发送后续题目。[真实 SDK 请求](../../../.tmp/longds-base-1202-r2/t12/volume/personal/sdk/01c00faf61b24529a1f9670879493142.http.request.json) · [第 15 轮响应](../../../.tmp/longds-base-1202-r2/t12/volume/personal/turn-15.response.json)

2026 年 12 月 3 日，声明对照保留了 Bash 与文件工具。原状态调用在交互模式解析为 `limitation`，在无人值守模式按原调用 ID 返回 `provider_action_unknown`。保留 117 条非系统消息，用 MiniMax-M3.1-Flash 回放一次，消耗 64,780 tokens。模型以普通正文交付两组均值、差值、t 统计量、p 值及显著性，正文保留重尾分布等解释限制。答复模块将这次输出识别为 `answer`。本次回放止于第 15 轮最后一步，整题后续轮次与独立评分沿用原归档状态。[声明与拒绝记录](../../../.tmp/longds-unattended-controls-20261203/projection.json) · [真实模型回放结果](../../../.tmp/longds-unattended-controls-20261203/report.json) · [回放归档校验和](../../../.tmp/longds-unattended-controls-20261203/archive-sha256.json)
