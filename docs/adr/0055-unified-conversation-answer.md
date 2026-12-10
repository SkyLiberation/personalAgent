# ADR 0055 统一 Conversation 答复提交

## 问题与依据

`canvas-list-test` 成功读取网页后失去普通答复入口。`find-alita-paper` 下载 PDF 后两次选证被拒，也没有交付。2026-11-15 决定移除 Conversation 的 claim 选证和修订流程，让读取来源后的模型仍能直接回答。

## 需求和实现规格

无工具调用的完整 Markdown 正文形成普通答复，模型可在正文链接实际读取的来源。遇到限制或失败时，模型单独调用 `control_report_turn_status(message, disposition)`，状态取 `limitation` 或 `failed`。两种提交都进入同一 FinalMessage 流程，Journal 记录候选和交付结果。

普通问答由主模型直接交付。可选的会话 Goal 由其自身服务管理，获授权的检索实验另有执行与完成检查。Web 用户需要补充信息时，Conversation 在原轮登记问题，用户回答后继续原轮。[会话 Goal](0066-session-goal.md) · [实验提交与完成](0037-experiment-submission-first-delivery.md) · [会话用户交互](0077-conversation-user-interactions.md)

## 实施与证据

LongDS 定向验证两轮均返回正式答复，实际发送 7 次模型请求，记录 142,063 token。两类语义核验均关闭，未运行独立评分。共享启动器按记录确认真实 Web 进程已经退出。[当时的采集记录](https://github.com/SkyLiberation/personalAgent/blob/eaa7639bdbc4c9fe6ea2a0dd7d4c6883597e2108/docs/adr/0055-unified-conversation-answer.md#实施与证据)

Toolathlon 的 `identify-all-songs` 曾因旧行引用的拒绝反馈而返回 HTTP 500。移除行引用要求后，一次复跑发出 64 份主决策请求，预算用尽，未生成评分所需的 `songs.md`，整题未通过。[当时的复跑记录](https://github.com/SkyLiberation/personalAgent/blob/eaa7639bdbc4c9fe6ea2a0dd7d4c6883597e2108/docs/adr/0055-unified-conversation-answer.md#toolathlon-答复引用)
