# ADR 0045：原生工具循环与模型响应恢复

## 背景与问题

LongDS 第 14 轮已完成计算，模型两次返回 Markdown，旧协议却要求再生成一份 Final JSON，最终没有交付。首版要求所有答复都通过工具提交，第 17 轮又因普通正文被拒而失败。[原始问题、修订与运行证据](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/conversation-loop-schema.md#L494)

## 决定与责任

主循环接收原生工具调用与助手正文。工具调用按当步声明解码，再由对应业务能力校验和执行。普通答复与限制或失败状态使用同一交付出口。[答复提交](0055-unified-conversation-answer.md)

Conversation 在解码前保存完整模型响应，Journal 提交原件引用和已发生用量。恢复时通过稳定的 `invocation_id` 找回同一次调用，优先解码已有响应，接续尚未完成的处理。缺少终止标记时保留原件并拒绝该响应。Web 和 SSE 分别呈现上游服务、本地输出与 Runtime 错误。[会话存储](0054-session-run-step-journal.md#存储启用与验收) · [主请求重试与恢复](0073-model-request-recovery.md)

## 迁移、验证与撤回

迁移时检查的数据目录有 0 个活跃 Journal head。封存运行保留原协议和原评分。历史阶段的生成、交付和恢复结果分别记录，正文成功提交只证明该次交付。
