# personalAgent 项目经历

personalAgent 的开发起点是公开任务里可观察的失败。多轮分析要在第十次追问时仍用对字段，批量下载要把文件放进用户指定的目录，协作开发要在所有成员收工后交出能通过测试的代码。我们用 `evals/` 保留上游题面、准备隔离环境并评分，用 `src/personal_agent/` 实现模型实际调用的能力，主要参照 DeepSeek Harness 的原生行为。[评测索引](../evals/README.md) · [工程代码地图](../architecture/code-map.md)

## 一次下载成功为什么还会丢分

SwarmBench Batch Download 的第 031 题要求按目录交付文件。两端下载的 14 个文件逐个核对，文件名与 SHA-256 全部相同。personalAgent 把其中 8 个放进 `annual report`，6 个放进 `metadata sheet`。评分器要求的两个目录名均使用下划线，14 条相对路径全部失分。工具确实完成了写入，模型列出的清单也与自己的工作区一致。把原题、执行回执和评分器读取的路径连起来，才能解释差异。[逐题归因及测试条件](../problems/SwarmBench/README.md)

沿这道题可以走读三个边界。

1. **模型看到什么。** 评测端通过 Web 提交原题，下载服务通过 MCP 暴露。生产组合根装配模型、工具执行器和会话日志。会话服务按已提交历史、当前可见工具和预算构造本步请求，模型自己选择搜索、浏览或下载。[评测入口](../../evals/SwarmBench/personal.py) · [组合根](../../src/personal_agent/orchestration/runtime.py) · [请求构造](../../src/personal_agent/plugins/core/agent_loop/decision_request.py)
2. **调用实际发生了什么。** 模型给出工具名及参数，会话服务校验调用。工具策略可拒绝或要求确认，只有获准调用才进入相应执行器。工具结果或拒绝原因返回同一循环，成为后续决定的输入。第 031 题的下载回执可以证明写入成功，目录是否符合原题还要读工作区。[会话主循环](../../src/personal_agent/application/conversation/service.py) · [工具网关](../../src/personal_agent/governance/gateway.py)
3. **怎样判断交付。** 会话提交最终答复后，评测端独立检查文件、路径和清单。50 题中，两端平均下载 F1 分别为 0.9800 和 0.8082，但严格整题交付都为 0/50。两端各有 49 题使用 Markdown 代码围栏，严格判据要求整段答复可直接解析为指定 JSON。分项指标和严格判据各回答一个具体问题。[评分报告](../problems/SwarmBench/README.md)

## 如何参照 DeepSeek Harness 接入能力

以团队任务板为例。在参照版本 `da0d9842`，DeepSeek Harness 的工具插件按根会话的 Team 模式向成员开放创建、列出、读取、更新四个工具。成员按修订号认领就绪任务，任务依赖决定何时可认领，成员消息与启动由子 Agent 接口处理。[固定版本工具装配](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/team/tool-agent-team/src/index.ts) · [任务板](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/team/agent-team/src/task-board.ts)

personalAgent 在本地委派和团队工具组启用时装配这四项操作。调用方的主体和根会话确定任务板范围，成员身份来自当前执行授权。`TeamTaskBoard` 校验任务依赖、认领条件和修订号，SQLite 在事务内提交更新。父会话另行接收子任务回执。CooperBench 据此让两端各用自己的委派和协作机制修改共享代码，再按功能评分。任务板能登记“完成”，能否交出可运行代码要看逐功能测试。[模型工具](../../src/personal_agent/plugins/team/tool_agent_team/tools.py) · [任务规则](../../src/personal_agent/plugins/team/agent_team/task_board.py) · [事务存储](../../src/personal_agent/plugins/team/agent_team/infra/sqlite_journal.py) · [CooperBench](../../evals/CooperBench/README.md)

以上源码坐标按 personalAgent 的 `eaa7639b` 及 2026-12-09 工作树核对，其中包括未提交的团队实现。各次运行的实际版本、模型、工具和预算以报告为准。

另一个例子是部署盘点。过去只读默认预设的工具表，第二个预设独有的写入工具就消失了。现在盘点接口逐个读取预设实际装配的工具。直接执行入口仍只使用默认预设，避免把其他预设的工具开放给当前调用方。[问题与验证](../optimization/completed/plugin-services.md) · [装配决定](../adr/0087-plugin-runtime.md)

## 面试介绍稿

> 我持续开发 personalAgent，一个用公开任务检验能力的智能体运行时。比如 LongDS 要求 Agent 对同一份数据连续回答几十个问题，SwarmBench 要求它调用 MCP，把一批文件交到指定目录。我负责把这些任务接到真实会话入口，并以 DeepSeek Harness 为主要参照，在相同题面下检查双方的执行轨迹和最终产物。
>
> 在运行时里，模型选择工具和下一步动作，程序负责会话历史、权限、预算和执行回执。做多 Agent 协作时，父会话可以派发子任务，成员按任务板的依赖和版本认领工作。评测时我会追到每个评分项。例如有道下载题，两边拿到的 14 个文件内容完全相同，我们却因为目录名用了空格而失分。这个问题靠看模型答复或统计工具成功次数都发现不了，要对照用户要求、落盘路径和评分器。
