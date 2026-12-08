# 模型服务传输失败

MiniMax 套餐额度曾在耗尽后触发两次自动重试，原始证据、恢复边界与验收见[模型请求失败恢复](completed/model-request-recovery.md)。

## 2026-10-24 MiniMax medium 完整流程的响应头前断连

用户提高思考档位后，新36轮轨迹在首轮因传输未知停止，未交付回答；完整运行及预算由[MiniMax medium 的完整36轮验证](to_verify/verify_results/longds-analysis.md#5-minimax-medium-的完整36轮验证)拥有。本节只读定位，不修改生产传输或自动重跑已关闭轨迹。

MiMo 有一次在读取响应体时断连。原调用日志未保存足以判断断连方的信息。已执行的正常响应、断流与重定向反事实，以及仍缺的真实错误体，见[Provider 失败诊断](to_verify/model-provider-diagnostics.md)。

## 2026-10-23 原生工具会话续接规格

原生 assistant 调用与工具返回按调用身份成对保留，实际拒绝和未执行分别记录。已覆盖的前缀与原件由历史压缩和恢复入口管理。[主决策上下文](../context/agent-loop.md) · [跨轮输入回放](completed/conversation-tool-history.md)

## 2026-10-23 MiMo 工具流式接入规格

服务方返回的参数增量须合并为完整响应后再解码。首个增量可以记录时间，实际工具执行仍使用完整调用。模型响应用量与重试分别按逻辑调用及物理尝试核对。[传输适配器](../../src/personal_agent/infra/model_transport.py) · [指标与回放](completed/conversation-runtime-metrics.md)
