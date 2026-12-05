# Agent 工具在一次会话中会遇到哪些情况

用户说“先读两份账单，给我看核对计划，确认前不要改文件”。要判断这次操作是否符合要求，需要回答三个问题。发给模型的请求列了哪些工具？真正执行时有哪些权限？执行后留下了什么记录？三个时刻之间，用户可能改主意，插件可能重载，远端也可能已经写入却没把结果送回来。

第 1 至 6 节依据本仓库 `evals/agents/deepseek-harness` 的源码，版本为 `841f76d3c51966375ebed9b25512ebce4ac02079`。涉及计划、MCP、后台作业等插件时，场景以已装配对应插件为前提。第 7 节回到 personalAgent，用本次改造的实际用例说明哪些行为可以观察到。本工程的正式契约见[工具专题](../topics/tools.md)。

## 1. 上一步能用的工具，这一步还能用吗？

在 DeepSeek Harness 里，一轮用户对话（Turn）可以有多个模型步骤（Step）。例如，模型第一次请求读取账单，工具返回明细，模型第二次请求根据明细写计划。这是同一轮里的两个 Step，各有一份工具声明。

以“等待审批时，提供写文件工具的插件被替换”为例，沿时间看有四种情况。

| 变化发生在什么时候 | Harness 怎样处理 | 模型或用户看到什么 |
| --- | --- | --- |
| Step 开始前，Agent 的工具已增加、收紧或撤下 | `preStep` 调用 `ToolStep.capture`，从当前 Agent 选中的根注册表执行 `getAll(agent)`。模型请求使用这次取得的定义。这里刷新的是当前 Agent 的可见集合，远端 MCP 目录由连接插件维护。 | 已撤下的工具从新请求消失，新开放的工具可以进入这次请求。同一个 Step 内的模型请求重试沿用原声明。 |
| 模型思考期间，新增工具，或者某个按需工具刚刚加载 | 当前 Step 保留原声明。即使模型从历史中记得新工具名，也不能在本次回复里提前调用。 | 从下一 Step 重新取清单后才能调用。模型同批提交“加载工具、使用该工具”，不会让后者提前生效。 |
| 模型已经提出写入，等待审批期间，同名工具换成了另一个实现 | 在进入工具主体前，流水线重新解析定义，同时核对它是否就是本步声明、为本次调用捕获的那个定义。名称相同也要核对对象身份。 | 原定义已被替换或撤下时，本次未开始的调用以 `UNKNOWN_TOOL` 失败。不会把原参数和批准交给新实现。 |
| 工具主体已经开始后，提供方才撤下工具 | 已开始的调用保留原定义的输出契约，按实际执行结果结算。随后尚未启动的调用重新核对定义。 | 已发生的操作仍要记录。同批靠后的调用可以因撤下而失败，两个结果可以同时成立。 |

**为什么既要步前刷新，又要派发前核对？** 步前刷新让模型依据当前可用工具作决定。派发前核对保护模型已经作出的那个决定。只在执行时按名称查最新实现，会把基于旧参数、旧说明作出的决定交给新实现。只在步前查一次，又会让已经撤下的工具继续接受新调用。[AgentLoop](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/agent.ts) · [ToolStep](../../evals/agents/deepseek-harness/packages/core/tools/src/step.ts) · [根注册表与步骤绑定](../../evals/agents/deepseek-harness/packages/core/tools/src/index.ts) · [派发前核对](../../evals/agents/deepseek-harness/packages/core/tools/src/pipeline.ts)

## 2. 为什么工具装好了，某个 Agent 仍然看不到？

| 业务场景 | 处理手段与可见结果 |
| --- | --- |
| 父 Agent 可以修改文件，子 Agent 只负责查资料 | 子作用域可用 `restrict` 缩小继承工具的范围，多项限制取交集。子作用域自己注册或引入的工具另行计算。工具附带的 `guidance` 随该定义对当前 Agent 的可见性呈现，减少提示词仍教它使用已撤工具的情况。 |
| 探索阶段结束、模型路由变化，或某项凭据失效 | 依赖状态的提供方通过 `AgentToolRegistry.set(agent, names)` 更新对这个 Agent 提供的工具。其他 Agent 可以保留各自的清单。已发出的步骤按第 1 节的规则处理。 |
| 两个插件提供同名工具 | 更近作用域的定义可以覆盖继承定义。同一有效层级出现两个不同定义时，注册、组合或触及冲突的查找会报告 `INVALID_TOOL_COMPOSITION`，避免由加载先后决定用哪个。 |
| 原生模式和程序调用模式提供相同的业务能力 | 原生根注册表将可见工具直接声明给模型。PTC 根注册表直接声明 `run_code`，并为程序生成当前作用域可用的 TypeScript 工具接口。模型直接提交一个只允许在程序内使用的工具名，会在审批前被拒绝。已选根注册表卸载后，新步骤会报告 `TOOL_REGISTRY_UNAVAILABLE`。 |
| 一个 MCP 服务暴露很多操作，两个服务还都有 `search` | 适配器为公开名称加上服务器标识，例如 `mcp__<server>__search`，向远端发请求时使用原名。按需模式先给简短目录，加载器先验证所请求的全部名称，再为调用它的 Agent 注册。服务发布新一代目录时，只重新注册仍然提供的已加载工具。 |
| 模型只需要一份操作指南，却有许多 Skill 可选 | Skill 插件在会话中发布可发现技能的目录，模型选中后用 `skill` 加载完整指令。目录变化时发布更新。加载说明书与注册新的可执行工具是两种操作，要分别查技能目录和当步工具声明。 |

源码入口见[注册与作用域](../../evals/agents/deepseek-harness/packages/core/tools/src/index.ts)、[按 Agent 提供工具](../../evals/agents/deepseek-harness/packages/core/tools/src/agent-tools.ts)、[PTC 注册表](../../evals/agents/deepseek-harness/packages/core/tool-registry-ptc/src/index.ts)、[MCP 名称映射](../../evals/agents/deepseek-harness/packages/mcp/mcp-client/src/tools.ts)、[按需加载](../../evals/agents/deepseek-harness/packages/mcp/mcp-client/src/tool-loading.ts)和[技能目录](../../evals/agents/deepseek-harness/packages/skill/tool-skill/src/index.ts)。

## 3. 模型一次要求做几件事，按什么顺序执行？

| 业务场景 | 处理手段与可见结果 |
| --- | --- |
| 模型把页码传成字符串，或漏掉必填的文件路径 | `defineTool` 声明工具名、用途、参数和返回值。模型只填写业务参数，包装层在进入业务实现前校验参数。当前 Agent、调用 ID 和取消信号由运行时传入。无效参数产生本次调用的错误结果，模型可以据此修正。 |
| 同时读取两份独立账单，再修改一份文件 | 调度器询问各工具的 `isConcurrencySafe(args)`。只有明确声明本次调用可并发的相邻项才共享有限并发额度，其余调用独占执行。准备与结果提交保留原顺序，已获准的工具主体可以重叠。等待启动的项会重新判断能否并发。 |
| 下一次写入的金额必须根据刚读出的数字计算 | 原生批次里的参数在模型回复时就已给定。应先读并取得结果，下一 Step 再由模型算出要写的内容。纯程序可表达的依赖，在 PTC 模式也可放入一个 `run_code` 程序，先等待读取，再将所得字段传给下一调用。嵌套调用仍受工具策略、并发和程序额度约束。 |
| 模型声明“用户已同意”，实际操作需要审批 | `tools/pre-execute` 对本次调用给出允许、拒绝、询问或取消。需要询问时从审批服务取得真实答复。审批服务不可用、用户拒绝、审批取消分别返回相应错误。作用域 `guard` 在这之后仍可拒绝，获准才可能进入实际工具。 |
| 多个调用中，一个参数错误、一个成功；或者用户此时点了停止 | 普通工具失败按调用返回，同批其他合法项可继续。用户取消则停止启动新工作，给在途工具发信号并等待其收束。未进入主体与进入后才取消有不同状态。外部操作是否已经发生，要查实际回执或外部状态。 |
| 工具超过时限，下游进程还在运行 | 配置了时限的工具由超时策略发送取消信号。下游响应取消并收束后，模型才收到超时结果。如果下游忽略信号，实际等待可能超过配置时限。再次派发前要先弄清上一次调用的状态。[超时策略](../../evals/agents/deepseek-harness/packages/guard/timeout-policy/src/index.ts) |

“名字像读取”也不足以判断并发安全。`job_list` 只读快照，可以并发。`job_output` 每读一次都会推进输出游标，还可能领走一次性的终态结果，因此按独占调用处理。决定依据是两次调用能否互相影响。[参数定义](../../evals/agents/deepseek-harness/packages/core/tools/src/schema.ts) · [策略与执行](../../evals/agents/deepseek-harness/packages/core/tools/src/pipeline.ts) · [批次调度](../../evals/agents/deepseek-harness/packages/core/tools/src/batch.ts) · [程序调用约束](../../evals/agents/deepseek-harness/packages/core/tool-registry-ptc/README.zh.md) · [作业工具](../../evals/agents/deepseek-harness/packages/jobs/tool-jobs/src/index.ts)

## 4. 提问、审计划和写文件怎样共用一套工具机制？

DeepSeek Harness 的模型把这些动作都表达为工具名和参数。区别落在收到调用的组件：文件工具访问文件，提问工具联系用户，计划插件维护计划模式。通用流水线提供当前 Agent、取消信号和本轮收尾能力。各插件决定业务上什么算成功，以及是否需要把发言权交还给用户。

| 业务场景 | 具体处理 |
| --- | --- |
| 开始对账前需要用户选择账期 | 提问工具提交带稳定问题 ID 的问题。普通形式等待答复。限时形式在前台等待到期后可返回 `pending` 和 `callId`，问题仍可回答。用户已提交但主动跳过某题，则返回该题的空选择。依赖答案的动作要区分“还在等”和“已经跳过”。 |
| 用户要求先审计划，同时模型还想修改文件 | `exit_plan_mode` 将计划原文交给用户。用户批准后，退出规划的变更在后续获接纳的 Step 生效。用户要求继续规划时，反馈随错误结果回到模型。用户关闭审阅准备直接发言时，工具请求本轮结束。该计划插件用提示引导规划，强制限制文件写入取决于沙箱与审批。在这条原生批处理路径中，没有仅因“送审和写入同批”而拒绝整批的规则。 |
| 同批既有一个请求结束本轮的工具，又有其他合法调用 | 成功工具可以调用 `exec.concludeTurn()`。调度器完成批次结算后才把收尾信号交给 AgentLoop。已经排入本批的其他调用仍按各自条件处理。这使“把话交还用户”和“立刻取消在途工作”有各自明确的行为。 |
| 工具返回业务结果，还要把补充材料交给模型继续决策 | 工具可用 `exec.deferContext(...)` 登记补充上下文。批次将它随结果交回，AgentLoop 放入下一 Step 的收件箱。当前步骤已经发出的模型请求保持原样，原调用也有自己配对的工具结果。 |
| 模型想把待办标成完成，或者修改用户目标 | `todo_write` 由 Todo 插件校验并写入会话事件，界面从事件读取待办状态。Goal 工具另行核对真实运行中的 Agent 和当前轮来源。例如，创建目标要求根 Agent 的本轮有直接用户输入，完成目标也有自己的授权条件。待办勾选和 Goal 迁移各有事实来源。 |

源码入口见[用户提问](../../evals/agents/deepseek-harness/packages/interaction/tool-ask-user/src/index.ts)、[限时答复](../../evals/agents/deepseek-harness/packages/interaction/tool-ask-user/src/timed.ts)、[计划审阅](../../evals/agents/deepseek-harness/packages/plan/plan-mode/src/index.ts)、[待办记录](../../evals/agents/deepseek-harness/packages/todo/tool-todo/src/index.ts)和[目标操作的授权](../../evals/agents/deepseek-harness/packages/goal/tool-goal/src/authority.ts)。

## 5. 工具本身还要处理哪些业务问题？

| 业务场景 | 具体处理 |
| --- | --- |
| 账单很大，一次读取会挤满上下文 | 文件 `read` 接受起始行 `offset` 和数量 `limit`，限制返回窗口。大文件或大小未知时流式读取。模型按返回的续读位置取下一段。对其他工具的超长输出，启用 spill 策略后，模型得到首尾预览和完整结果文件路径，仍可取回省略内容。 |
| 读完文件准备更新时，另一进程刚改过它 | 启用文件观察策略后，读取留下该会话观察到的文件版本。编辑或删除已有文件要求有先前的存在记录，并以观察版本作条件。整文件写入对已观察的文件按版本替换，对未观察或已确认不存在的目标只尝试新建。这样能分别保护“改旧文件”和“建新文件”。遇到版本冲突时需重读后决定怎样合并。 |
| 命令执行很久，用户中途补充要求 | 后台工作有作业 ID。`job_output` 可有限等待，等到超时或收到本步用户新指示时，先返回当前状态，作业仍可运行。需要终止时由 `job_kill` 发出取消请求，实际停止后才形成终态。 |
| 父 Agent 已经做别的事，子任务此时完成 | 启用后台完成投递后，结果送给作业所属 Agent。默认情况下，忙碌的 Agent 在下一 Step 收到通知，空闲的 Agent 由后续轮次唤醒。小结果随通知交付，大结果提示用 `job_output` 领取。已被等待方消费的完成结果有相应去重处理。可继续的子 Agent 还可由 `send_message` 接收后续指示。 |

源码入口见[文件读取](../../evals/agents/deepseek-harness/packages/fs/tool-fs/src/read.ts)、[文件版本策略](../../evals/agents/deepseek-harness/packages/fs/fs-observation-policy/src/index.ts)、[长结果保存](../../evals/agents/deepseek-harness/packages/spill/spill-policy/src/index.ts)、[后台结果投递](../../evals/agents/deepseek-harness/packages/jobs/tool-jobs/src/index.ts)和[子 Agent 控制](../../evals/agents/deepseek-harness/packages/subagent/tool-subagent-control/src/index.ts)。

## 6. 页面报错、断线或重启后，怎样判断工具到底做了什么？

| 看到的现象 | 应查的事实与处理方式 |
| --- | --- |
| 插件返回了值，模型却收到错误或不同的内容 | 工具定义声明结构化输出及其渲染方式。流水线校验返回值，执行后策略可以阻止或替换结果，展示元数据可供界面使用。需要分别查业务操作是否已生效、输出是否合约有效、最终哪些内容交给了模型。执行后的校验失败不会撤回已完成的外部写入。 |
| 业务调用成功，订阅结果的观测插件却抛了异常 | 流水线先确定并冻结最终结果，再通知 `tools/result` 观察者。观察者异常记入日志，调用仍保留已经确定的结果。查观测故障时无需让业务工具再执行一次。 |
| 两个并发读取反序完成，页面要还原“哪次调用得到了哪份结果” | Session 以 `tool/call` 和 `tool/result` 记录调用及结果。结果引用原 `callId`，有对应开始事件时还关联其序号。回放按原调用身份配对。同名工具调用两次，也可区分各自的参数与结果。 |
| 重启时，日志里只有模型提出的调用 | 恢复代码为缺少开始记录的调用补 `TOOL_NOT_STARTED`。对崩溃中断的原会话，仍有需要时可重新提出。若是从历史中途分叉，父会话可能在分叉点后执行过，涉及副作用时须先查父会话或外部状态。 |
| 重启时，日志里已有调用开始，缺少结果 | 恢复代码补 `TOOL_OUTCOME_UNKNOWN`。例如“创建目录”可能已经在远端完成。只读或幂等操作可根据语义决定是否重试，有副作用且结果无法确认时先查外部状态或询问用户。恢复所补的错误结果用于闭合历史，不会主动重做业务操作。 |

源码入口见[返回值与策略](../../evals/agents/deepseek-harness/packages/core/tools/src/pipeline.ts)、[会话记录](../../evals/agents/deepseek-harness/packages/core/tools/src/batch.ts)和[中断与分叉修复](../../evals/agents/deepseek-harness/packages/core/session/src/repair.ts)。

## 7. 回到 personalAgent，用户在什么条件下会得到什么结果？

personalAgent 借鉴的是**按 Step 绑定声明、由各能力解释调用、按调用结算结果**。本地实现把工作计划、澄清、执行限制的定义与处理器一起注册。Conversation 保存本步的版本与绑定，按原调用 ID 处理响应和恢复。普通业务工具继续经 Gateway 执行。区分本地会话处置与物理调用，在审批、恢复和统计上都有实际用途。[步骤绑定](../../src/personal_agent/application/conversation/tool_step.py) · [能力装配](../../src/personal_agent/orchestration/conversation_tools.py) · [执行契约](../topics/tools.md)

以下仍用“看账单、先审计划、再改文件”为例。**判断写入能否发生，要同时看当时生效的限制、该写入自己的授权和调用顺序。**

| 本地业务条件 | 已有处理与验证结果 |
| --- | --- |
| 送审计划与获准的账单读取同批 | 先送审后读、先读后送审，两种顺序均读取一次，调用与原 ID 配对，用户得到 `plan_ready`。合法读取和计划都无需模型重提。 |
| `plan_review` 已生效，送审与受限写入同批 | 两种顺序都返回计划，写入均为零。即使旧步骤声明还列着写工具，派发时仍按当前限制拒绝该项。已取得只读等限制时，曝光和执行须消费同一限制事实。 |
| 只有模型主动送审，文件写入已有独立授权 | 在协议回放中，先送审再写，写入一次并返回计划。先写再送审，保留真实写入回执，计划收到 `working_plan_review_too_late`。若用户明确要求“确认前别改”却仍发生写入，应按用户要求判失败，检查限制如何生效。 |
| 模型只想更新当前工作项，同批又提出业务操作 | 普通计划更新先建立活动工作项，供本批业务操作关联。请求送审则按模型原顺序结算。送审前后的调用仍属同一步，重复调用检查和额度共同计算，不能靠插入一次送审重新获得额度。 |
| 送审与需单独确认的工作区变更清单同批 | 这份清单要求单独提交。混批时只拒绝清单，合法计划进入审阅，物理写入为零。随后单独提交清单并对确切操作确认，才执行一次。点击审阅计划不能给文件变更授权。 |
| 账期不明确，或任务在无人值守运行 | 交互轮以 `clarification_required` 把原问题交还用户，下一轮接收其原话。这里采用跨轮接续，Harness 提问插件则可在工具调用内等待答复。无人值守评测按[回答测试模式](../topics/runtime.md#回答测试模式)投影工具。 |
| 模型回复含异常项 | 核对本步声明、绑定版本和调用 ID。可以可靠定位的未知或受限项按原 ID 反馈，合法送审及适用的同批项继续。重复调用 ID 使结果无法可靠配对，按信封错误处理。可逐项结算的范围取决于相关业务契约。 |
| 工具响应里写着“结束本轮”或“解除限制” | 普通工具和 MCP 返回的文字或 JSON 作为业务结果交回。只有组合根装配的本地能力能提出相应的会话提交，由 Conversation 写入轮次状态。对用户目标是否达成，继续走原有的核验和完成路径。 |
| 进程在计划已入账、同批读取尚未结算时退出 | 重返时从 Journal 找回同一计划版本和原调用 ID，继续处理尚未结算项。整步结算后再发布审阅视图。若只是向浏览器发送响应失败，重建已有视图即可。 |
| 重启时有待发读取，或 MCP 写成功后回执丢失 | 尚未派发的读取重查当前授权，撤权后零派发。已完成调用按原身份恢复。实际 MCP 用例中，远端创建目录后丢失回执，恢复结果为 `unknown`，远端调用次数仍为一次。 |
| 在 Web 上查看“这一步做了什么” | 本地计划、澄清等处置从 Journal 关联原模型步骤；物理业务尝试查 Gateway 审计。这样可以分别回答“模型提了几个调用”“实际发出了几个请求”“下一份模型输入收到了哪些结果”。刷新页面或重放历史不会新增物理尝试。 |

**证据边界。** 真实 Web 对账用例走过初审、修订、确认三轮，同一计划从版本 1 变为 2，确认前两轮写入为零。该轨迹中模型自然选择了单独送审。上表关于混批顺序的结论来自封存步骤回放，关于远端写入次数的结论来自真实本地 MCP 配合回执丢失故障注入。三种证据各自回答不同的问题。[改造记录与 V1–V5 证据](../optimization/to_verify/conversation-control-tools.md) · [步骤观测口径](../adr/0063-conversation-step-tool-observability.md)
