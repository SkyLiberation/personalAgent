# 规划审阅与任务进度分离

**2026-12-05，已接入 Web 与 Conversation 主循环。** **Plan Mode** 负责让用户审阅一份确定的方案，并决定是否进入实施。**Todo** 负责让模型维护当前任务的执行清单，让用户能看到进度。两者共享原有主循环、Journal 和会话观察入口，各自拥有写入契约和生命周期。

## 1. 已核实的差距与采用依据

本地基点为 `904f364` 加当前工作树，其中 Journal、主循环和前端含未提交改动。会话事务内的 `session.append` 在当前工作树已经接入。本方案只提出 Plan 和 Todo 的改动。[会话追加的实施决定](../../adr/0074-session-append-transaction.md)

| 本地证据 | 值得改变的边界 |
| --- | --- |
| 一份 `control_working_plan` 同时支持空参数读取、全量更新、按 ID 合并和 `wait_for_user` 送审。Web 账单真实请求同时声明它和 `control_restrict_execution`。同一计划类型既进入审批卡，也给工具派发提供当前步骤 ID。[原生请求](../../../.tmp/conversation-control-tools-20261202/web-v3a/sdk/837e245711a24671a301c0f7ea7a9422.http.request.json) · [工作计划准入](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/src/personal_agent/application/conversation/working_plan.py) | 普通进度更新和需要用户回应的动作使用独立协议。工具仍走同一个已封存的步骤绑定。 |
| 账单初审对象保存了 `goal`、`grounding` 和步骤，依据里写了账单只覆盖两天。当前 Web 审批卡只遍历 `pendingPlan.steps`。现行决定接口支持批准和拒绝，拒绝结束原轮。历史样本已成功完成初审、修订和批准，批准前写入为零。[初审原件](../../../.tmp/conversation-control-tools-20261202/web-v3a/initial.json) · [审批卡](../../../frontend/src/App.tsx#L1170) · [投票处理](../../../src/personal_agent/application/conversation/journal.py#L393) · [真实结果](../../../.tmp/conversation-control-tools-20261202/web-v3a/report.json) | 审批卡直接显示送审原文，决定绑定不可变版本。把“要求修改”和“终止任务”做成用户可区分的操作。已有成功样本作为回归基线。 |
| 主循环接受最终答复时调用 `complete_working_plan`，把剩余的 `pending` 和 `in_progress` 一起标成 `completed`。论文任务的历史实发请求则证明，清单在压缩后仍能帮助模型找到原进行中项。[交付路径](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/src/personal_agent/application/conversation/service.py#L968) · [状态结算](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/src/personal_agent/application/conversation/working_plan.py#L394) · [压缩恢复后的模型请求](../../../data/e2e_traces/toolathlon/plan-context-1116/stage-04/sdk/ae52c72ebf554c749b9b971aba6fa014.http.request.json) | 保留清单的记忆作用。交付时归档最后一次上报的进度，让读者区分“任务已交付”和“模型曾将某项标为完成”。源码证明了当前自动结算规则，尚未测量用户因此误判的频率。 |

参考 DeepSeek Harness 固定提交 `841f76d3`。其基础部署明确要求先通过 `exit_plan_mode` 提交规划阶段的方案，实施阶段才使用 `todo_write`。Plan 插件拥有模式和审阅，Todo 插件独立校验并写入完整清单。上游 Plan Mode 主要通过指引约束模型；本地已经承诺的 `planning_safe` 派发限制、精确版本投票和原轮恢复仍有实际消费者。上游按新 Turn 清空界面清单，本地则需要覆盖同一任务的压缩和跨轮接续。[基础部署](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/bundle/base/cordis.patch.yml#L348-L359) · [Plan 审阅与退出](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/plan/plan-mode/src/index.ts#L312-L403) · [Todo 投影](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/todo/tool-todo/src/index.ts#L155-L172) · [Todo 写入](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/todo/tool-todo/src/index.ts#L230-L245)

## 2. Plan Mode 的进入、送审与退出

**P1　进入规划。** 首个完整交互入口选 Web。用户用 `/plan <任务>` 或输入框的“先审方案”选择同一操作。单独输入 `/plan` 时，为本会话下一个直接人类请求保存一次规划选择；后台回报和 Goal 自动轮不会领取它。已有用户任务正在运行时，选择绑定该任务，在下一个被接纳的步骤边界生效。已经派发的操作保留原事实。若该任务已开始非 `planning_safe` 执行，拒绝把它追认为事前审阅，告诉用户哪些工作已开始。

自然语言入口沿用现有能力。用户明确说“等我批准再做”时，主模型可用已有的限制工具将该意图交给同一个 Plan 写入口，并绑定到直接用户输入。普通的“给个方案”和模型自己判断“任务复杂”均不足以触发正式审批。正式选择可在首个模型步骤前生效；自然语言路径依赖模型识别，先结算进入动作，再对同批业务调用逐项检查。两条路径均不增加任务分类模型。模式生效后，执行策略从 Plan 的有效状态计算 `planning_safe` 限制，独立的只读、暂停和文件审批仍由原入口拥有。

**P2　送审与生效。** 模型调用 `exit_plan_mode(plan)`，为用户新写一份完整 Markdown 方案，交代范围、依据、实施办法和预期交付。复用已有原文时交当前有效的类型化文本引用，由运行时恢复原文。参数只接受一种正文来源。运行时生成并绑定方案身份、修订和原调用 ID，Web 展示同一份正文。在首次开启前隐藏送审工具；首次开启后可保留声明以稳定请求前缀，派发时复核有效模式、交互渠道和当前任务。工具成功后，本批获准读取可以结算，整批结束才公开待审卡。送审和打开卡片均不会批准写文件。

模式指引在已接纳步骤的上下文尾部生效，同一步模型请求重试沿用已冻结的选择和工具集合。方案批准后，运行时以待审版本的引用向下一步交回原文和决定；修改时交回同一版本及用户反馈。这样，用户看到的正文、投票绑定的版本和模型据以实施的方案可以逐一核对。

| 当前状态与输入 | 原任务如何继续 |
| --- | --- |
| 规划中 → 模型送审 | 保存不可变的方案版本，进入待审。关闭页面或断线继续保留待审项。工作线程可释放。 |
| 待审 → 批准当前版本 | 记录用户决定，按原轮的持久接续机制恢复；下一步可以实施。独立权限和审批逐个调用检查。 |
| 待审 → 要求修改并给出意见 | 保存针对当前版本的意见，带原文或其引用恢复同一任务。再次送审生成新版本，旧版仍可回看。 |
| 待审 → 终止，或用户取消规划 | 撤销未生效的模式选择或关闭本次规划。已有待审版本记录取消，停止该任务自动实施。显式退出不能充当批准。 |

用户决定绑定认证主体、会话、原轮、审阅 ID 和修订。相同决定和反馈重试返回原结果；旧版、不同反馈或冲突决定均返回冲突。并发标签页只能提交一个有效决定。恢复期间重新展示已提交版本，模型无需重写原文。首次实施以已批准版本为上下文；用户若要求实质改案并重审，另起新版本。模型按方案执行仍是开放语义，系统不会根据清单措辞自动证明实施符合方案。

## 3. Todo 的写入、进度与结束

**T1　一个模型写入口。** `todo_write(todos)` 在普通工作和批准后的实施阶段可用，用于值得跟踪的多步任务。模型提交更新后的完整成员集合。新增项传内容与状态；保留项可传已有项引用和状态，运行时恢复原文。省略旧项就从当前清单移除，`[]` 明确清空；历史修订仍可定位。保留现有每表最多 12 项、最多一个进行中项的约束，因为当前执行记录按一个活动项绑定；同一项可以对应多个并行工具调用。状态为 `pending`、`in_progress`、`completed`，已完成项可以因新证据重新打开。

初次写入时运行时分配清单和条目 ID。后续提交使用本步冻结的清单基准版本，拒绝失效版本、重复或异任务条目引用。重放同一调用得到原回执，相同内容不增修订。回执含本次版本、条目引用和状态，让模型下次可以直接指向已有项。模型要改变已关联历史动作的事项含义时，结束旧项并新建条目，历史动作仍指向派发时的版本。派发模块只读取当前活动项的可选引用；清单为空或全部勾完时，后续合法调用仍可执行。

**T2　生命周期按任务区分。** 同一 Agent、同一已绑定任务的下一步或恢复轮可以接续清单；新任务从空清单开始。后台结果只有在已有来源绑定指向原任务时才可归回，子 Agent 使用自己的清单。沿用现有前驱选择和任务来源，不能仅凭“同一会话的最后一张表”继承。交付、取消或失败时，界面显示任务结果及最后一次更新的清单；后续读取历史不会把剩余项改成已完成。用户批准 Plan 时也不会自动建表。Goal 是否完成继续由原 Goal 与交付契约决定。[现行计划接续](../../../src/personal_agent/application/conversation/service.py#L619) · [任务归属](../../../src/personal_agent/application/conversation/task_identity.py) · [历史进度误作执行门禁的反例](https://github.com/SkyLiberation/personalAgent/blob/eaa7639bdbc4c9fe6ea2a0dd7d4c6883597e2108/docs/adr/0025-revisable-plan-progress.md)

**T3　面向模型与用户的读取。** 执行时优先用原生工具调用与同版本回执延续清单。压缩覆盖回执或版本已变化时，在步骤上下文尾部提供当前任务的清单与有效引用。如果完整描述超过预算，保留全部成员的 ID 和状态，优先展示进行中项，并按固定任务和修订生成可读的只读快照引用。复用获准的 Artifact 读取入口按需读取正文。快照可从 Journal 重建。模型据此能提交完整成员集合，避免因上下文截断误删项目。Web 从提交后的进度投影显示列表。后台没有进度更新时，界面分别显示最后上报的清单和实际运行活动。[旧清单的压缩接续证据](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/completed/working-plan-context.md) · [Artifact 读取入口](../../../src/personal_agent/application/conversation/artifact_read_tool.py)

摘要模型读取清单的事项和状态。归档原生调用、派发版本和条目引用仍由 Journal 持有，压缩后由步骤尾部按最新提交版本恢复精确引用。真实 MiniMax 压力样本的摘要重复尝试抄写活动项 ID，给出了不同的字符串，摘要未成功激活。移除摘要输入中需要重抄的引用后，仍以真实读取结果核对摘要后的下一步和最终交付。[首次压力请求](../../../.tmp/plan-mode-and-todo-20261205/live-todo-pressure-c33a3d6d/request.json) · [原摘要输出](../../../.tmp/plan-mode-and-todo-20261205/live-todo-pressure-c33a3d6d/bce54a83be944f5aae247b8a0ff166a3.json)

## 4. 模块、事件与用户入口

| 责任主体 | 负责的事实或决定 | 直接协作者 |
| --- | --- | --- |
| `plan_mode.py` 与 `plan_mode_tools.py` | 保存已送审版本和用户决定，检查模式转换及过期版本，接纳送审工具。当前状态从同一份 Plan 记录派生。 | 控制工具处理器、Journal、用户决定入口和权限策略。 |
| `todo.py` 与 `todo_tools.py` | 保存清单修订、条目身份和模型报告的状态，负责工具声明、更新规则与清单读取。 | 任务归属、Journal、模型上下文和进度读视图。 |
| Journal 和会话事务 | 在原业务事务中保存事实、回执与类型化变更引用。复用现有 `tx.session(scope).append(change)`。 | SQLite 负责同批排序与提交后唤醒；Web 及诊断消费者按游标补读。 |
| 工具装配、Loop 与投影 | 组合根分别注册能力；主循环采用现有的逐调用准入、批后交还和原轮接续。Web 分开展示方案正文、待审按钮与任务进度。 | 业务工具、Goal、Verifier 和 Completion 各自作原有决定。 |

**E1　事件只记录已经发生的变化。** 模式生效、方案送审或用户决定时，追加类型化的 Plan 变更，引用原任务、方案修订及实际转换；Todo 内容实际更新时，追加 Todo 变更，引用任务、清单与修订。业务正文和工具回执使用同一权威来源或不可变引用。一次事务内已有通用 Turn 变化和专用引用时，二者共用一个 `seq`，保留各自的消费者；投影按身份归并。回滚没有新位置，重复消费不会开新轮或执行动作。用户的正式决定由命令处理器推进原轮，进度订阅者只读。[现有追加事务](session-append.md) · [现有工具装配](../../../src/personal_agent/orchestration/conversation_tools.py) · [会话架构入口](../../architecture/code-map.md)

会话空闲时的 `/plan` 选择归 Plan 的会话记录所有。新请求领取它时，在开轮事务内把同一条选择绑定到原轮。方案原文与各版本决定按该任务保存；当前模式、待审卡均从这些记录推导。Todo 修订绑定清单起源任务和写入的 Turn，不使用 Plan ID 作外键。模型回执和执行记录通过修订、条目及调用身份读回历史。会话变更索引只保存可续读的引用。

**C1　渠道与同批行为。** Web 支持完整审批。CLI、飞书或子 Agent 只有在装配了身份、版本及可回交原任务的决定入口后才暴露正式送审。缺少接收方时，可以交付文字方案；用户明确要求先批再做时，在文字方案处停止实施并说明可用审阅渠道。LongDS 无人值守配置使用原五项业务工具。模型按原步骤绑定解码，实际派发再核对当前权限。规划中的新步骤省略 Todo，恢复旧声明时也检查实际模式。Todo 写入和业务调用同批时，在执行器接手前绑定此次有效的活动项。[历史混批与恢复](../to_verify/conversation-control-tools.md#实施结果与验证) · [无人值守声明归档](../../../.tmp/longds-unattended-controls-20261203/projection.json)

## 5. 2026-12-05 实施与验收

生产入口采用新数据目录。Web、步骤诊断、原生工具历史和评测适配器已切换到独立契约。旧工作计划工具、合并与空参数读取、行内执行步骤字段及终答自动勾选已删除。Plan 与 Todo 复用原有 Journal、步骤调度和会话事件追加，分别保存审阅和执行进度，Web 投影按同一个任务范围读取。

| 判据 | 实际结果 |
| --- | --- |
| P1、P2　真实 Web | MiniMax-M3.1-Flash 对显式、自然语言入口分别完成对账，使用 4、7 次模型调用。两条轨迹均在原轮显示送审正文，修订意见出现在实际后续请求中，批准后交付 80、75 和 −5，两次工作区写入均为零。单独要求写文字方案时直接交付，未进入待审。[显式入口](../../../.tmp/plan-mode-todo-20261205/explicit-02/web-result.json) · [自然语言入口](../../../.tmp/plan-mode-todo-20261205/natural-03/web-result.json) · [文字方案](../../../.tmp/plan-mode-todo-20261205/natural-03/ordinary-proposal.json) |
| P2、E1　并发与恢复 | 工作进程重启后重新打开同一版待审正文。两个客户端竞争修改与取消，状态分别为 `200` 和 `409`。撤销第二版后无新模型调用，无工作区写入。SQLite 回放验证了回滚没有增加 `seq`，一次性 `/plan` 在目标自动轮保持待领取。[真实 Web 重启](../../../.tmp/plan-mode-todo-20261205/web-restart-02/web-restart-result.json) · [SQLite 归档回放](../../../.tmp/plan-mode-and-todo-20261205/journal-plan-replay.json) |
| P2、E1　逐项派发 | 归档账单经正式 Web、调度和工具网关完成 6 组离线回放。两种送审与读取次序各读取一次。4 组写入均未派发，其中 2 组故意保留发出时的旧声明，以确认运行中的规划约束仍生效。供应方响应来自固定回放。[混批回放](../../../.tmp/plan-mode-and-todo-20261205/mixed-plan-replay/result.json) |
| E1　执行结果丢失 | 归档写入的结果在返回 Conversation 前丢失。恢复通过已持久化回执确认成功，物理执行只有一次。查询期间提交的显式规划请求及之后的自然语言规划调用均因已有写入而拒绝。[执行恢复回放](../../../.tmp/plan-mode-and-todo-20261205/dispatch-recovery-replay-2/result.json) |
| C1　无审批渠道 | 正式 CLI 入口的三次离线模型请求均未声明 `exit_plan_mode`。进入规划后，强行请求的写入被拒，实际派发为零。CLI 交付文字方案并指向 Web 审阅。[CLI 回放](../../../.tmp/plan-mode-and-todo-20261205/cli-plan-replay-final/result.json) |
| T1、T2　真实交付与隔离 | MiniMax 用 3 次模型调用、17,142 tokens 交付十一月汇总 240。实际读取绑定派发版本的条目，两次更新保留原条目 ID，十二月可选项在交付后仍待开始。同会话下一独立请求使用 6,361 tokens，进入空清单。[真实 Todo](../../../.tmp/plan-mode-and-todo-20261205/live-todo-8613a15c/result.json) |
| T2　接续范围 | 归档后台结果携带原任务身份，续轮读取原清单并保留旧版及当前版的读取引用。独立人类请求、子 Agent、其他会话和其他渠道均未取得原任务清单。[范围回放](../../../.tmp/plan-mode-and-todo-20261205/todo-scope-replay.json) |
| T3　归档回放 | 原论文样本的四个事项依次通过新增、推进与重开，压缩后恢复中英文清单、状态和引用。旧版、重复、异任务和超限写入均拒绝。较大清单的 Web 离线回放通过 `read_file` 读回两条各 900 字符的原文，读取副本不作为结果证据。[论文阶段回放](../../../.tmp/plan-mode-and-todo-20261205/todo-archive-replay.json) · [快照读取](../../../.tmp/plan-mode-and-todo-20261205/todo-artifact-4ca994de/result.json) |
| T3　真实压缩与续接 | 固定 43,000 token 窗口。MiniMax 用 5 次主调用及 1 次摘要完成归档产品记录和账单的核对。压缩覆盖第 1 步回执，第 4 步实发请求恢复原条目 ID 及状态，模型更新同一清单到第 2 版，额外事项仍待开始。用户收到产品 ID 4274、出现 1 次及账单汇总 100、240、360，差额 120。该样本共 38,320 tokens，其中输入 36,366，缓存命中 27,450。[压缩与续接结果](../../../.tmp/plan-mode-and-todo-20261205/live-todo-pressure-25fe2001/result.json) · [实际收发审计](../../../.tmp/plan-mode-and-todo-20261205/live-todo-pressure-25fe2001/todo-wire-audit.json) |

## 6. 失败尝试与重新打开条件

首条真实压力轨迹触发摘要后未能激活，摘要中反复重抄 Todo ID。随后将精确引用留给 Runtime 恢复。补充轨迹得出正确答案，模型将读取与更新合成两步，两步均属于压缩须保留的尾部。最后使用必须根据实际读取结果再次查找的归档材料，完成真实压缩验收。论文样本验证使用原阶段与检查点的中英文回放。[首次压力轨迹](../../../.tmp/plan-mode-and-todo-20261205/live-todo-pressure-c33a3d6d/trace.json) · [补充轨迹](../../../.tmp/plan-mode-and-todo-20261205/live-todo-pressure-e9146779/trace.json)

后续真实轨迹出现批准前违规派发、审阅版本错绑、任务清单串用、交付时虚增已完成项，或压缩后丢失当前清单引用时，按首次写入偏差的责任入口重新打开对应问题。
