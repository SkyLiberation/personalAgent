# DeepSeek Harness 怎样接回会话，崩溃后又能恢复到哪里？

用户让 Agent 生成对账报告。屏幕上刚出现“正在写报告”，页面就断开了。再次打开时，刚才的 Agent 还在工作吗？报告已经写入了吗？**前者要查活跃实例，后者要结合已保存的工具结果和文件本身判断。** 用户看到的是同一个对话窗口，但浏览器断线和宿主重启需要不同的处理。

本文依据本仓库 `evals/agents/deepseek-harness` 的 `841f76d3c51966375ebed9b25512ebce4ac02079`。核心 Session 在内存中维护按序追加的事件。跨进程恢复需要装配持久化后端，Web 页面读写和语义检查点分别由对应插件提供。[会话实现](../../evals/agents/deepseek-harness/packages/core/session/src/index.ts) · [持久化句柄契约](../../evals/agents/deepseek-harness/packages/session/session-persistence/src/handle.ts)

## 1. 用户说“接着刚才的做”，是接回谁？

| 用户操作与现场 | Harness 的处理手段 | 接下来会发生什么 |
| --- | --- | --- |
| 刷新浏览器，宿主和 Agent 仍在运行 | 历史接口能按事件位置取一页记录，实时订阅接收后续事件。两种读取都可以被动进行。需要发送新输入时，会话控制器按 Session ID 查找现有 Agent。 | 页面可以重建进度并接回原工作。刷新页面本身没有重提任务或再次调用工具的效果。 |
| 宿主重启后，只打开上次对话看看 | 冷读取用只读句柄取得已持久化历史。如果末轮没有闭合，查询层可在内存中补齐用于展示的结束事件，并保留实际持久化事件数。 | 能看到一次完整可解释的中断记录。只读查看不会把这些补项写回，也不会启动模型。 |
| 宿主重启后，用户要继续工作 | 需要运行 Agent 时，控制器针对同一普通会话合并并发恢复请求。循环先取得写句柄，再读历史、持久化必要的尾部修复，并构造新的活跃实例。 | 会话身份和已保存历史延续。下一次工作从已恢复状态及可处理输入出发，旧进程中尚未结束的模型流或 Shell 调用没有可恢复的执行栈。 |
| 两个页面同时要求续做同一会话 | 控制器优先复用已发布的实例，持久化契约还限制同一进程内对该 Session 的活跃写句柄。 | 多个页面可以观察同一任务。另一个写者不能把仍在运行的轮次误判为已崩溃并替它补结尾。 |

“查看”与“继续”的差别可以直接从入口追踪。历史控制器提供被动快照和订阅，Agent 控制器负责解析或恢复写者。若部署只用了内存 Session，进程退出后便没有可供上述冷读取的日志。[历史与订阅](../../evals/agents/deepseek-harness/packages/api/session-controller/src/history/controller.ts) · [普通会话恢复入口](../../evals/agents/deepseek-harness/packages/api/session-controller/src/agent.ts) · [只读冷加载](../../evals/agents/deepseek-harness/packages/session-query/session-query/src/cold-read.ts) · [写恢复入口](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/index.ts)

## 2. 一次写报告在日志里留下哪些事实？

以“把十一月差额写入报告”为例。Session 为事件分配递增序号 `seq`。工具调用 ID 则用于识别同一次调用，两者回答不同的问题。

| 记录 | 对应业务事实 | 可以据此得出什么结论 |
| --- | --- | --- |
| `agent/inbox/spliced`、`user/message` | 前者记录排队或领取等队列变化，后者记录接纳进历史的消息。 | 能区分用户已提交任务和请求历史中已包含任务。消息领取的详细时序见[循环篇](agent-loop.md)。 |
| `assistant/message` 内含工具调用块 | 模型提出了写入请求，给出调用 ID 和参数。 | 能查出模型想写什么。此时还没有工具开始或文件变动的证据。 |
| `tool/call`、`tool/result` | 前者记录调用开始，后者以相同调用 ID 记录 Harness 得到的返回值或错误。 | 两次调用同名工具仍可配对。若业务问题是“磁盘内容最终是什么”，还需核对结果含义或实际文件。 |
| `step/end`、`turn/end` | 记录一个步骤和一轮工作的控制边界，轮次另有结束原因。 | 能区分正常完成、主动取消、失败和恢复补记的中断。单独的 `step/end` 无法证明用户要求的报告已生成。 |

模型下一次使用的消息历史从日志派生。页面可以展示进度，调查者可以查原始调用，模型读取的历史则服从当前消息投影。比如压缩替换了一段旧对话，源事件仍然保留。有关模型实际看到的内容见[上下文篇](context.md)。[会话事件与消息投影](../../evals/agents/deepseek-harness/packages/core/session/src/surface.ts) · [工具结果记录](../../evals/agents/deepseek-harness/packages/core/tools/src/batch.ts)

## 3. 页面看到了进度，这条记录一定扛得住断电吗？

Session 接受一条事件后，活跃进程即可读取。持久化后端另外负责把事件按序写出去。按句柄契约，完成 `flush()` 是可依赖的持久性边界，写句柄正常关闭也要排空待写内容。采用本地 JSONL 后端时，每个真正写出的批次会同步到盘，但 Session 接受事件与后台批次写出之间仍可能有间隔。[持久化约定](../../evals/agents/deepseek-harness/packages/session/session-persistence/README.zh.md) · [JSONL 写入行为](../../evals/agents/deepseek-harness/packages/session/session-persistence-jsonl/README.zh.md)

部署装配 `session-checkpoint-policy` 时，会额外把三个业务时刻变成写入屏障。

| 何时刷新 | 为什么选择这里 | 刷新失败的影响 |
| --- | --- | --- |
| 下一步进入请求准备之前 | 先保存上一步已经得到的回答和工具结果。 | 本次步前处理失败，不能带着尚未确认保存的上一步结果继续正常发请求。 |
| 带有活跃 Session 的模型请求即将交给下游适配器时 | 让本次已经记录的请求输入先持久化。 | 下游模型调用不会由这条路径发出。 |
| 顶层工具已记录开始，工具主体即将执行时 | 尽量避免外部写入已经发生，连对应的调用开始记录都找不到。嵌套执行复用外层调用边界。 | 刷新失败会阻止进入工具主体。即使刷新成功后才崩溃，也只能证明已有开始记录，仍需结果确认写入结局。 |

这个插件给“下一次外部动作”加上了先后次序。写报告和保存 `tool/result` 依然是两个动作，因此恢复逻辑必须能表达“结局未知”。[检查点实现](../../evals/agents/deepseek-harness/packages/session/session-checkpoint-policy/src/index.ts)

## 4. 崩溃发生在工具调用的哪一刻，为什么会改变重试决定？

恢复端只修复尚未闭合的末轮。先为其未闭合步骤中的悬空调用补错误结果，再按需要补 `step/end` 和标有 `interrupted` 的 `turn/end`。已经配对的结果和已经结束的轮次保留原样。

| 重启时能读到的最后事实 | 恢复如何处理 | 以报告写入为例 |
| --- | --- | --- |
| 末轮已正常结束 | 不生成中断补项。 | 可以展示原来的报告结果，用户再提要求时开启新工作。 |
| 模型提出写入，尚无对应 `tool/call` | 为该 ID 补 `TOOL_NOT_STARTED`，文字说明中断发生在 Harness 记录开始之前。 | 在原会话的崩溃恢复场景，仍需要这项工作时可以重新提出。该错误描述的是可见日志边界。 |
| 已有 `tool/call`，没有同一次调用的 `tool/result` | 补 `TOOL_OUTCOME_UNKNOWN`，并引用原开始事件。 | 文件可能已写入。可先读文件或查业务记录。追加操作若盲目重做，可能把同一笔差额写入两次。 |
| 工具结果已保存，宿主来不及结束步骤或轮次 | 原结果保留，仅补缺失的控制边界。 | 已有的读取或写入结果可供后续步骤使用，恢复本身无需重做工具。 |

上游有一个可逐项复查的恢复用例。输入只含序号 0 至 3 的轮次开始、步骤开始、模型提议、工具开始。恢复后序号 4 是引用序号 3 的“结局未知”结果，5 和 6 分别闭合步骤和轮次。这个用例校验的是如何诚实地表示未知结局，没有断言 Shell 操作成功。[尾部修复算法](../../evals/agents/deepseek-harness/packages/core/session/src/repair.ts) · [恢复用例](../../evals/agents/deepseek-harness/packages/core/agent-loop/tests/resume.spec.ts)

## 5. 两次崩溃都没有助手回复，为什么只有一次把原问题放回队列？

假设用户的消息刚从待办队列消失。恢复端要看驱动器是否已经为这条消息开过步骤，而不能仅凭界面没有回复就重新投递。

| 中断位置 | 恢复端能做什么 |
| --- | --- |
| 已领取输入，还没有 `step/start` | 若持久化日志留下了这批领取、队列没有被明确清空，原会话恢复会把未开步的领取项按原顺序放回 `next-turn` 队首，跳过已经在队列里的同 ID 消息。 |
| 已有 `step/start`，但模型请求准备失败或还未来得及产生回复 | 步骤开始已经结算领取，普通恢复不会仅凭缺少回复把原消息再次入队。要判断模型是否收到输入，还应查 `user/message` 和后续请求记录。 |
| 用户点击停止时明确清空了排队工作 | 队列取消本身有持久事件。恢复出来的队列反映用户此前的撤回决定。 |

因此，重新打开会话能找回**有日志依据的队列和历史**。是否会继续产生工作，取决于还有什么输入或新的唤醒，以及当时已经越过哪条边界。[收件箱投影与领取恢复](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/inbox.ts) · [领取结算用例](../../evals/agents/deepseek-harness/packages/core/agent-loop/tests/inbox-settlement.spec.ts)

## 6. 从昨天的分析分个支，原来的会话和文件会怎样？

用户想保留“按付款日统计”的分析，再从更改统计口径之前试一次“按开票日统计”。分叉（fork）创建独立会话，继承截至指定事件序号的日志前缀，包含截点本身。未指定截点时，核心 Session 使用源会话当时的最后一个事件。子会话记录继承边界，之后父子各自追加历史。[分叉入口](../../evals/agents/deepseek-harness/packages/core/session/src/index.ts) · [分叉历史构造](../../evals/agents/deepseek-harness/packages/core/session/src/fork.ts)

分叉点如果恰好落在“模型说要写报告，工具还没返回”，子会话也需要完整可用的历史。它以 `forked` 闭合继承来的未完轮次，并为悬空调用补相应结果。**即使分支里没有工具开始记录，父会话也可能在截点之后完成写入。** 分叉复制的是对话历史的前缀，操作过的目录和外部系统仍有自己的状态。要在同一目录继续写，先看报告是否已经存在。子会话也不会接管父会话已领取但尚未开步的那批工作。[分叉边界用例](../../evals/agents/deepseek-harness/packages/core/session-store/tests/fork.spec.ts) · [分叉时的收件箱结算](../../evals/agents/deepseek-harness/packages/core/agent-loop/tests/inbox-settlement.spec.ts)
