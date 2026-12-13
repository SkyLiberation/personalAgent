# ADR 0014：自然语言入口调用既有领域能力

2026-08-03 决定。Conversation 从用户目标选择业务能力，领域 Application 仍拥有事实、权限、确认和恢复。[现行正式入口与对话主链](../architecture/core-architecture-current-state.md#3-正式入口与对话主链)

## 背景与决定

真实入口曾在未读取个人知识时返回澄清，在用户要求先确认删除时只回复文字，并在后台调查请求中提议未注册的能力。缺口是正式入口缺少可用业务动作或明确的能力边界。

模型从当步已声明的工具中选择动作。Admission 校验工具、作用域和目标绑定，业务能力负责授权、执行和记录结果。显式 API 和自然语言入口调用同一领域用例。

应用内知识管理和调查 Project 的退出分别见[知识管理退役决定](0061-remove-local-knowledge-management.md)和[Project 撤回决定](0015-withdraw-investigation-project.md)。
