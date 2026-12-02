# 模型任务上下文索引

本目录按模型任务维护上下文模式：输入组成、事实来源、时间顺序、核验反馈、修复、跨轮及压缩边界。检索与维护使用[模型上下文管理 skill](../../.agents/skills/manage-model-context/SKILL.md)；上下文模式修改必须调用该 skill 并同步维护对应正文。

了解历史压缩、裁剪、卸载及按需加载的使用场景和触发条件，见[上下文管理](context-management.md)。

查询主决策首条系统消息的区块、来源和装配条件，见 [System Prompt 组成](systemPrompt.md)。

查询本地工具、模型调用名和可见条件，见[当前本地工具列表](tool.md#当前本地工具列表)。字段与约束见[工具参数明细](local-tools.md)。

查询 Skill 的部署、可见范围、工具回执、重复提醒及历史压缩后的重读，见 [Skill 处理流程](skill.md)。

查询单次工具输出的体积上限、超限回执和续读，见[工具输出超限的处理](tool.md#1-触发条件)。查询历史压缩后主模型收到的原件定位，见[主循环的压缩恢复](agent-loop.md#31-压缩后如何定位工具原件)。

查询模型收到的拦截原因及修复指引，见 [Runtime 拦截反馈](runtime-feedback.md)。该文档按触发场景整理现有反馈，并记录可执行性审查结果。

| 模型任务 | 正文 | 范围与状态 |
| --- | --- | --- |
| Agent loop 主决策循环 | [Agent loop 上下文模式](agent-loop.md) | 普通首步、原生工具回执、会话 Goal 的系统续轮、计划审阅和压缩后的原件恢复 |
| 数据分析核验器 | [数据分析核验器上下文模式](data-analysis-verifier.md) | 评测 Hook 采集工具步骤，闭环模式把失败意见与原工具回执配对送入主模型 |

早期目标定义和目标遵循核验的输入与采样结果，分别保留在[旧版目标定义核验](goal-verifier.md)和[旧版动作与回答核验](goal-compliance-verifier.md)。现行职责见[会话 Goal 决定](../adr/0066-session-goal.md)。
