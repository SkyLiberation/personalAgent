# ADR 0048：Conversation 每轮维护任务目标

2026-12-02 更新。每轮目标维护、通用语义核验及其实验开关已由[会话 Goal 决定](0066-session-goal.md)取代。下文保留本决定作出时的契约。

2026-11-12 采用版本化目标条目，2026-11-13 将目标链从会话转为任务，并接入统一主循环。[现行任务切换](../context/agent-loop.md#同一对话中的任务切换)

## 背景与决定

真实 LongDS Task 2 在收到原用户消息和原生历史后，仍更换名单范围和必要条件。引入可校验、可恢复的当前任务目标，让后续动作与回答共享同一有效任务解释。[原六轮诊断](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/verify_results/analysis-correctness.md#L366)

每轮先维护任务。模型以 `submit_goal_patch` 提议任务归属与版本化条目变更，用户原话继续拥有约束。启用目标核验时，Runtime 先取得对应回执；Journal 在同一次提交绑定轮次任务与已接纳变更。执行、计划、核验和恢复只消费对应任务及可见分支。执行限制由原治理入口负责。按需读取 `read_current_goal` 返回生效快照，读操作不会提交修改。[增量目标规格](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/analysis-goal-maintenance.md#L232) · [核验责任与开关](0050-verification-feature-flags.md)

复用现有 Journal 和原生反馈闭环，不复制目标存储。旧独立意图分类、单正文和文稿替换协议已退出。早期强制在作答前读目标的规则已移除，正式输入继续包含生效目标。[统一主循环规格](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/analysis-goal-maintenance.md#L172)

2026-11-23 接受可选装配设计，生产默认装配 Goal。2026-11-26 将模块开关与 LongDS 的运行条件解耦，工具、网络、授权和工作区配置由各自责任边界管理。模式绑定到会话的每个 Turn，恢复前校验。Goal 关闭时，持久 Bash 工作区从现有会话授权与冻结前驱取得身份。回答核验消费已接纳 Goal，构造时校验这项依赖。具体装配、准入与验收由[Goal 模块装配规格](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/analysis-goal-maintenance.md#L108)维护。

## 验证与退出

旧 `.tmp/gm631/` 六轮独立评分 2/6，保留原接入身份。单正文四项契约和职责分离的三轮结果分别留在原记录。现行任务切换的实际验收按统一规格报告；若目标归属、原要求、反馈或恢复出错，使用对应的真实轨迹定位与复验。[早期目标结果](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/verify_results/analysis-correctness.md#L884) · [核验分离结果](0047-user-goal-verification-context.md)
