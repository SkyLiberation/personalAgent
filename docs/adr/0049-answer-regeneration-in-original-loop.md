# ADR 0049：普通回答拒稿后沿原循环重新生成

2026-12-02 更新。每轮目标维护、通用语义核验及其实验开关已由[会话 Goal 决定](0066-session-goal.md)取代。下文保留本决定作出时的契约。

状态：最小实现及正常完整提交已验证，独立审查通过；前三轮3/3交付、原分[1,1,0]。回答拒稿后重生成未自然触发，第三轮用户结果失败，见[记录§36](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/verify_results/analysis-correctness.md#L1054)。日期：2026-11-03。

## 背景与决定

task2全量尝试第三轮的真实回答核验反馈已经进入原Loop；主模型继续计算后，两次调用答案按段修订工具均输出错误段号类型，Runtime按原有界修复规则停止，用户未收到答案。完整正文重提本来就可达，保留另一套编辑参数不是本次任务完成的必要前提。原失败见[记录§35](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/verify_results/analysis-correctness.md#L1012)。

用户要求参考smolagents的反馈后循环重新生成方式。本决定取消普通回答的revise_final操作及其段落编辑模型，由原Loop消费核验反馈、继续取证或提交完整新回答；普通正文和submit_final共用原FinalMessage、SubmittedFinal、核验及Completion出口。目标、引用、执行、核验与历史事实不新建owner。

## 参考、差异与防护

固定smolagents `96f33fa` 的配置式final_answer_checks失败写入真实记忆并进入下一步，模型重新提交完整结果；固定PydanticAI `922ee561` 的校验失败按原调用交回循环。源码装配与边界见[现有参考](https://github.com/SkyLiberation/personalAgent/blob/4aab7722c20c1bad60632bc56e48177ae040b62c/docs/agentRef/model-interaction-protocols.md)，不将第三方可选检查或最大步数兜底当作本工程Completion契约。

本决定替代 [ADR 0031](0031-complete-final-revisions.md)的普通回答局部合并。原稿及引用进入当次历史，新稿按需重新选择引用，由现有绑定器和 Verifier 检查。旧运行按原版本追溯。后续统一答复及 claim 路径退出见 [ADR 0055](0055-unified-conversation-answer.md)。

## 责任、复杂度与验证

2026-11-03 的全量运行复现了主循环反馈投影缺口：只留最新判决且置于旧回答之前。现按[目标维护 Spec §9.18](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/analysis-goal-maintenance.md#L1314)修正，原生交换通过 `runtime_feedback` 携带该次决定后真实产生的回执，Adapter 按原时间顺序发出 Runtime 消息。Journal 仍为唯一 owner；原始 assistant 和工具配对不变，提交动作的接纳不能覆盖后续核验失败。完整判决及修复在合法压缩前持续保留，确定性历史回放与语义收敛分别验收。

随后[新真实全量运行](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/verify_results/analysis-correctness.md#L1116)复现跨 run 同号回执被误删及压缩后仍超容量，反馈保留范围已重新打开，当前不作整体历史契约通过声明。保留完整重提入口和已成立配对，不恢复旧编辑工具或无界重跑；下一修正先重审身份及压缩边界。

删除 `revise_final`、四个专用类型、合并模块及对应双语资源。Conversation 复用原循环和门禁，Journal 保存真实交互。普通修正重新提交完整正文及必要引用，输出量和语义结果按实际运行记录。

唯一设计及先行验收由[目标维护Spec §9.16](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/analysis-goal-maintenance.md#L1262)拥有：新空会话连续前三轮，实际依赖产物滚动，原用户结果和协议检查分别计分，无隔离模型回放或重采。若真实新输入复现必要引用丢失或新循环无法完成，保留失败并按最早责任重审；不能据结构简化声称目标理解已解决，也不静默恢复旧协议。
