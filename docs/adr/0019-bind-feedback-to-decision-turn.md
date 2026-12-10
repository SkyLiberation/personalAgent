# ADR 0019：按模型决策步骤绑定反馈

同一步中两个非法工具参数曾被算作两次模型尝试，模型收到反馈前就已停止。Journal 将模型动作的反馈关联到产生该动作的决策步骤，保留每条拒绝的原因和调用身份。前置检查产生的反馈只关联实际来源。

后续步骤可以依据同批反馈修正动作，循环按运行预算和未决执行等边界停止。[主循环及停止规则](../topics/runtime.md#conversation-loop)

## 验证与退出

原检查覆盖同批反馈送达和 Journal 重启恢复。两次正式任务均因预算耗尽而失败。[历史运行](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/revision-feedback-loop.md#L164)
