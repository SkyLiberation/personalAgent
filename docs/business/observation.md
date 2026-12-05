# 怎样看清 DeepSeek Harness 在一轮对话里做了什么

用户说：“读两份账单，先给我核对结果，确认前不要改文件。”页面过了一会儿还没回答。用户想知道是否在等自己确认，开发者想知道模型有没有要求写文件，运维看到远端少了一段日志。三人查的是同一轮对话，各自需要的证据不同。

第 1 至 6 节依据本仓库 `evals/agents/deepseek-harness` 的固定版本 `841f76d3c51966375ebed9b25512ebce4ac02079`。会话记录、实时通知、界面和遥测各有用途。Session 按顺序记下已发生的事件，界面可以从中重建历史。用户正在看的流式输出还有一条实时通知路径。运维上报则由部署选择插件、目的地和发送条件。下文涉及 Web、重试、持久化或上报时，以装配对应插件为前提。第 7 节单列 Marathon 实际运行的版本和证据。[会话记录](../../evals/agents/deepseek-harness/packages/core/session/src/index.ts) · [实时输出](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/assistant-stream.ts) · [工具执行的业务场景](tool.md)

personalAgent 的步骤诊断和游标续读见[会话事件与可恢复观测设计](../optimization/to_verify/session-observation.md)。从原任务聚合实际交付、从模型调用追查历史替换的候选架构见[任务交付视图与模型历史追溯](../optimization/to_verify/task-outcome-evidence.md)。

## 1. 页面还没回答，Agent 正走到哪一步？

一个会话（Session）里可以有多轮用户对话（Turn）。查两份账单再汇总，可能在一轮内经历多个模型步骤（Step）。每条会话事件都有本会话内的顺序号 `seq`。排查时先找到会话与轮次，再看该轮的步骤；单独一个时间戳或工具名都不足以定位一次调用。

| 用户遇到什么 | Harness 怎样处理 | 从哪里看出进展 |
| --- | --- | --- |
| 用户在核对途中补充“只看十一月”，页面已显示发送成功 | 收件箱记录插入的输入及目标队列，例如下一步或下一轮。AgentLoop 领取输入，进入对应步骤时才把获接纳的消息写入模型历史。 | 查入队事件，再找哪个 Step 出现这条 `user/message`。发送时已经在生成的回答可能沿用先前要求。 |
| 回答正在逐字出现，用户中途点了停止 | 运行中的尝试用实时帧推送分片。正常提交后，终止帧指向已记录的事件序号。中断时，已收到且可保留的文字可成为标记 `interrupted` 的部分消息，尚未派发的工具调用从该前缀中省略。 | 实时帧说明当时屏幕能显示什么；回看时由 `assistant/message` 或 `assistant/attempt` 及其内嵌流说明实际保留了什么。 |
| 页面长时间没有新文字，用户怀疑模型卡住了 | 步骤有 `step/start`、`step/end`，整轮有 `turn/end` 和结束原因。Web 会话状态还能显示待交互请求；若工具正在请求授权，审批界面展示需要用户决定的操作。 | 分别查模型流、待审批项和轮次终态。没有新文字时，运行可能正在等待用户；某一步结束后，该轮也可能继续调用模型。 |
| 父 Agent 仍在对话，用户想看后台核对任务跑到哪里 | 后台任务面板按本会话列出任务、状态和进度。展开一项才订阅其输出，收起即停止查看。可以打开的本地子 Agent 有单独的子会话，外部任务在子 Agent 目录中可能只有条目。 | 看运行进度到任务面板，看子 Agent 如何得出结论到对应子会话。收起输出面板不会发出取消任务的命令。 |

源码入口见[收件箱](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/inbox.ts)、[步骤与终态](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/agent.ts)、[会话状态](../../evals/agents/deepseek-harness/packages/client/ui-session-status/README.zh.md)、[后台任务面板](../../evals/agents/deepseek-harness/packages/client/ui-jobs/src/client/JobsSection.tsx)和[子 Agent 目录](../../evals/agents/deepseek-harness/packages/client/ui-subagent/README.zh.md)。

## 2. 这一回答依据了什么？失败后模型实际试了几次？

| 开发者要回答的问题 | 应查的记录与处理方式 |
| --- | --- |
| 模型没有使用读文件工具，当时它看得见吗？ | 沿日志找到该步骤生效的 `request/header`，其中有模型配置和完整工具声明，包括从未调用的工具。再按当时有效的 `system/message` 和消息历史还原输入。请求头在配置延续时可以复用；往往需要向前查。界面窗口没加载到旧系统消息时，也应补读此前历史。 |
| 同一会话中途换了模型，为什么上下文容量也变了？ | `request/context` 在提供方、模型、窗口容量或系统提示更新方式变化时写入，解释这一步使用哪条路由及其能力。请求头和消息历史用于还原 Harness 组装的逻辑请求。要证明提供方实际收到的 HTTP 字节，还需要对应传输证据。 |
| 同一步等了很久，最终只看到一条成功回答，期间是否遇到过 429？ | 启用重试插件时，失败尝试可保存在 `assistant/attempt` 的内嵌流中。插件先记 `llm/retry`，包含失败和计划等待时间，真正开始下一次尝试前再记 `llm/retry-started`。同一 Step 可有多次提供方请求；用户若在退避期间停止，日志可以只有重试计划。 |
| 半截 Bash 参数出现在流里，这条命令有没有被提交？ | 若提供方以 `max-tokens` 结束本次输出，消息组装器移除该次回复的工具调用块，AgentLoop 在派发前结束该步。可以检查原始流中的片段、组装后的消息和本轮结束原因，区分“开始生成参数”和“提交完整调用”。 |

源码入口见[请求构造](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/agent.ts)、[请求检查视图](../../evals/agents/deepseek-harness/packages/client/ui-conversation/src/client/contract/request-inspection.ts)、[重试记录](../../evals/agents/deepseek-harness/packages/llm/llm-retry/src/index.ts)和[截断时的消息组装](../../evals/agents/deepseek-harness/packages/llm/llm/src/assembler.ts)。

## 3. 出现了写文件调用，文件真的改过了吗？

在原生工具批次里，有三个时刻要分开看。首先，`assistant/message` 可以包含模型提出的写入及其调用 ID。其次，批次调度器记下 `tool/call`，然后才做本次调用的准备和权限检查。最后，`tool/result` 记录交回的结果。**一条 `tool/call` 足以定位这项调用，单靠它无法证明工具主体已经执行或文件已经改变。** [工具批次](../../evals/agents/deepseek-harness/packages/core/tools/src/batch.ts) · [权限与执行流水线](../../evals/agents/deepseek-harness/packages/core/tools/src/pipeline.ts)

| 业务场景 | 怎样还原事实 |
| --- | --- |
| 同一步并发读取两份账单，两个工具都叫 `read` | 按模型给出的 `callId` 配对。结果里的 `source.callId` 指回原调用，正常批次还用 `sourceEventSeqs` 指回开始事件。工具主体可以重叠，批次按模型顺序提交结果；日志里两条结果的先后不足以推断两个读取实际完成的先后。 |
| 页面把一次写入标红，用户担心文件已经改了 | 先查该 ID 的错误类型和结果。权限检查拒绝可发生在工具主体之前，输出校验或执行后策略也可能在写入之后产生错误。后者要查工具回执或文件状态，才能判断是否已经写入。用于界面展示的 `meta` 和模型收到的结果内容也可分别查看。 |
| 用户只看到一次 `run_code`，想知道程序里面读了哪几份账单 | PTC 模式为实际开始的子调用记录 `tool/ptc-dispatch-start`，结算时记录 `tool/ptc-dispatch`。用父调用 ID 找到程序，再用 `subCallId` 配对内部工具名、参数和结果。开发者可以展开这些仅供日志使用的记录；模型历史保留外层调用的结果。 |
| 重启或步骤异常时，历史中有调用却没有结果 | 只有模型提议、缺少开始记录时，恢复逻辑按原 ID 补 `TOOL_NOT_STARTED`。已有开始记录但缺少结果时补 `TOOL_OUTCOME_UNKNOWN`。后者保留外部副作用的不确定性，恢复本身不会重做写入。从中途分叉检查时，还要考虑父会话在截点后可能继续执行。 |
| 工具已成功，某个统计插件处理结果时抛错 | 工具流水线先冻结最终结果，再通知 `tools/result` 观察者；观察者出错会记告警。Session 对已提交事件也逐个通知监听器，隔离同步抛错和异步拒绝。排查统计漏记时，可以回到已经提交的调用与结果。 |

同样是订阅事件，插件所处的位置决定它能做什么。审批策略接入 `tools/pre-execute`，返回值参与这次调用能否执行的决定。统计插件接入 `tools/result`，此时结果已经确定。这也解释了为什么审批出错和报表出错会产生不同的用户结果。[策略与结果通知](../../evals/agents/deepseek-harness/packages/core/tools/src/pipeline.ts)

源码入口见[原生调用与结果配对](../../evals/agents/deepseek-harness/packages/core/tools/src/batch.ts)、[PTC 子调用事件](../../evals/agents/deepseek-harness/packages/core/tool-registry-ptc/src/types.ts)、[中断和分叉修复](../../evals/agents/deepseek-harness/packages/core/session/src/repair.ts)和[Session 提交与观察者通知](../../evals/agents/deepseek-harness/packages/core/session/src/index.ts)。

## 4. 为什么这一轮这么慢，token 又花到哪里去了？

| 看到的现象 | 统计口径与解释 |
| --- | --- |
| 账单核对等了 30 秒，想分清在等模型还是工具 | Trajectory 按轮和步骤展示模型、工具及压缩记录。会话统计从 `step/start` 到组装好的助手消息计模型耗时，从首个非空增量看首 token 延迟，按调用 ID 从 `tool/call` 到 `tool/result` 计工具耗时。后者包含准备、等待和结算；并发工具的时间可重叠，相加可能超过用户实等时间。 |
| 页面只加载了最近几轮，想知道整个会话跑了多少步 | 启用 `sessionStats` 时从完整会话日志累计，按 `step/end` 计已结束步骤，包含失败或取消的步骤。界面可在全会话统计不可用时使用已加载窗口的统计。比较两个数字前，先确认它们覆盖同一范围。 |
| 一轮有重试，用户想知道总用量，面板某一栏却没有值 | 逐轮用量按提供方报告的尝试汇总。生命周期不齐、缺少必要用量或总数矛盾时，无法给出精确整轮值。只有参与尝试都报告了相应分项，才展示缓存、推理等可选合计。空白表示证据不足，不能按零计入比较。 |
| 上下文占用接近窗口上限，摘要后下降了，累计消费也会减少吗？ | 上下文压力衡量当前请求要装入的内容。输入发生变化时可以按路由和内容估算；适用时可使用提供方回报的用量作为依据。历史消费属于已经发出的请求，摘要调用本身也可能报告用量。核算整次任务时，应说明是否把独立摘要请求计算在内。 |

源码入口见[轨迹时间视图](../../evals/agents/deepseek-harness/packages/client/ui-trajectory/src/client/timeline.ts)、[全会话计数与耗时](../../evals/agents/deepseek-harness/packages/session/session-stats/src/projection.ts)、[精确逐轮用量](../../evals/agents/deepseek-harness/packages/llm/token-meter/src/turn-usage.ts)和[上下文压力估算](../../evals/agents/deepseek-harness/packages/llm/token-meter/README.zh.md)。

## 5. 刷新、断线或压缩以后，还能查到当时发生了什么吗？

| 业务场景 | Harness 怎样处理 | 证据边界 |
| --- | --- | --- |
| 浏览器断线时模型还在回答，重连时正好又来了新消息 | Web 的 `follow` 先注册监听并缓冲新事件，再取带游标的历史快照。快照之后只交付尚未覆盖的增量；请求实时输出时，另外返回当前助手流的基线。 | 同一事件按序号识别，缺号会报错。普通历史跟随默认可以只读打开，查看冷会话无需重新启动 Agent。 |
| 两个浏览器打开同一长会话，希望看到相同的待办与统计 | 投影插件从已提交事件计算当前值。快照给出各值共同反映到的 `asOfSeq`，客户端据此和历史对齐。刷新页面可重取投影。 | 待办和统计有可重建的来源。Web 已读提醒则由宿主内存维护，同一宿主运行期间可跨客户端共享，宿主重启后会丢失。 |
| 用户记得早先提供过一个编号，摘要后模型却答不上 | 原始事件仍按序保留；构造模型历史时按替换范围选用仍生效的内容。查询可以追到哪个事件被替换、替换它的记录以及当前生效的消息。 | 查“用户说过什么”要读原始日志，查“回答前还能看到什么”要看该步的有效历史。两个问题可以得到不同答案。 |
| 浏览器曾显示完整回答，宿主进程重启后却查不到 | Session 核心先在内存接受事件。跨进程保留依赖持久化后端；`flush` 等待参与的监听器全部结算，参与者失败会向调用方报告。 | 屏幕出现消息、会话内已提交、持久化刷新成功是三个不同的检查点。判断能否从磁盘恢复，要确认运行配置以及实际写入情况。 |
| 聊天页少了一段文字，开发者要判断是模型漏答还是界面漏画 | 启用会话数据诊断后，可在“原始数据”展开助手流的分片，再对照“对话分组”定位到聊天节点。若问题转向宿主调用或插件装配，另一个实验性运行时检查器可查看 Host 的 fetch、Console 和 Cordis 插件树。 | 某个分片已记录但页面未呈现，就有了检查显示层的起点。宿主网络采集有保留窗口和正文长度限制，事后能看到的范围取决于当时的配置。[会话数据诊断](../../evals/agents/deepseek-harness/packages/experimental/session-inspector/README.zh.md) · [宿主诊断](../../evals/agents/deepseek-harness/packages/experimental/inspector/README.zh.md) |
| 支持人员要复盘昨天的任务，用户希望同时提供子任务和附件 | 可先用会话查询按会话、事件类型、序号或文本定位，再读上下文。Web 可复制 Markdown 便于阅读，或导出含主会话日志、子 Agent 后代日志及引用附件的 ZIP；普通 fork 和侧栏独立对话不在这一导出范围内。 | 查原始顺序、调用关联和分片应使用日志。需要带排名的全文搜索时还要装配相应搜索后端。 |

源码入口见[重连快照与增量](../../evals/agents/deepseek-harness/packages/api/session-controller/src/web/controller.ts)、[顺序校验](../../evals/agents/deepseek-harness/packages/api/session-controller/src/history/listener.ts)、[会话投影](../../evals/agents/deepseek-harness/packages/session/session-projection/src/index.ts)、[原始事件与替换关系](../../evals/agents/deepseek-harness/packages/session-query/session-query/src/tracing.ts)、[持久化接口](../../evals/agents/deepseek-harness/packages/session/session-persistence/src/index.ts)和[日志导出](../../evals/agents/deepseek-harness/packages/session-query/session-log-export/src/archive.ts)。

## 6. 本地轨迹完整，为什么远端监控可能看不到？

| 运维或支持遇到的场景 | 哪条路径负责，怎样解释结果 |
| --- | --- |
| 用户提交一次负反馈，希望用当时的上下文排查 | 会话 OpenTelemetry（OTel）后端在 `FEEDBACK_ONLY` 模式下，由本会话新提交的显式反馈触发按需捕获，授权范围截至该反馈事件。之后的新事件要等下一次反馈。选择 `DISABLED` 时，该后端不建立传输。 |
| 日志里有账单内容，部署方只希望上报经过处理的数据 | 会话遥测复制事件，然后让部署方注册的规则处理外发副本。没有规则时内容可原样外发；规则抛错时该条被拦下，后续事件可继续处理。本地权威记录保留原内容。 |
| 监控端少了一段，用户却正常收到答案 | 遥测交给后端后可以批量发送。交接游标标记“已交给后端”，远端是否收到仍需远端证据；退出或崩溃可能丢失待发数据。先用本地会话序号定位缺口，再查发送告警。远端缺行无法证明业务调用没有发生。 |
| 用户没有点反馈，使用官方模型 API 时仍看到上传 Session 日志的设置 | 官方 DeepSeek 请求扩展是独立通道。启用时随符合条件的模型请求携带上次接受位置之后的一段日志，收到 HTTP 2xx 后记录已接受到的 `throughSeq`。尚未确认的区段可在后续请求重送；关掉反馈 OTel 与关掉官方请求扩展各自生效。 |
| 运维只想统计某项产品功能被使用了几次 | 产品遥测由应用显式提交选定的事件，通过独立通道发送。仅挂载 OTel 服务不会自动采集整段对话。若要回答某个用户具体运行了哪条 Bash 命令，仍需对应会话的工具记录。 |

源码入口见[会话遥测复制与交接](../../evals/agents/deepseek-harness/packages/session/session-telemetry/src/coordinator.ts)、[反馈授权](../../evals/agents/deepseek-harness/packages/session/session-telemetry-otel/src/index.ts)、[按会话批量发送](../../evals/agents/deepseek-harness/packages/session/session-telemetry-otel/src/batch.ts)、[官方请求日志扩展](../../evals/agents/deepseek-harness/packages/session/session-log-deepseek/src/index.ts)和[产品使用事件](../../evals/agents/deepseek-harness/packages/host/product-telemetry-otel/src/index.ts)。

## 7. 用 Marathon 的真实轨迹走一遍

以下三例来自同一次 `marathon:0` 运行。评测使用 DeepSeek Harness `2e39e70496aa02986ca6a820c5d497e816b69d7e`。这些归档可以核对步骤、工具、压缩和用户结果；有关 Web 重连与外发遥测的规则来自前述固定版本的源码。[运行身份](../../.tmp/marathon-20261123-run/plan.json) · [公开用例及评分记录](../problems/marathon/marathon-0.md)

| 要判断什么 | 实际看到了什么 | 可以得出什么结论 |
| --- | --- | --- |
| 第 143 轮 Go 练习里，三个同名 Bash 调用会不会串起来？ | 共 4 个模型步骤。三次 `bash` 的开始序号分别为 2523、2528、2533，对应结果分别为 2524、2529、2534。每份结果既引用同一个调用 ID，也指回自己的开始序号。轮次以 `completed` 结束。 | 可以逐项还原哪份输出来自哪条命令。`completed` 说明该轮正常结束，代码是否通过题目仍要看上游评分。[第 143 轮轨迹](../../.tmp/marathon-20261123-run/deepseek/turn-143.json) |
| 第 208 轮的 token 数突然下降，是计数丢了吗？ | 两次相邻主模型请求的输入（含缓存读取）从 799,829 降至 181,350 tokens。中间确有压缩开始、摘要和结束三类事件；摘要请求自身报告了 629,348 个总 tokens。 | 新请求装入的上下文变短，同时发生了一次有消耗的摘要请求。只加主模型请求会漏掉这笔用量。[第 208 轮轨迹](../../.tmp/marathon-20261123-run/deepseek/turn-208.json) |
| 第 212 轮答错编号，是早先从没拿到，还是后来丢失？ | 第 122 轮答复含正确值。第 208 轮压缩替换了两条含值的事件，摘要未保留该值。第 212 轮没有调用工具，答复缺值，官方探针计 0 分。 | 将原始记录、压缩后的有效历史和评分放在一起，可以定位事实在哪一步退出了模型上下文。仅看最终回答无法做出这个判断。[原始答复](../../.tmp/marathon-20261123-run/deepseek/turn-122.json) · [末轮轨迹](../../.tmp/marathon-20261123-run/deepseek/turn-212.json) · [探针评分](../../.tmp/marathon-20261123-grader-preflight/deepseek-probes.json) |
