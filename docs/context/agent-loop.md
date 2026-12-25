# Agent loop 上下文模式

[会话消息视图](../adr/0123-session-surface.md)将系统提示放在首位，再接入获准的后台来源和对话消息。会话按冻结轮次提供消息位置与来源，原生工具交换插入、答复去重和摘要替换共用同一组答复位置。主模型调用在持久登记时固定历史来源位置，包含有序前驱、当前 Turn 修订和来源到请求区块的映射。工具回执剪枝与摘要在 Journal 中提交直接替换，构造器和授权诊断以同一折叠解释该位置。来源标签只在诊断读取时使用，模型输入继续使用原消息和工具配对。[任务及历史来源设计](../optimization/to_verify/task-outcome-evidence.md#4-r2-从一次模型调用追到原消息)

主模型读取本轮输入、冻结的会话前驱和获准工具。普通问题首步可直接交付正文或调用工具。Web 宿主为需要跨轮的工作装配会话 Goal。模型决定何时使用目标工具，Runtime 负责授权、版本和执行状态。[会话 Goal 决定](../adr/0066-session-goal.md)

普通主、子决策默认省略 `max_tokens` 和 `max_completion_tokens`，由模型服务处理输出长度。资源策略给出的显式上限仍经服务方字段映射。未给出上限时，发送前的窗口检查仍计入输出预留。详见[单次输出与累计预算](../budge/README.md)和[子会话策略](../adr/0100-child-activation.md)。

## 1. 目标与输入责任

首条 `system` 消息承载主模型职责和通用规则。当前工具定义在请求的 `tools` 中。[工具插件](../adr/0108-tool-steps.md)按本次发送的声明解码响应，目录变化不会给原步骤增加工具。新用户请求使用 `user`，宿主启动的自动轮使用 `system` 并指明目标 ID、修订、目标正文、本轮序号及上限。状态查询与变更通过原生工具回执接续。[System Prompt 组成](systemPrompt.md)

空会话通过 Web 命令创建 Goal 时，首个自动轮从创建记录取回用户提交的完整命令。模型先收到宿主续轮指令，再收到这条原始 `user` 命令。后续决策按原顺序接续同一份命令、助手调用和回执。会话已有聊天记录时沿用真实前驱。[会话 Goal 决定](../adr/0066-session-goal.md)

**会话接续。** SQLite Journal 固定本轮有权读取的前驱、任务文件和执行授权。历史保留真实用户原话、系统续轮指令、已交付答复及成对的工具调用和结果。子任务结果进入原父轮，后台作业结果可由原轮、同源 Goal 或独立结果轮领取。[历史投影](../../src/personal_agent/application/conversation/model_history.py) · [后台结果](../adr/0064-continuable-agents-and-background-results.md)

**团队来信。** 本步可见 `list_agents` 时，负责人和成员都能看到协作提示。运行中的收件人通过下一次模型请求接收来源为 `agent_team` 的执行材料，发送人由当前授权绑定。登记请求时同步领取消息，后续步骤沿历史读取。若来信晚于请求冻结、早于普通答复提交，循环保留原候选，在下一步接入来信后重新决策。[终答前复查](../adr/0107-agent-loop.md#2026-12-18-团队来信与待提交答复)消息不改变用户指令、资源授权或完成事实。等待下一步输入时，团队来信、可领取的完成通知和用户同轮补充都能唤醒 `wait_agent`。各类输入仍按自身的领取规则进入模型请求。[团队消息契约](../adr/0078-agent-teams.md#运行中的协作消息)

**同轮补充。** Web 用户在运行中追加的消息按原文进入下一步，位置在此前已完成的助手和工具交换之后。用户可以补充或纠正当前工作。更改会话 Goal 须经过该 Goal 的写入口。[同轮补充指令](../adr/0054-session-run-step-journal.md#同轮补充指令)

**具名问题答复。** [ADR 0077](../adr/0077-conversation-user-interactions.md) 定义的目标顺序是原助手提问调用、与该调用配对的工具结果、认证用户的答复原文。原轮下一次请求消费这段历史一次，沿用原任务与预算。计划审阅和工具审批各自绑定原版本或命令，决定由对应能力消费。实现与实发核对见[交互方案](../optimization/completed/conversation-user-interactions.md)。

**历史原话去重回放。** LongDS Task 3 第 34 轮曾在用户消息之外重复发送 24,571 字节的带行号原话。该旧版的补丁引用和回放范围如下。[请求样本](../../.tmp/nyc3u-1120/c/sdk/2efc03d42dd442e5bfe5b4026af033b0.http.request.json)

定向验收对 Task 3 第 2 轮首请求和第 34 轮末次请求分别作一次离线布局对照。在已交付答复去重的基线上，核对消失的原话区、同步更新的稳定指令及逐字保留的 `user` 消息。复用第 5 轮实际跨轮目标补丁走现有解码及准入，核对第 4 轮来源仍可绑定。执行指令装配检查和适用静态检查。此验收覆盖确定性布局与引用契约。

两份布局对照均通过，第 34 轮保留 34 条用户原话。第 5 轮的三份实际目标补丁均绑定了第 4 轮来源。[离线验收结果](../../.tmp/nyc3-user-source-dedupe-20261120/report.json)

MCP 工具保留服务端的说明原文和 `inputSchema`，包括参数标题和嵌套说明。英文入口仅翻译本工程自有声明，执行约束仍按工具追加。[声明语言边界](../adr/0120-tool-declarations.md#td-4-外部工具原文)与动作解码共用同一份参数契约。可选字段可直接省略，校验错误仍通过现有动作反馈交给下一轮。[上游参数契约](../mcpDesign/README.md#524-沿用上游输入-schema)

MCP 工具结果在请求内展示一份正文。工具调用与结果按原顺序配对。[普通 MCP 回执投影](tool.md#普通-mcp-回执正文去重)

每个会话控制调用按本步封存的声明解码。Plan Mode 在本步上下文尾部提示规划约束。`exit_plan_mode` 的原生回执绑定本次送审版本，恢复时带原文与用户决定。所有同批调用结算后才向用户公开待审卡，实际派发按当前 `planning_safe` 约束。[方案与进度决定](../adr/0075-plan-mode-and-todo.md)

`todo_write` 的原生工具回执提供当前任务的清单版本和条目引用。压缩覆盖当版回执时，步骤上下文恢复清单、版本及全部成员状态。完整正文超过预算时，随同成员引用提供可读取的 Artifact 快照。首条 System Prompt 只包含通用规则，已绑定任务的 Todo 在恢复和结果轮接续。[本地工具参数](local-tools.md#5-conversation-直接声明的本地动作)

`tool_load_skill` 可执行时，Step Context 附加技能目录。完整正文按原调用 ID 在工具历史中接续，重复调用提醒随对应批次回执发送。[Skill 请求、回执与历史保留](skill.md)

**LOOP-BUDGET-3 移除主请求的预算数值和低余额提醒。** Netflix Task 2 第 2 轮首份实发请求的 `messages[31]` 以 `## Current step: runtime budget` 开头，依次包含额度、剩余秒数和技能目录。Conversation 主请求构造处移除预算数值和低余额提醒，系统指令删除对应说明。预算组件继续依据已提交用量、授权和原截止执行准入。已发生的动作拒绝仍按调用回传。[旧实发请求](../../.tmp/longds-openblas-one-20261125/personal/sdk/5eed166d148742f6abe40bd35b57134f.http.request.json) · [预算组件职责](../budge/README.md)

以封存的 Netflix Task 2 第 1 轮首步、第 2 轮首步及后一模型步各做一次真实阶段回放。通过现有主请求构造和 Provider 序列化核对开场和跨轮请求，预期仅删预算提示、修改对应 System Prompt，保留原用户消息、工具定义、原生配对与技能目录。以同一阶段关闭技能目录的对照核对空尾部不会生成消息，并核对旧 Journal 开关字段可以读取。完成该版本的提示、配置和适用静态检查后，使用第 2 轮首步完整候选请求发一次真实模型请求，保留原模型、工具和 32,768 输出上限，取得实际请求与返回后停止，不派发工具。此次验证覆盖请求契约，LongDS 得分及缓存收益待单独评测。

三份回放请求的工具定义、用户原话、原生历史及技能目录一致，每份少发送 317 字节。无计划接续且不提供技能目录的对照省略尾部消息，含旧开关的 Journal 首次读取成功。第 2 轮首步重建后的请求实发一次，MiniMax 返回 HTTP 200，实际请求与预期一致。验证止于该模型响应。[核对报告](../../.tmp/longds-no-budget-context-20261126/report.json) · [实发请求](../../.tmp/longds-no-budget-context-20261126/live/turn02-step1/sdk/bff85e753c154570b7a4bedeec90a440.http.request.json)

已注册工具和子 Agent 的候选定义在每次能力投影时消费当前入口主体和渠道的部署拒绝规则。模型输入只物化剩余候选。派发仍独立校验实际调用的策略与参数。[能力可见性契约](../mcpDesign/README.md#522-身份入口与能力可见性)

评测入口在首轮对话前上传本题原件，随用户请求提供 Artifact 引用。模型通过[现有附件访问入口](tool.md#会话附件)发现和读取原件。绑定共享卷时直接使用卷内的工作文件，额外只读输入为当前任务中的用户附件与通过[Skill 加载回执](skill.md#21-随包脚本)获得的脚本文件。[共享输入契约](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/python-data-analysis-tool.md#L116) · [评测原件准备](../evals/04-running-and-release.md#测试原件准备)

工作区的原模型调用由实际执行回执配对。每条回执证据同时包含状态和完整路径，供模型引用实际结果。审批事实与执行回执在后续快照保留。[工作区确认契约](../mcpDesign/README.md#523-工作区变更确认与接续)

### 1.1 普通工具额度耗尽后的收尾反馈

普通工具次数上限为 `0` 或已用尽时，若主决策仍可继续，Conversation 根据 Journal 的已提交用量，在请求末尾的 Step Context 追加 `conversation.context.tool_calls_exhausted`。该消息使用 `user` 角色，来源是 Runtime。它要求主模型依据已有结果直接作答，并指出尚无法核实的部分。恢复后重建请求使用届时的已提交用量。配置 `unlimited` 时，普通工具次数不触发这条反馈。[请求构造](../../src/personal_agent/plugins/core/agent_loop/decision_request.py) · [执行边界与验收](../budge/README.md#主决策与工具额度独立)

普通工具声明保留，以免耗尽状态本身改写工具表和首条 System Prompt 的通用指令。原有调用与回执继续按历史规则配对。技能目录和原件续读指引按本步可执行的工具生成。权限、目标阶段、执行控制和压缩仍可影响请求前缀。模型再次提议普通工具时，执行预算在派发前拦截并按原调用回传拒绝。[拦截反馈](runtime-feedback.md#4-工具与委托准入)

BrowseComp-Plus `773` 从 Web 入口提交题目，要求用 2014 至 2018 年的多次失踪报道核实人物。首轮第 1 步已完成两次检索。对原第 2 步的真实阶段按两次工具上限重建主请求，并用同一 MiniMax 模型实发一次。原请求和回放的 5 项 `tools` 及 `messages[0..4]` 逐项一致。回放只追加了 `messages[5]`。[原第 2 步请求](../../.tmp/browsecomp-plus-2026-11-26/personal-10m-773-r1/capture/773/personal/sdk/19ca3f0018fd42f3a2f36cecd4d57c15.http.request.json) · [收尾实发请求](../../.tmp/tool-call-exhausted-feedback/live/sdk/90d18119c70047bfb0d43d45895fe5d0.http.request.json)

| 消息索引与角色 | 来源与实发片段 |
| --- | --- |
| `0` · `system` | 首条 System Prompt，首个标题为 `## Goal and output`。 |
| `1` · `user` | 原题，以 `A child was reported missing several times between January 1, 2014, and December 31, 2018.` 开头。 |
| `2` · `assistant` | 上一步模型响应中的两次 `tool_browsecomp_search_50a85fe195656c3d` 调用。 |
| `3`、`4` · `tool` | 按各自 `tool_call_id` 配对的检索回执，均以 ``Tool `browsecomp.search` execution status is succeeded.`` 开头。 |
| `5` · `user` | 仅收尾回放中出现，由 Runtime 追加。实发原文见下。 |

```text
The ordinary tool-call limit for this turn has been reached. The tools are still listed, but you cannot call ordinary tools again this turn. Answer directly from the results already obtained and state what remains unverified.
```

原第 2 步继续提议检索。收尾回放直接返回 `answer`，说明无法核实多次报道是否指向同一人，已执行工具数仍为两次。现有证据覆盖该阶段的请求布局与收尾。原请求命中 2,304 / 8,145 个输入 token，独立回放命中 0 / 8,192 个。两次请求无同一热缓存条件下的对照，缓存收益尚未测量。[交付记录](../../.tmp/tool-call-exhausted-feedback/live/report.json)

## 2. 每轮接续顺序

模型缺少只能由用户提供的信息时，通过当次已声明的独立 `control_request_clarification` 提问。Runtime 记录工具调用、处置和实际发给用户的问题，用户按该问题引用作答后，原轮将答复交回主循环。模型能用现有材料或工具解决的缺口，继续执行相应动作。明确无法继续时，模型可单独调用 `control_report_turn_status` 报告限制或失败。

普通答复由模型直接输出完整 Markdown。运行时保存实际提交，核对待答澄清、计划审阅、工作区确认与后台结果等交接边界。绑定检索实验的轮次还须接受原业务的确定性交付检查。研究报告缺少所需实验凭据时，反馈随原提交进入下一步。[正式交付入口](../../src/personal_agent/application/conversation/research_delivery.py)

模型选择工具后，Runtime 按当步声明校验参数和权限。下一次请求同时保留助手调用、对应调用 ID 的工具回执及已发生的拒绝或失败。独占的 `control_restrict_execution` 接纳本轮的只读、先审阅或暂停要求。后续声明和实际派发按已接纳的限制收窄。

LongDS 的测试模式在步骤投影撤下会话本地流程控制和轮次状态报告。模型请求和动作解码使用同一份声明。可确认的结果及局限通过普通答复交付。[回答测试模式](../topics/runtime.md#回答测试模式)

### 2.1 会话 Goal 与系统续轮

启用 Goal 的 Web 宿主为顶层会话提供 `get_goal`、`create_goal` 和 `update_goal`。随工具贡献组装的首条 `system` 消息说明模型何时创建目标、推进当前工作或报告终态。关闭 Goal 的评测进程在能力装配时省去这三个工具和它们的专用指引。普通问答可以直接交付。CLI、飞书和子 Agent 按其入口装配普通工具。[会话工具](local-tools.md#5-conversation-直接声明的本地动作) · [Goal 装配契约](../adr/0066-session-goal.md#web-装配与评测选择)

用户通过 `/goal` 命令或顶层模型的工具调用管理同一目标。自动轮的目标版本和来源在入场时冻结。模型报告完成或阻塞后，下一步受限于收尾交付，Runtime 以 `system` 消息提供目标的终态。暂停、替换或用户接管使过期自动轮停止。
#### 同一对话中的任务切换

同一会话里的临时插问可以直接回答。会话历史由认证主体、会话和冻结前驱决定，目标只通过显式编辑或清除改变。下述 WiDS 数据来自已退役的任务路由实验，记录当时的算法、样本和限制。


WiDS 固定原始英文题面及官方材料归档，关闭独立意图分类，开启两类核验。正式入口从空会话连续执行前 21 轮一次，累计上限 40,000,000 tokens，沿用每轮 40 次主决策、3,600 秒时限。预算参考既有 LongDS 长轨迹的逐轮用量。前缀保留前 20 轮实际结果。切换点核对第 20 轮能耗要求、第 21 轮维护提议与已接纳新 Goal，以及第 21 轮主决策、代码和回答核验的实发输入。建筑约束、历史和摘要退出第 21 轮执行；用户结果与公开题面参考中的覆盖、分布及超标率另行对照。预算耗尽、技术停止和未到达分别报告。第 22 至 40 轮及跨任务综合不属于本次正式采集。继续、插问、恢复、错 ID、错版本及压缩作用域补充确定性回放，结论限于实际覆盖边界。

确定性回放使用 WiDS 第 20 至 22 轮原题及插问、恢复反事实，经过原补丁准入、文件 Journal 写入和重读、主循环请求组装。16 项检查通过，零模型调用。评审回放另覆盖旧稿排除、计划待确认的精确接续、澄清答复同次切换及过期核验摘要排除。真实运行的识别与交付另计。任务回放报告（`.tmp/wids-task-switch-20261113/replay-report.json`） · 评审回放（`.tmp/wids-task-switch-20261113/review-replay.py`）

首次正式运行 21/21 交付，277 次物理请求，21,853,269 tokens，未知用量 0，独立意图分类调用 0。第 20 轮 Goal v20 含 7 条持续约束。第 21 轮接纳 `start`，从 v0 创建独立 v1。切换后 49 份实发执行、代码及回答核验请求未带旧任务快照、原历史回执或摘要引用。Goal 模型在一次引文拒绝后，把旧任务的分数报告、四位小数和线性插值改写进新条目，并引用不含这些条件的第 21 轮原话。核验看到了旧入口原话及新候选，接受了该候选。PM2.5 核心指标与参考一致。结构隔离成立，语义隔离仍失败。正式采集（`.tmp/wids-task-switch-20261113/c/report.json`） · 实发审计（`.tmp/wids-task-switch-20261113/product-audit.json`）

定向修正只改变现有两次调用的证据判据。任务维护先决定归属，随后只从选中任务的适用原话建立补丁。新开和插问时，旧任务条目与原话只帮助区分任务；通用做法允许在执行中选择，转为新任务的要求须有本轮原话依据。目标核验先按关系核对候选中每个实质条件的证据，特别核对看似通用的精度、排序、方法和格式。对于新开与插问，未被本轮要求引用的旧规则及可选实现方法不得成为目标义务。首次失败的已封存两次实发输入和判决是复验起点。

复验从隔离复制的同一真实前 20 轮已结束 Journal、材料、模型配置及授权接入 Web。第 21 轮重跑一次并完整消费本次真实维护提议、核验、执行和答复。沿用 40 次决策及原任务剩余额度。通过需确认新条目不含三项未请求的义务、执行和核验仍隔离、核心数值与参考一致。该运行验证真实阶段，不改写原 21 轮轨迹或扩展为发布证据。

核验漏放另按固定输入检查。对首轮放行的同一真实候选，保留原实发请求中的用户原话、候选、模型、Schema 和其余参数，两组使用同一非流式传输。旧核验区块和新增证据判据各独立判定 10 次，覆盖全部三项缺证条件且明确要求移除其义务才记命中。候选须 10/10，且合法的新 Goal 不被这项判据误拒。单次无重试，固定 120 秒，模型及其传输原件各自记录。独立 Web 续接消费真实新候选，固定输入组只验证旧问题的识别和反馈。

复验第 21 轮 HTTP 200，首个补丁以 `start` 从 v0 创建 v1，Goal 核验通过。三项旧规则均未进入新 Goal。23 份切换后的实发请求没有旧 Goal、建筑条目、旧调用回执或摘要引用。实际程序得到 129,470 条观测、52 个州或辖区、405 个州县对及 4.72% 超标率，核心数值 12/12 与参考一致。生成的 Markdown 是分析汇总，逐行结果由程序在运行中构建。本次 25 次物理请求、418,681 tokens、未知用量 0、分类调用 0。复验采集（`.tmp/wids-task-switch-20261113/recheck/report.json`） · 复验审计（`.tmp/wids-task-switch-20261113/recheck-audit.json`）

固定输入旧判据 0/10 完整命中，新判据 9/10 完整命中。候选组另一次判定拦下了四位小数和线性插值，仍接受把分数呈现写成义务。两组共 88,314 tokens，零服务失败。此前单次诊断 4,522 tokens，三项均命中。定向真实接续通过，固定输入组未达 10/10 反馈要求。第 22 至 40 轮未运行，临时插问和恢复旧任务的覆盖来自确定性回放。固定输入报告（`.tmp/wids-task-switch-20261113/verification-cohort/report.json`） · 单次诊断（`.tmp/wids-task-switch-20261113/verifier-recheck-report.json`）

#### Goal 快照与待澄清事项

当前读目标工具返回当前会话的状态及版本，活动进程另报告激活状态。自动轮按冻结的目标来源接续，系统在收尾时读取终态。澄清由独立工具保存用户可见的问题，驱动等待新的用户输入。[会话 Goal 服务](../../src/personal_agent/application/conversation/session_goal.py)

旧版 LongDS Task 2 的第二轮曾恢复逐项 Goal 快照并重新核验。其压缩和澄清样本保留在原归档。旧版实发审计（`.tmp/goal-context-20261112/product-audit.json`） · 旧版恢复检查（`.tmp/goal-context-20261112/compression/recovery-report.json`） · 旧版澄清回放（`.tmp/goal-context-20261112/context-replay-report.json`）

### 2.2 结果失败后持续修复

业务交付检查若反馈缺少材料，主模型读取原提交、执行结果和具体缺口，随后补证或修订。已保存在 Journal 的候选正文若由原生助手交换完整承载，历史投影只显示一次。下列去重回放来自旧版核验流程。

Toolathlon `notion-hr` 第 16 至 17 次请求曾在工具历史前重复发送候选稿全文和 29 个已有引用。仅候选记录的 ID 和版本变化，命中量由 161,792 降到 128 个 token。以这两份封存请求核对去重后的原稿、引用、回执和反馈，以及原交换被覆盖时仍可恢复的候选。对相同阶段请求做 MiniMax 缓存对照，每臂先发前一请求再测后一请求。固定模型、工具、历史和参数，最多四次请求。独立比较仅用于验证请求布局和缓存，不代替完整用户任务。[前缀审计](../../.tmp/step-budget-20261116/remaining-prefix-cohort.json)

主循环已接入去重。两份真实阶段的投影保留了原提交、29 个引用和配对反馈。覆盖原交换的回放仍保留候选稿。四次 MiniMax 实发的输出上限均为 256，逐请求校验唯一布局差异为移除前置副本。第 17 次测量请求的命中率由 0.11% 升到 99.10%。[MiniMax 实发用量](../../.tmp/execution-input-dedupe-20261116/minimax-usage.json)

### 2.3 动作拒绝的重试上下文

原生调用在执行前被拒时，主模型依次收到原调用和配对的 Runtime 反馈。反馈说明哪个动作被拒、原因和当前可以采取的下一步。原调用已在同一交换提供时，反馈不再附一份相同参数。未形成可配对交换时，继续从原反馈恢复可用的提议。Journal 保留完整原调用与拒绝事实，投影不改变原始记录。

普通参数校验失败继续原生配对。Runtime 从当次 Schema 校验结果读取字段、实际结构和期望类型。字段要求数组且实际对象只有一个数组属性时，反馈指出该数组的位置，并说明如何直接提交数组。属性位置沿用原有字段名披露规则。反馈由当次参数生成，原调用仍提供完整参数供检查。依据与验收见[动作拒绝反馈设计](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/conversation-loop-boundaries.md#L601)。

全部被拒调用已在原生交换中、且修复说明已覆盖每个类型错误位置时，工具消息正文直接发送该说明。模型可以沿源路径把整个内层数组原样交给目标字段，再重新提交。诊断和原调用仍由 Journal 保留。未配对调用或修复说明不足的历史记录继续提供原诊断，避免因投影省略恢复所需信息。

外置结果的原生回执按本次工具声明提供读取或搜索指引。模型根据当前目标决定是否补读。相同抓取已有外置结果时，运行时在原调用位置报告重复调用未执行。[外置结果契约](tool.md#3-续读与跨轮保留) · [Runtime 拦截反馈](runtime-feedback.md#91-已修改)

历史快照用于恢复上下文。工作区变更按实际拒绝原因反馈，获准清单须经用户确认。目标工具的过期版本由会话 Goal 服务拒绝；模型可重新读取当前状态后决定是否继续。[Runtime 拦截反馈](runtime-feedback.md)

旧版目标和回答判决的短记录曾按真实判决身份投影。其历史验证范围保存在[旧版通过记录精简](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/completed/verification-context-goal-binding.md)。

## 3. 角色、历史与压缩边界

主驱动和本地子驱动按各自预设[独立绑定历史插件](../adr/0101-agent-context.md)，只读取本会话可见的任务历史。历史插件处理压力、裁剪、摘要和候选校验，窗口拒绝在请求错误阶段按原步骤绑定处理。冻结请求恢复优先。历史读取负责用户消息、原生工具交换和附加上下文，计量使用最终投影。[接入边界](../architecture/hooks.md#模型请求准备与历史压缩)

- 原生历史保留角色、调用身份和配对结果。Runtime 拒绝和业务完成反馈随原交换出现，后续实际修复按发生顺序接续。
- 会话模型切换按[模型选择 Spec](../optimization/completed/session-model-selection.md#6-模型-b-怎样读懂模型-a-的工具回执)在目标 Adapter 编码有效历史。来源身份满足原生条件时继续使用原生消息。可移植交换只携带可见正文、调用 ID、工具名、原始参数和按序配对的回执。配对缺项或目标协议无法表达时在 HTTP 前停止。拒绝原件只通过已记录的来源与已可见的拒绝反馈进入编码，历史压缩与可见性继续约束该投影。
- 主循环继承同一可见分支中的历轮实际过程；核对主体、会话、run、用户轮次和调用身份，不能仅凭重复的局部动作编号消耗或去重反馈。只读取当时已发生且当前可见的材料，不恢复越权内容或未来判决。
- 历史摘要消费已发生的用户输入或续轮指令、工具调用、原回执、修订及交付。Journal 和 Artifact 保存原件。当前续轮来源和权限从服务端提交的记录恢复，模型摘要不能修改这些事实。
- 单次超限回执的预览和窗口续读见[工具输出超限的处理](tool.md)。原生回执被历史压缩覆盖后，按下节投影原件定位。
- 摘要覆盖以 run 和模型决策范围绑定，跨轮同号反馈不互相消费。历史已交付回答可由有来源的摘要替代，用户原话保持原文；当前轮尾部交换及其反馈保留配对原件。卸载只改变模型投影，不改变执行、核验、授权或完成事实；原件通过现有读搜工具按需恢复。
- 原生历史与压缩直接读取 Journal 的主决策记录及其对应结果。`invocation_id` 定位该次调用，Turn 内的 `step_no` 提供历史顺序和摘要覆盖边界。[生命周期 Spec](../optimization/to_verify/conversation-loop-boundaries.md#320-sessionturn-与-step-生命周期)
- 在主请求组装完毕后，模型 Port 对最终 Provider 请求无网络计量。达压时按[工具回执裁剪规则](context-management.md#1-历史压缩)替换长结果，重测仍达压时摘要安全前缀，最多两次。摘要选区为当前轮保留约 16% 近期原生交互且至少最近两次决定。无可压缩前缀时，硬容量内可继续，硬容量外明确停止。摘要须缩小完整请求估算才激活，摘要原件保存失败时沿原失败路径处理。[完整交互压缩规格](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/analysis-goal-maintenance.md#L1354)

**LOOP-CTX-9 已交付答复只重放一次。** LongDS Task 3 第 34 轮的末次主请求同时发送了前 33 轮各自的原生答复和会话答复，增加 136,797 字节正文。DeepSeek Harness 固定版本每次结算将助手消息追加至会话，后续请求直接从会话投影读取该消息。本 Agent 在主请求组装时按来源 Turn 和 `SubmittedFinal` 绑定的 Step 确认原生普通答复。仅在该交换仍可见、无工具调用、会话槽和原生正文均等于已交付正文时，省略会话中的第二份正文并重定位后续历史。原生协议字段、同轮较早的候选及其反馈、已压缩的会话槽和没有成对原生交换的交付均按原可见性投影。Journal 与会话界面仍使用原记录。[LongDS 实发诊断](../../.tmp/nyc3-context-20261120/report.json) · [Harness 会话追加](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/core/agent-loop/src/agent.ts#L581-L588) · [Harness 请求组装](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/core/agent-loop/src/agent.ts#L734-L749)

定向验收使用同一次 Task 3 的第 2 轮首请求和第 34 轮末次请求，读取封存的 Journal 请求、源轮次与真实 HTTP 请求，每例执行一次。候选经正式模型适配器物化，要求请求仅删除已核对的 1 和 33 条会话答复，其他消息及工具配对逐项不变。用第 33 轮对应的已交付答复检查原生交换退出或会话槽正文变化时仍保留该槽。验收只覆盖确定性布局与来源保真，零新模型费用。

已接入主请求组装。离线回放中，第 2 轮首请求从 52 条消息降到 51 条，第 34 轮末次请求从 424 条降到 391 条。除已交付答复副本外，其他消息及请求字段逐项一致。两个边界对照均保留了当前会话槽。[回放结果](../../.tmp/nyc3-delivered-answer-dedupe-20261120/report.json)

### 3.1 压缩后如何定位工具原件

覆盖计划工具交换的摘要同时记录仍未完成的事项、当时进度和下一步。摘要是历史工作视图。主循环以同一任务当前版本的原生回执或 Step Context 的 Journal 恢复信息为准。

旧工具回执被工作摘要覆盖后，主模型仍需要知道从哪里找回某轮的完整结果。Runtime 在每次组装主请求时，从压缩检查点覆盖范围内被移出请求的可见回执和原调用重建定位。首次压缩与后续压缩沿用同一构造路径。Journal 保存调用和回执，Artifact 保存结果原文及历史快照。定位取决于本步可执行的读搜工具，包括普通工具的次数额度。

每条定位用一行说明运行、决策轮次、来源工具、调用 ID、会话文件路径和本次可用的读取工具。简短的原调用参数另起一行保留原样，供辨认来源。参数超长时按调用身份到历史快照查找。

已外置的回执直接指向原件文件。逐条快照定位适用于读搜工具以外的成功内联回执，由 Runtime 从已校验的快照中取得起始行和列。只开放搜索时，Runtime 在能唯一匹配回执开头时提供搜索关键词。定位区也提供整份快照入口，可按运行 ID 和决策轮次查阅。快照回执的 `payload` 保存当时的工具结果，供恢复历史上下文。[原件定位投影](../../src/personal_agent/application/conversation/history_compaction.py) · [快照坐标](../../src/personal_agent/application/conversation/history_compaction_source.py)

已有适用检查点且至少存在一条可用读取路径时，Runtime 在原生交换前提供“已压缩工具结果的原件定位”。回执引用的 Bash、写文件或检索实验产物也用对应回执的调用定位恢复。当前运行仅覆盖部分历史且仍有保留交换时，工作摘要紧接在首个保留交换之前。近期原生调用和回执保持配对。定位区块只列当前任务允许读取或搜索的文件，旧回执正文随被覆盖交换退出。

### 3.2 模型可见说明与原始数据

主请求说明调用限制和当前轮次状态。计划按步骤列出工作描述与状态，保留可用于修订的步骤 ID。工具参数 Schema、执行权限和预算门禁继续消费原 typed 契约。工具结果和产物路径随原生回执接续。无法与原生调用配对但仍可见的反馈、结果或当前候选答复，作为独立的 Runtime 消息在当前运行的原生交换后提供。已授权来源的原文和可操作引用按原值交给模型。

原件定位按运行和决策逐项列出原调用、可用工具和文件路径。读取建议从本步可执行的读搜工具与已提交的可用来源生成。工作摘要只说明覆盖范围，恢复指引由原件定位区提供。两个消费者读取同一压缩检查点，Journal、快照内容与执行许可仍由原责任主体维护。

摘要模型接收上一摘要、本轮输入的原角色与内容、交付状态及新增覆盖的交互。Todo 提供已接纳的事项及状态，精确引用由步骤尾部按任务恢复。持久快照保留原生调用与执行事实。工具产生的会话目标变更随其调用和回执保存。[摘要源](../../src/personal_agent/application/conversation/history_compaction_source.py)

### 3.3 移除主请求的前置执行输入

**LOOP-CTX-10。** 主请求移除前置「执行输入」和独立附件清单。Conversation 从 Journal 的现有回执和可见资源派生产物路径，由原生工具历史或压缩后的原件定位提供。附件引用由对应用户轮次拥有，Bash 在现有权限和执行授权下物化文件。

Netflix Task 2 的 2 GiB 正式轨迹在第 1 轮末次请求与第 2 轮首请求之间移动了同一条附件清单。36 条相同的历史消息因此偏离缓存前缀，服务方报告的命中量从 24,320 降到 128。对齐 Harness 在 LongDS 通过工作区发现任务文件的方式，直接删除 Conversation 的清单物化和中英文外层模板。保留原生工具回执中的文件引用及共享卷、只读附件挂载和访问判断。[原第 1 轮末次请求](../../.tmp/longds-persistent-bash-pair-2g-20261125/personal/sdk/42cc0e891aa041b1bfc8aece331539bc.http.request.json) · [原第 2 轮首请求](../../.tmp/longds-persistent-bash-pair-2g-20261125/personal/sdk/bc93faa82a984f5fa9014ac36828ce33.http.request.json) · [Harness LongDS 装配](../../evals/longDS/run_longds_harness.py)

定向验收只跑 Netflix Task 2 连续前两轮一次。从空会话沿正式 Web 入口提交原题，使用原 2 GiB 镜像、MiniMax、持久 Bash、`longds-bench` 和关闭 Goal 的配置。核对两轮实际请求不发送独立清单、跨轮继续保留原生历史、模型能读取 CSV 并交付两轮回答。记录相邻请求的缓存命中和未命中量，评分沿用正式评测入口。结果限于上述场景，关闭 Bash 的上传会话失去由主请求自动提供的文本路径。

定向复测交付两轮，16 次模型请求均无附件清单，Bash 成功读取原 CSV。第 2 轮首请求保留第 1 轮末次请求的前 28 条消息，直到原预算尾部才分叉。该次请求的缓存未命中由旧轨迹的 27,673 降到 1,320 token。两次轨迹均为第 1 轮通过、第 2 轮未通过。[模型请求核对](../../.tmp/longds-attachment-removal-20261125/cache-audit.json) · [复测报告](../../.tmp/longds-attachment-removal-20261125/personal-retry/report.json) · [评分](../../.tmp/longds-attachment-removal-20261125/score/graded/report.json)

依据是 Toolathlon `gdp-cr5-analysis` 第 12 至 13 次请求。Python 回执已携带产物引用，同一批产物又被追加在工具历史前的第三条消息，缓存命中从 82.53% 降至 0.16%。实现前用这对归档请求确认旧区块可复现。实施后用同一原题、模型、正式 HTTP 入口、预算和原评分器复验，单例沿用 1,200 秒会话等待。GDP 请求核对无旧区块、Python 原生配对及文件路径、适用时的压缩恢复，产品结果要求表格 100/100 并返回正式答复。用 `ppt-analysis` 核对两份上传附件在首请求可见且后续工具交换不改写附件说明，产品结果以上游对 `NOTE.md` 的校验和正式答复为准。每例执行一次，拒绝反馈按实际出现的请求核对，未触发的边界单列。缓存用量按服务方回包记录。

`ppt-analysis` 的 `NOTE.md` 通过评分，运行返回正式答复。22 次已归档主请求的用户附件说明一致，均提供 `Compile.pptx` 和 `HW.pdf` 的读取路径，旧区块出现 0 次。[运行报告](../../.tmp/execution-input-removal-20261116/ppt/ppt-analysis/personal/report.json) · [请求审计](../../.tmp/execution-input-removal-20261116/ppt/request-audit.json)

用 GDP 旧轨迹在压缩检查点激活后的真实输入回放，已覆盖的 4 次 Python 工具交换均退出原生历史，16 条产物路径进入原件定位。[压缩阶段回放](../../.tmp/execution-input-removal-20261116/compaction-audit.json)

`gdp-cr5-analysis` 的 25 次已返回主请求均没有旧区块，22 次保留了带文件路径的 Python 回执，6 次包含压缩原件定位。主请求的输入 token 加权缓存命中为 83.49%，原归档为 66.91%。本次压缩后首个主请求命中 0.09%，下一次回到 89.61%。两次完整任务是独立轨迹。整例在 1,200 秒上限内未填入结果表，也未返回正式答复，上游评分 0/100。两场正式复验使用启动时封存的 `v47-native-results` 请求构造，后续工作清单调整的完整运行证据另计。[运行报告](../../.tmp/execution-input-removal-20261116/gdp/gdp-cr5-analysis/personal/report.json) · [评分](../../.tmp/execution-input-removal-20261116/gdp/gdp-cr5-analysis/personal/grader.log) · [请求审计](../../.tmp/execution-input-removal-20261116/gdp/request-audit.json)

正式验证使用固定版本 Toolathlon `detect-revised-terms` 的原题和原评分器，从隔离的正式 Web 入口跑 1 次。沿用 2,000,000 token、36 次主决策、64 次工具调用及 600 秒 HTTP 等待。运行级前置读写隔离、用户交付和上游评分分别记录。该样本按既有场景关闭两类核验，核验输入另用已封存轨迹离线回放。

离线已核对 5 个主请求、2 个压缩输入和 9 个 PDF 原文预览。两次压缩的快照摘要校验值保持一致，原件定位只列当前可用的读搜工具。目标维护在 20 个封存用户轮次中按中英文检查，24 个目标核验阶段及目标遵循的实际历史也已回放。主请求与压缩回放（`.tmp/readable-context-20261110/offline-report.json`） · PDF 原文回放（`.tmp/readable-context-20261110/pdf-preview-replay.json`） · 目标核验（`.tmp/readable-context-20261110/goal-verification.json`） · 目标遵循核验（`.tmp/readable-context-20261110/goal-compliance.json`）

正式运行结果。首轮在 7 次主决策、8 次工具调用后因同类整数参数错误停止，未生成 CSV。按[拒绝反馈修正](runtime-feedback.md)进行一次有界重跑后，类型错误未复现。第二轮完成 27 次主决策、60 次工具调用及 5 次真实压缩，16 次主请求带原件定位。两轮前置读写隔离均通过，原件保持一致。第二轮在 2,069,222 个已提交 token 时达到预算终态，未生成 `revised_terms.csv`，上游评分失败。请求格式及压缩接续单列通过，整例交付未通过。首轮报告（`.tmp/readable-context-20261110/target/report.json`） · 重跑报告（`.tmp/readable-context-20261110/retry/report.json`） · 重跑请求审计（`.tmp/readable-context-20261110/retry-live-audit.json`）

## 4. 快速检索与维护位置

| 查找内容 | 现有入口与直接责任 |
| --- | --- |
| 事实来源与任务分支 | [Conversation Journal](../../src/personal_agent/plugins/core/session_data/journal.py)、[历史身份](../../src/personal_agent/application/conversation/history_models.py)：定位原始交互、决定、观察、目标与判决，不另建可写历史 |
| 主请求、提交与业务验收 | [主循环](../../src/personal_agent/plugins/core/agent_loop/turn_loop.py)推进模型决策、工具批次和交付。[步骤准备器](../../src/personal_agent/plugins/core/agent_loop/requests.py)仅在新步骤读取待注入内容。重试恢复冻结请求。服务方拒绝超窗时最多替换一次历史，保留原模型和工具声明。[步骤提交](../../src/personal_agent/plugins/core/agent_loop/step_settlement.py)合并本步事实。 |
| 会话 Goal 状态和回执 | [会话 Goal 服务](../../src/personal_agent/application/conversation/session_goal.py)保存目标， [本地工具](../../src/personal_agent/application/conversation/session_goal_tools.py)绑定原主模型调用和来源。 |
| 多轮原生调用、结果和反馈顺序 | [历史投影](../../src/personal_agent/application/conversation/model_history.py)配对工具回执并定位原请求中的位置。 |
| 可见输入和最终发送消息 | [输入物化](../../src/personal_agent/application/conversation/context_materialization.py)、[模型契约](../../src/personal_agent/capabilities/contracts/model.py)、[服务方适配](../../src/personal_agent/plugins/llm/llm/infra/sdk.py)：核对选材、模型历史交换及最终角色和顺序 |
| 主循环压缩后的原件定位 | [历史插件](../../src/personal_agent/application/conversation/history_compaction.py)关联回执与原件，将已渲染的定位交给历史读取接口。[主请求](../../src/personal_agent/plugins/core/agent_loop/decision_request.py)追加该接口返回的上下文，[服务方适配](../../src/personal_agent/plugins/llm/llm/infra/sdk.py)按角色和顺序发送。 |
| 业务结果检查 | [检索实验交付](../../src/personal_agent/application/conversation/research_delivery.py)负责绑定报告与实验凭据。 |
| 稳定职责、工具说明和动态反馈 | [系统插件](../../src/personal_agent/plugins/core/system_prompt/instructions.py)与[工具插件](../../src/personal_agent/plugins/core/tools/requests.py)提供单套英文指令。[会话 Goal 消息](../../src/personal_agent/application/conversation/session_goal_tools.py)和[轮次指令](../../src/personal_agent/application/conversation/goal_rounds.py)由对应业务代码提供。 |

修改上下文模式时，先用[模型上下文管理 skill](../../.agents/skills/manage-model-context/SKILL.md)更新本页的顺序、分支条件、来源与状态，再同步受影响的唯一生产设计、实现和引用。新增其他模型任务时，在[目录索引](README.md)增加独立正文，不把其上下文混入本页。

## 5. 实现对照与验收状态

2026 年 12 月 2 日，Web 新会话收到“请只回答一行：16 加 7 等于多少？”并返回 `23`。首个出站请求的 `messages[1]` 是用户原话，`tools` 同时声明文件工具、三个 Goal 工具和会话控制。该轮记录 1 次主模型调用、0 次工具调用，`get_goal` 查询仍为空。[首个实发请求](../../.tmp/session-goal-20261202/web-01/sdk/33bde8902f47493daf2c195cd8fb3af8.http.request.json) · [会话结果与用量](../../.tmp/session-goal-20261202/web-01/report.json)

内联回执定位的基线来自 Toolathlon `detect-revised-terms` 真实重试归档。第 11 轮请求仍携带 `case2.pdf`、`case5.pdf` 第 1–2 页的原生 MCP 回执。第 12 轮首次压缩后，这两条未单独外置的回执仍完整保存在快照中，实际请求只给出整份快照入口，模型随后重新调用 MCP 读取两份 PDF。该轨迹用于验收回执的确定性恢复契约，不能据此将整例失败归因于单一环节。

本项验收回放同一归档的压缩前、第 12 轮和再次压缩后的主请求。压缩前保留原生配对，压缩后逐条显示文件、页码和可执行位置，并用正式读取能力从所示位置恢复与 Journal 一致的回执。外置回执仍直接定位原件，读搜未声明时省略对应位置，尾部配对仍保留。

三份真实请求归档已完成离线回放。第 12 轮两条回执分别从快照的第 1 行第 22,587 列和第 45,933 列读取，第 27 轮指向再次压缩后的快照。两轮均使用一个正式读取窗口恢复各自的完整回执。只开放搜索时，真实搜索命中回执开头。未开放快照资源时省略其位置，合法外置路径仍可用。同阶段关闭压缩的对照中，Provider 请求容量估算分别从 802,072 降至 341,062、从 2,521,639 降至 528,031。这些是本地估算值。回放保留实际工具声明并经过主请求组装、Provider 序列化和归档读取，未重新调用模型或运行整例。

真实整例重跑一次，使用 MiniMax-M3.1-Flash，沿用原题、grader、材料、MCP 映射及 2,000,000 token、36 轮、64 次工具调用上限。PDF 和只读检查通过。第 10 轮将 `case4.pdf` 的页码 `start_page`、`end_page` 传成字符串，Runtime 在调用 MCP 前拒绝。第 11 轮的实际请求包含相应的整数示例，模型仍原样重试，Runtime 停止交互。共完成 11 轮决策、12 次工具调用，已知用量 244,739 token。未触发历史压缩，也未生成 `revised_terms.csv`，官方 grader 判失败。本次整例验证未到达内联回执恢复，不能用于衡量恢复路径对重复读取的影响。运行与对照审计见 `.tmp/tool-inline-history-locators-20261110/`。

压缩后的原件定位已接入主循环。Toolathlon `detect-revised-terms` 真实归档的第 17 轮回放仍显示原生回执，第 18 轮和第 27 轮回放均显示第 3 轮读取 `case1.pdf` 第 1–4 页的原件定位。用定位中的 ID 通过现行读工具分两个窗口取回完整结果，与归档原文逐行一致。关闭读搜路由的回放中，主请求省略定位区块。这组验证覆盖请求投影及归档读取，使用新逻辑的模型选择与整例交付尚待实跑验证。[验收与回放记录](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/analysis-goal-maintenance.md#L1354)

本页保留的 WiDS、LongDS 和 Toolathlon 结果各自对应原运行版本。可选会话 Goal 的验证口径和新运行证据由[替换方案](../optimization/to_verify/analysis-goal-maintenance.md#同一会话的可选长任务-goal)维护。
