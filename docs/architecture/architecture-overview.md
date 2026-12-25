# personalAgent 整体架构介绍

**插件提供专业能力，角色预设限定使用范围，会话把操作结果带回下一次决策。** 模型负责选择方法、解释证据并决定下一步。运行时负责控制它能看到的材料、能执行的操作，以及执行结果如何保存和恢复。

## 架构总览

```mermaid
flowchart LR
    P["能力插件<br/>技能、工具、使用指引"] --> C["本步上下文<br/>目标、证据、可用操作"]
    R["角色预设"] -->|限制可见范围| C
    C --> M["模型决策"]
    M -->|提出操作| G["运行时检查<br/>权限、审批、预算"]
    R -->|限制操作范围| G
    G -->|获准| E["执行工具或委派成员"]
    G -->|拒绝原因| C
    E -->|回执与产物引用| S["会话记录"]
    S -->|按需读取| C
    M -->|提交答复| A["按任务约定检查交付"]
```

主循环只需要知道怎样构造请求、处理行动和接收结果。领域插件可以改变模型做决定的方式，同时沿用相同的授权和恢复规则。[核心插件与调用链](code-map.md#八个核心插件的源码入口) · [系统指令与步骤信息](../context/systemPrompt.md#从预设到模型请求)

## 为什么需要这些边界

同样需要“汇总数据”，任务的难点可能在选择分析口径，也可能在处理大量明细。两种问题需要改变不同的环节。

| 任务中的风险 | 由谁处理 | 模型据此做什么决定 |
| --- | --- | --- |
| [LongDS 多轮分析](../problems/longds/lite-24-summary.md)中，错误字段会影响后续排名和分组 | 闭环评测的[步骤核验器](../context/data-analysis-verifier.md)对照原始要求、脚本和输出，指出具体偏差 | 复算、补充证据或沿用本步结论 |
| [MS-Eval 成绩汇总](../problems/MS-Eval/README.md#personalagent-ptc-四题复验)需要数百次查询 | [PTC](../adr/0125-ptc.md)允许程序在授权范围内分页取数和汇总，按子调用记录执行事实 | 选择统计口径，编写程序，判断汇总结果是否充分 |
| [CooperBench 协作开发](../problems/CooperBench/README.md)需要合并多个成员的改动 | [团队任务板](../adr/0078-agent-teams.md)保存依赖、责任人和修订号，工作区单独检查写权限 | 确定谁能并行开发，何时可以集成 |
| [模拟采购](../optimization/completed/conversation-user-interactions.md#6-验收结果)要等待批准，进程可能重启 | 审批绑定原操作，执行方提供订单回执 | 根据授权状态和既有回执决定等待、核对或答复 |

## 架构怎样承载这些变化

### 专业方法与执行能力

[技能目录](../context/skill.md)先给模型可见技能的摘要，模型选中后再加载具体方法。同一套文件和计算工具可以服务于市场分析和文献调研。增加一种技能来源时，实现 [`SkillProvider`](../../src/personal_agent/application/conversation/skills.py) 即可沿用现有的选择和加载协议。

部署配置决定可安装的插件，预设从中选择角色所需的能力。宿主用 Pydantic 校验配置，用 Dishka 组织服务依赖，用 Pluggy 收集扩展。[插件装配](code-map.md#受信任模块装配) · [新增插件](code-map.md#新增插件放在哪里)

### 角色与协作

在 [SwarmBench 的隔离配置](../../evals/SwarmBench/README.md#personalagent-主子会话隔离)里，负责人可以派工和等待，下载工具只交给成员。成员带回文件位置和执行结果，负责人据此核对交付。

有依赖的开发任务还需要共享进度。任务板上的认领决定谁负责，文件能否修改由[工作区授权](../adr/0076-session-workspace-sandbox.md)决定。负责人创建[动态角色](agent-decisions.md)时，只能在预设授权内进一步限制工具。

### 跨轮次恢复与交付

模型的上下文窗口会裁剪或压缩，业务事实仍要能查回。默认的 [JSONL 会话后端](../adr/0118-session-transactions.md)保存提交记录，产物通过引用重读。成员服务和后台作业管理各自的执行状态，完成后向原任务[回送结果](../adr/0064-continuable-agents-and-background-results.md)。

执行成功只证明操作已经发生。文件交付还要核对内容和位置，采购则要核对供应商是否接单。外部写入中途断开时，恢复流程先检查原调用的状态和回执，避免重复执行。[核验与交付](../topics/verification-and-completion.md) · [写入后中断复验](../problems/Agent-Durability-Lab/ambiguous-effect.md#修复复验)
