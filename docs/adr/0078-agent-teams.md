# ADR 0078　本地 Agent Team 共享任务板

**有依赖、认领和交接的协作需要共享任务板。** 独立派工使用 `delegation`。成员需要互相发现和发消息时增加 `agent-communication`。任务板由 `agent-team` 提供服务，`tool-agent-team` 向获准的预设提供操作。

> 〔数字〕对应文末的[本地归档](#本地归档)，需在保存该次运行记录的环境中查阅。

[任务归属与授权](#场景与决策) · [成员通信](#运行中的协作消息) · [等待与唤醒](#等待下一步输入) · [CooperBench 结果](../problems/CooperBench/README.md)

## 2026-12-23 插件边界

SwarmBench 只需成员发现、等待和消息投递，CooperBench 还需要任务依赖和认领记录。通信预设无需创建任务数据库。任务板的 SQLite 事务负责协作状态，[默认会话后端](0118-session-transactions.md)用 JSONL 保存会话提交，两者的职责不同。

### 依据与决定

改前工作树基于 `1b38372e`。在 `src/personal_agent` 下查 `rg "team_plugin|team_tools_plugin|delegation_plugin|communication_plugin" plugins/catalog.py`，四个注册名仅对应三个模块，其中两个目录与注册名不符。查 `rg "messaging.require_member|tool_subagent_control.members|tool_subagent.guidance" plugins/subagent/agent_team`，任务板插件为校验改派依赖消息对象，为绑定工具和提示直接依赖两个其他工具插件。仅改目录仍会保留这三处依赖。源码坐标见[代码地图](../architecture/code-map.md#团队插件)。

对照本地 DeepSeek Harness `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。下表列出本次采用的边界与本地约束。

| 需求 | DSH 生产路径 | 本工程的契约和防护 |
| --- | --- | --- |
| AT-1　按插件名找到唯一入口 | [基础组合](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L385)分开挂载子会话、团队服务和[任务工具](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/team/tool-agent-team/src/index.ts#L120)。工具根据根会话选择可见性 | [部署清单](../../src/personal_agent/plugins/catalog.py)按插件名定位同名目录和 `plugin.py`。委派负责启动、续发和关闭，通信插件给委派提供同伴通道。两个 Team 插件分别发布部署服务和预设贡献。删除合并入口及旧导入。分层检查核对注册值与入口的对应关系 |
| AT-2　成员发现和改派共用一条授权链 | [TeamService](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/team/agent-team/src/index.ts#L128)从调用者定位根会话，[改派](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/team/agent-team/src/task-board.ts#L235)读取子会话目录。工具把请求交给服务 | `subagent` 提供 `MemberDirectory`。根身份来自父任务绑定，子身份来自当前租约。通信与改派共用可见成员查询。任务工具只向 `TeamService` 提交调用上下文与参数。服务自行解析身份，提交前复核，成员失效或目标不可达则拒绝。任务板不持有收件箱，也不维护名册 |
| AT-3　任务服务独立于工具与存储实现 | [任务板](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/team/agent-team/src/task-board.ts#L124)检查修订和状态，[日志](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/team/agent-team/src/journal.ts#L45)按根会话串行追加，[视图](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/team/agent-team/src/task-view.ts#L36)计算就绪与冲突 | `agent-team` 包内区分请求、快照、视图和日志端口。存储适配器只在装配时注入。保留本地跨进程 SQLite 事务、主体隔离和动作回执，每次操作关闭连接。旧模块直接删除，无兼容入口或数据迁移 |

**预设与协作。** 宿主安装服务，根预设选择 `tool-agent-team` 且开放 `agent_teams` 工具组才可使用任务板。具名成员还要满足自身预设和白名单。不同主预设共用一个成员时，按本次父任务复核。委派、通信和任务板共用已有工具声明与授权机制。任务工具贡献按动作选择的提示，协作提示与任务参数保持不变。模型决定分工、认领和交付。更新任务不会投递消息或启动成员。

**整体复审。** 把所有委派逻辑归入 Team 会让只需通信的部署引入任务存储。只按子预设授权会让共享成员把任务板带入未授权的父任务。保留双侧授权、按当前执行身份读取成员和提交时复核。采用本地固定预设和父任务约束，不引入 DSH 的会话开关或跨层级寻址。该选择只评价内部依赖、可定位性与行为保持。

### 验收与退出

每组各跑一次，无模型调用。AT-1 用 `scripts/check_layers.py` 和前述搜索核对四个独立入口、旧路径和反向依赖。AT-2、AT-3 通过 预设装配对照〔1〕 比较仅委派、通信、任务板和共享成员共 10 组父子视图。协作工具顺序、参数、描述、绑定、治理、提示和开库情况须与基线〔2〕一致。通信单独部署不打开任务库。按文末两次盘点的实际输入回放 22 条回执及 9 项事务检查。若授权、回执或视图有未解释差异，停止采用对应改动，核对责任边界后再验证。此处不主张新产品行为或模型收益。

### 2026-12-23 实施和验证

AT-1　四个注册名已分别绑定四个同名包的 `PLUGIN`。任务板代码对委派工具、通信工具及消息服务的直接依赖由三处减至零。成员查询从消息投递中独立出来，通信和任务工具共用声明、错误映射和协作提示契约。任务创建与持久快照分离，更新直接构造下一版快照。按改前〔3〕和改后〔4〕清单统计，生产源码净增 7 个 Python 文件、133 行，包含包入口和独立契约。未增加表、插件注册名或模型工具。

AT-2、AT-3　在仓库根执行 `.venv/Scripts/python.exe .tmp/team-layout-9e7a0955/verify.py`。10 组装配结果〔5〕与基线逐字节一致。两次盘点的 22 条回执及 9 项事务检查〔6〕通过，包括并发认领、旧修订、非所有者拒绝、环、依赖未完成、幂等重放、操作重绑拒绝、重新打开数据库与主体隔离。补查下文双人盘点的 3 次成员查询和 3 次消息投递〔7〕，成员列表和发送回执与历史一致。投递核对到收件箱入口的收件人、正文与事件号，重放使用历史身份和会话记录。未重跑在线租约变化、手动改派、异步唤醒或模型 E2E。

### 2026-12-15 验证范围

基线为 `e48b149a` 加当时的工作树快照〔8〕。下表覆盖插件拆分。子会话筛选工具时对父轮的重复读取，后来由 [ADR 0092](0092-child-tool-access.md) 单独处理。

| 离线检查 | 结果 |
| --- | --- |
| 仅委派〔9〕和通信预设〔10〕 | 用既有付款查询输入、SwarmBench 角色与本地 MCP 回放。仅委派时负责人可发起和等待，成员执行查询。通信预设父子首轮工具和系统提示与基线一致，任务数据库由一份减至零份。 |
| 共享成员预设〔11〕 | 两个主预设复用同一具名成员。通信组父子各见零个任务工具，任务板组父子各见四个。 |
| 双成员盘点〔12〕 | 按历史协作顺序重放原模型动作并映射本次成员地址。负责人 13 次、两名成员各 8 次请求的工具声明和首条系统消息均与拆分前一致。两项任务分别由不同成员完成，三条消息进入对应轮次。回放固定了汇报和关闭的相对时序，不能推断模型在任意调度下的表现。 |
| 工具回执〔13〕和事务回放〔14〕 | 22 次任务操作与历史结果一致。9 项存储检查通过，覆盖并发认领、依赖、越权、幂等、重开和主体隔离。 |

真实 Web 盘点在 MiniMax 和 MiMo 上均于首次模型请求收到 HTTP 401。以上只验证装配、模型输入投影与执行边界，不计为新的 Product E2E 或公开数据集成绩。

## 场景与决策

2026-12-09。CooperBench 的两个成员分别实现功能，集成者需要等两项完成并取得各自的交接说明。原有 `start_agent`、`send_to_agent` 和 `await_results` 支持执行、追问和取得回执。其输入和输出缺少共享任务、依赖与认领版本。每个成员各写一份 Todo 会产生多个可修改的任务状态。

沿用 DeepSeek Harness 固定版本 `da0d984` 的[任务板状态转换](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/team/agent-team/src/task-board.ts)。模型决定拆分、依赖、成员和交付。任务板拥有任务状态、依赖、责任人和修订号。SQLite 在同一事务中验证条件、提交新版本并记录原动作回执。重放相同动作返回原回执。成员看到的可认领状态和写入范围重叠提示由当前任务推导。文件写权限仍由已有工作区授权决定。

同一认证主体的同一根会话拥有一块板，用户后续轮次可以继续查阅和拆分任务。该会话内获准参与团队的本地成员可以看到整块板，包括之前轮次的交接文字。工具从当前执行作用域取得负责人或带有效租约的本地子会话身份。改派、续谈和资源授权沿用原父任务的委派边界。负责人可在前置项完成后唤醒成员，成员可以给同一父任务下无专属输出路径的其他本地成员发送文本交接。更新任务板本身只改变协作事实。

本地委派还须启用 `deferred_work.local_agents`。工具组与角色白名单只能在已装配的能力内收窄范围。[部署配置](../env.md) · [角色示例](../context/local-tools.md#本地子会话工具预设)

## 运行中的协作消息

2026-12-10。CooperBench 双倍预算 Pillow 290 的 1-3 轨迹〔15〕中，复核员在依赖解除前查板 14 次。负责人请求它停止轮询时，原激活还占有 80 万 token 额度，追加一轮又需预留 80 万，超出 320 万上限。即使提高上限，串行激活也会把提醒排在当前工作之后。该证据只支持纠正投递时机与预算归属，其他题的功能错误需分别验证。

沿用 DeepSeek Harness `da0d984` 的[运行中投递和空闲唤醒](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/subagent/src/manager.ts)、[等待来信](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/tool-subagent-control/src/wait-agent.ts)和[团队分工提示](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/team/tool-agent-team/src/index.ts)。本地成员通过 `list_agents` 确认自己、负责人和同一父任务下的本地成员。模型选择并行边界和复核人，依赖解除后显式通知。任务板只记录协作状态。

- 同队纯文本通过 `send_to_agent` 发往对方当前轮次。消息随下一次模型请求领取，保留发送者身份，按执行材料处理。运行中投递仅计工具调用，普通终答不能越过已排队消息。成员可向负责人回报，来信唤醒负责人的 `await_results`。成员用 `wait_agent` 有界等待下一步输入，超时由模型重新决策。等待不持有数据库事务。
- 空闲子会话的后续任务和负责人追加资源授权仍按[激活规则](0100-child-activation.md)检查激活次数与并发名额。禁止自发、越界、向关闭成员发送，以及同级成员授予资源或向专属写入者发消息。沿用委派账本识别激活，沿用会话收件箱登记和去重，消息不创建第二份执行状态。新契约直接启用，不迁移历史记录。
- 若消息串队、重复领取或改变既有授权，停用相应通信能力并撤回改动。

## 等待下一步输入

2026-12-10。CooperBench 第 18 题负责人轨迹〔16〕中，负责人第 13 步发起 600 秒等待。两个成员的成功与失败回执已进入原父任务，负责人仍在 19:02:29 收到超时，第 14 步才读取两份结果。原等待只查询团队文本，缩短超时仍会漏掉已经提交的回执。

DeepSeek Harness 在同题 SDK 轨迹〔17〕第 664、669、671 行记录了完整链路。负责人在第 30 步等待 600 秒，1,505 毫秒后收到 `subagent-settled`，再过 1 毫秒返回 `timedOut=false`。第 31 步领取通知。第 345、349、350 行还记录了先收到通知再等待的情况，工具在 7 毫秒内返回。

采用 DeepSeek Harness `da0d984` 的[完成通知](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/subagent/src/manager.ts)与[先订阅再检查](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/tool-subagent-control/src/wait-agent.ts)。`wait_agent` 等待本轮下一步可领取的团队来信、后台完成通知或用户补充。已在收件箱的输入立即唤醒，成功和失败回执均可唤醒。会话日志负责从已有账本判断可见性，提交后只发唤醒信号。等待工具不消费内容，不改变任务或预算。下次请求沿用原领取事务。其他轮次、已领取或迟到的回执均不能唤醒本轮。指定工作引用的等待继续使用 `await_results`。

若出现越权、吞掉回执或无新输入时持续误唤醒，撤回等待改动。原题功能分由官方评分器独立判断。

## 验收

2026-12-10 的第 18 题阶段回放〔18〕使用负责人第 13 步的真实会话修订和第 14 步领取的两份回执。成功和失败回执分别在提交后约 87、90 毫秒唤醒等待。已到达的输入仍可读取，用户补充与团队消息同样能唤醒。已领取的回执没有再次唤醒，父级回执未唤醒子级，跨会话读取被拒绝。以上延迟只反映本次本地回放。

正式 Web 盘点验证〔19〕中，负责人启动一名成员后等待 120 秒上限。成员只提交终答，没有发团队消息。负责人收到 `timed_out=false`，第 3 步实发请求包含完成回执，最终交付账面 107 件、盘亏 3 件。

2026-12-10 的双人盘点〔20〕从 Web 进入，使用 MiniMax-M3.1-Flash。两名成员各执行一次，复核员一次等待后在第 3 步收到交接，负责人在第 8、9 步分别收到两名成员的消息。三条消息只计工具调用。两项任务完成，最终回答账面 107 件、实盘 104 件、盘亏 3 件。实发审计〔21〕核对了 29 份请求的摘要、协作提示和消息首次出现位置。

原题阶段回放〔22〕在隔离副本恢复根轮修订 203 和当时的三笔预留。使用原始停止轮询消息，投递前后计费与预留合计均为 2,771,950 token，旧路径需 3,571,950，超出 3,200,000 的上限。重复投递只保留一条，变更正文或收件人被拒绝。另以实际成员和会话修订复核跨任务、自发、关闭后拒绝及普通终答前到信。回放只覆盖上述边界，未重评该题。

等待修复后的第 18 题正式复跑〔23〕只调用了两次 `await_results`，未调用 `wait_agent`。功能成绩与试次选择见 [CooperBench 汇总](../problems/CooperBench/README.md#阻塞用例复跑)。该题的这次运行无法验证等待分支。

若任务板授权或状态隔离失效，应停用该能力并复核任务板与成员绑定。

2026-12-09 的中文盘点样本中，两名本地成员分别认领、写下结论并完成任务。盘点员通过现有消息工具唤醒复核员。根会话交付账面 107 件、实盘 104 件、盘亏 3 件，后续轮次读回两项完成记录，另一根会话读到空板。最终工具实现对该次运行的 22 条任务板调用逐条回放，结果与原回执相同。另一次盘点运行的阶段回放覆盖并发互斥、旧修订、环、越权更新和重复提交。产品结果〔24〕 · 协作轨迹〔25〕 · 事务回放〔26〕

## 本地归档

<details>
<summary>展开文中编号对应的原始记录路径（相对于仓库根目录，未随 Git 分发）</summary>

```text
〔1〕 .tmp/team-layout-9e7a0955/projection.py
〔2〕 .tmp/team-layout-9e7a0955/base.json
〔3〕 .tmp/team-layout-9e7a0955/base-source.json
〔4〕 .tmp/team-layout-9e7a0955/target-source.json
〔5〕 .tmp/team-layout-9e7a0955/target.json
〔6〕 .tmp/team-layout-9e7a0955/replay.json
〔7〕 .tmp/team-layout-9e7a0955/communication.json
〔8〕 .tmp/team-split-1215/before/personal_agent/
〔9〕 .tmp/team-split-1215/plain-controls.log
〔10〕 .tmp/team-split-1215/swarm-validated.log
〔11〕 .tmp/team-split-1215/comparison.json
〔12〕 .tmp/team-split-1215/board-validated.log
〔13〕 .tmp/team-split-1215/replay.json
〔14〕 .tmp/team-split-1215/offline-report.json
〔15〕 .tmp/cb50-1253/10/personal/pillow_task/290/1-3/team.json
〔16〕 .tmp/cb2r1210/18/pallets_click_task/2956/4-5/turn_5c26c26bc2c6d361a8511c2e.trace.json
〔17〕 .tmp/cb50-1253/18/deepseek/pallets_click_task/2956/4-5/sdk.jsonl
〔18〕 .tmp/wake1210/replay-e9b40d/verified.json
〔19〕 .tmp/wake1210/web-c9dfa6b/verified.json
〔20〕 .tmp/team-delivery-20261210/34b8f729/report.json
〔21〕 .tmp/team-delivery-20261210/34b8f729/wire-audit.json
〔22〕 .tmp/team-delivery-20261210/offline-b95070/report.json
〔23〕 .tmp/cb2w1210/18/pallets_click_task/2956/4-5/team.json
〔24〕 .tmp/personal-team-native-20261209/6806b2ba/report.json
〔25〕 .tmp/personal-team-native-20261209/6806b2ba/team-trace.json
〔26〕 .tmp/personal-team-native-20261209/2f93ccd5/offline-report.json
```

</details>
