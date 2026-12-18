# ADR 0078　本地 Agent Team 共享任务板

2026-12-09。适用于启用本地子会话和 Agent Team 工具组的 Conversation。

## 2026-12-15 插件边界

AT-1　SwarmBench 的负责人和成员需要列举、等待和发消息，CooperBench 的协作还需要共享任务。拆分前，`orchestration/delegation.py` 在启用本地成员和 `agent_teams` 组时同时构造 `SqliteTeamTasks`、`team_definitions` 和子会话，即使通信预设根本不允许任务工具也会打开数据库。仅过滤工具名无法消除存储依赖。

采用 DeepSeek Harness `5cbf6b8d614020bb10f4c1343b0f26c61a40767f` 的[服务](../../evals/agents/deepseek-harness/packages/team/agent-team/src/index.ts)、[任务工具](../../evals/agents/deepseek-harness/packages/team/tool-agent-team/src/index.ts)与[子会话控制](../../evals/agents/deepseek-harness/packages/subagent/tool-subagent-control/src/index.ts)分工。沿用本地的作用域、事务和回执协议。

| 插件 | 责任和消费者 |
| --- | --- |
| `delegation` | 提供子会话生命周期、成员身份、派工和续谈。 |
| `agent-communication` | 选择成员发现、等待和同伴消息能力。与委派一起即可执行 SwarmBench 的通信预设。 |
| `agent-team` | 部署提供共享板服务。服务按当前成员定位根会话，负责读写、改派检查和提交前复核。存储仍由 SQLite 适配器实现。 |
| `tool-agent-team` | 预设选择四个任务工具。按实际可见动作决定是否给出完整协作指引。 |

AT-2　部署安装服务只提供依赖。根预设显式选择任务工具才向该团队开放任务板，具名子预设还须自行选择工具并通过白名单。继承成员沿用根预设。多个根共用成员预设时按本次父任务复核。默认部署包含四者。旧预设和会话绑定不迁移。拆分不增加可写状态，不自动广播任务文本，不改变模型对分工、认领或交付的决定权。

先前把成员查询与派工放入同一插件的本地对照中，四项任务声明移到了派工控制之后。将成员查询和等待独立装配，默认顺序沿用成员工具、任务工具、派工控制。工具归属由各插件贡献保留，提示按本步可见动作选择。

AT-3　拆分须保持父子模型声明和指引，通信预设不得打开任务数据库。若出现越权、回放不符或任务板缺失，撤回对应装配并复查。

### 2026-12-15 验证范围

基线为 `e48b149a` 加当时的[工作树快照](../../.tmp/team-split-1215/before/personal_agent/)。下表覆盖插件拆分。子会话筛选工具时对父轮的重复读取，后来由 [ADR 0092](0092-child-tool-access.md) 单独处理。

| 离线检查 | 结果 |
| --- | --- |
| [仅委派](../../.tmp/team-split-1215/plain-controls.log)和[通信预设](../../.tmp/team-split-1215/swarm-validated.log) | 用既有付款查询输入、SwarmBench 角色与本地 MCP 回放。仅委派时负责人可发起和等待，成员执行查询。通信预设父子首轮工具和系统提示与基线一致，任务数据库由一份减至零份。 |
| [共享成员预设](../../.tmp/team-split-1215/comparison.json) | 两个主预设复用同一具名成员。通信组父子各见零个任务工具，任务板组父子各见四个。 |
| [双成员盘点](../../.tmp/team-split-1215/board-validated.log) | 按历史协作顺序重放原模型动作并映射本次成员地址。负责人 13 次、两名成员各 8 次请求的工具声明和首条系统消息均与拆分前一致。两项任务分别由不同成员完成，三条消息进入对应轮次。回放固定了汇报和关闭的相对时序，不能推断模型在任意调度下的表现。 |
| [工具回执](../../.tmp/team-split-1215/replay.json)和[事务回放](../../.tmp/team-split-1215/offline-report.json) | 22 次任务操作与历史结果一致。9 项存储检查通过，覆盖并发认领、依赖、越权、幂等、重开和主体隔离。 |

真实 Web 盘点在 MiniMax 和 MiMo 上均于首次模型请求收到 HTTP 401。以上只验证装配、模型输入投影与执行边界，不计为新的 Product E2E 或公开数据集成绩。

## 场景与决策

CooperBench 的两个成员分别实现功能，集成者需要等两项完成并取得各自的交接说明。原有 `start_agent`、`send_to_agent` 和 `await_results` 支持执行、追问和取得回执。其输入和输出缺少共享任务、依赖与认领版本。每个成员各写一份 Todo 会产生多个可修改的任务状态。

沿用 DeepSeek Harness 固定版本 `da0d984` 的[任务板状态转换](../../evals/agents/deepseek-harness/packages/team/agent-team/src/task-board.ts)。模型决定拆分、依赖、成员和交付。任务板拥有任务状态、依赖、责任人和修订号。SQLite 在同一事务中验证条件、提交新版本并记录原动作回执。重放相同动作返回原回执。成员看到的可认领状态和写入范围重叠提示由当前任务推导。文件写权限仍由已有工作区授权决定。

同一认证主体的同一根会话拥有一块板，用户后续轮次可以继续查阅和拆分任务。该会话内获准参与团队的本地成员可以看到整块板，包括之前轮次的交接文字。工具从当前执行作用域取得负责人或带有效租约的本地子会话身份。改派、续谈和资源授权沿用原父任务的委派边界。负责人可在前置项完成后唤醒成员，成员可以给同一父任务下无专属输出路径的其他本地成员发送文本交接。更新任务板本身只改变协作事实。

本地委派还须启用 `deferred_work.local_agents`。工具组与角色白名单只能在已装配的能力内收窄范围。[部署配置](../env.md) · [角色示例](../context/local-tools.md#本地子会话工具预设)

## 运行中的协作消息

2026-12-10。CooperBench 双倍预算 Pillow 290 的 [1-3 轨迹](../../.tmp/cb50-1253/10/personal/pillow_task/290/1-3/team.json)中，复核员在依赖解除前查板 14 次。负责人请求它停止轮询时，原激活还占有 80 万 token 额度，追加一轮又需预留 80 万，超出 320 万上限。即使提高上限，串行激活也会把提醒排在当前工作之后。该证据只支持纠正投递时机与预算归属，其他题的功能错误需分别验证。

沿用 DeepSeek Harness `da0d984` 的[运行中投递和空闲唤醒](../../evals/agents/deepseek-harness/packages/subagent/subagent/src/manager.ts)、[等待来信](../../evals/agents/deepseek-harness/packages/subagent/tool-subagent-control/src/wait-agent.ts)和[团队分工提示](../../evals/agents/deepseek-harness/packages/team/tool-agent-team/src/index.ts)。本地成员通过 `list_agents` 确认自己、负责人和同一父任务下的本地成员。模型选择并行边界和复核人，依赖解除后显式通知。任务板只记录协作状态。

- 同队纯文本通过 `send_to_agent` 发往对方当前轮次。消息随下一次模型请求领取，保留发送者身份，按执行材料处理。运行中投递仅计工具调用，普通终答不能越过已排队消息。成员可向负责人回报，来信唤醒负责人的 `await_results`。成员用 `wait_agent` 有界等待下一步输入，超时由模型重新决策。等待不持有数据库事务。
- 空闲子会话的后续任务和负责人追加资源授权仍按[激活规则](0100-child-activation.md)检查共享预算与并发名额。禁止自发、越界、向关闭成员发送，以及同级成员授予资源或向专属写入者发消息。沿用委派账本识别激活，沿用会话收件箱登记和去重，消息不创建第二份执行状态。新契约直接启用，不迁移历史记录。
- 若消息串队、重复领取或改变既有授权，停用相应通信能力并撤回改动。

## 等待下一步输入

2026-12-10。CooperBench [第 18 题负责人轨迹](../../.tmp/cb2r1210/18/pallets_click_task/2956/4-5/turn_5c26c26bc2c6d361a8511c2e.trace.json)中，负责人第 13 步发起 600 秒等待。两个成员的成功与失败回执已进入原父任务，负责人仍在 19:02:29 收到超时，第 14 步才读取两份结果。原等待只查询团队文本，缩短超时仍会漏掉已经提交的回执。

DeepSeek Harness 在[同题 SDK 轨迹](../../.tmp/cb50-1253/18/deepseek/pallets_click_task/2956/4-5/sdk.jsonl)第 664、669、671 行记录了完整链路。负责人在第 30 步等待 600 秒，1,505 毫秒后收到 `subagent-settled`，再过 1 毫秒返回 `timedOut=false`。第 31 步领取通知。第 345、349、350 行还记录了先收到通知再等待的情况，工具在 7 毫秒内返回。

采用 DeepSeek Harness `da0d984` 的[完成通知](../../evals/agents/deepseek-harness/packages/subagent/subagent/src/manager.ts)与[先订阅再检查](../../evals/agents/deepseek-harness/packages/subagent/tool-subagent-control/src/wait-agent.ts)。`wait_agent` 等待本轮下一步可领取的团队来信、后台完成通知或用户补充。已在收件箱的输入立即唤醒，成功和失败回执均可唤醒。会话日志负责从已有账本判断可见性，提交后只发唤醒信号。等待工具不消费内容，不改变任务或预算。下次请求沿用原领取事务。其他轮次、已领取或迟到的回执均不能唤醒本轮。指定工作引用的等待继续使用 `await_results`。

若出现越权、吞掉回执或无新输入时持续误唤醒，撤回等待改动。原题功能分由官方评分器独立判断。

## 验收

2026-12-10 的[第 18 题阶段回放](../../.tmp/wake1210/replay-e9b40d/verified.json)使用负责人第 13 步的真实会话修订和第 14 步领取的两份回执。成功和失败回执分别在提交后约 87、90 毫秒唤醒等待。已到达的输入仍可读取，用户补充与团队消息同样能唤醒。已领取的回执没有再次唤醒，父级回执未唤醒子级，跨会话读取被拒绝。以上延迟只反映本次本地回放。

[正式 Web 盘点验证](../../.tmp/wake1210/web-c9dfa6b/verified.json)中，负责人启动一名成员后等待 120 秒上限。成员只提交终答，没有发团队消息。负责人收到 `timed_out=false`，第 3 步实发请求包含完成回执，最终交付账面 107 件、盘亏 3 件。

2026-12-10 的[双人盘点](../../.tmp/team-delivery-20261210/34b8f729/report.json)从 Web 进入，使用 MiniMax-M3.1-Flash。两名成员各执行一次，复核员一次等待后在第 3 步收到交接，负责人在第 8、9 步分别收到两名成员的消息。三条消息只计工具调用。两项任务完成，最终回答账面 107 件、实盘 104 件、盘亏 3 件。[实发审计](../../.tmp/team-delivery-20261210/34b8f729/wire-audit.json)核对了 29 份请求的摘要、协作提示和消息首次出现位置。

[原题阶段回放](../../.tmp/team-delivery-20261210/offline-b95070/report.json)在隔离副本恢复根轮修订 203 和当时的三笔预留。使用原始停止轮询消息，投递前后计费与预留合计均为 2,771,950 token，旧路径需 3,571,950，超出 3,200,000 的上限。重复投递只保留一条，变更正文或收件人被拒绝。另以实际成员和会话修订复核跨任务、自发、关闭后拒绝及普通终答前到信。回放只覆盖上述边界，未重评该题。

等待修复后的[第 18 题正式复跑](../../.tmp/cb2w1210/18/pallets_click_task/2956/4-5/team.json)只调用了两次 `await_results`，未调用 `wait_agent`。功能成绩与试次选择见 [CooperBench 汇总](../problems/CooperBench/README.md#阻塞用例复跑)。该题的这次运行无法验证等待分支。

若任务板授权或状态隔离失效，应停用该能力并复核任务板与成员绑定。

2026-12-09 的中文盘点样本中，两名本地成员分别认领、写下结论并完成任务。盘点员通过现有消息工具唤醒复核员。根会话交付账面 107 件、实盘 104 件、盘亏 3 件，后续轮次读回两项完成记录，另一根会话读到空板。最终工具实现对该次运行的 22 条任务板调用逐条回放，结果与原回执相同。另一次盘点运行的阶段回放覆盖并发互斥、旧修订、环、越权更新和重复提交。[产品结果](../../.tmp/personal-team-native-20261209/6806b2ba/report.json) · [协作轨迹](../../.tmp/personal-team-native-20261209/6806b2ba/team-trace.json) · [事务回放](../../.tmp/personal-team-native-20261209/2f93ccd5/offline-report.json)
