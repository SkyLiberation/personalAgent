# DeepSeek Harness 怎样发起一次模型调用，什么时候会再调一次？

用户上传一份账单和一张付款截图，要求“找出金额对不上的交易”。Agent 可能先问模型该读哪份文件，执行读取，再把明细交给模型核对。若模型服务中途限流，刚才那一步就可能请求两次；若会话过长，生成摘要还要另发一次请求。同一句用户提问，这三种模型调用的输入、结果和失败处理都不同。

第 1 至 6 节依据本仓库 `evals/agents/deepseek-harness` 的固定版本 `841f76d3c51966375ebed9b25512ebce4ac02079`。默认 AgentLoop 决定何时发起主对话请求、何时执行工具；`ctx.llm` 按提供方和模型准备调用；适配器把消息翻译成目标 API 的协议。重试、自动压缩、图片卸载和会话标题各由相应插件提供。第 7 节给出可核对的运行记录与协议样例。[默认循环](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/agent.ts) · [模型调用服务](../../evals/agents/deepseek-harness/packages/llm/llm/src/index.ts)

## 1. 用户选了哪个模型，这次就一定发给它吗？

同一会话可以有多轮对话（Turn）。例如，用户要求核对金额，模型先提出读取文件，拿到结果后再作答，这就是同一轮的两个步骤（Step）。**路由在步骤准备时选定，具体适配器和参数在每次请求尝试前绑定。** 这两个时刻决定了中途切模型和修改部署配置何时生效。

| 业务场景 | Harness 怎样处理 | 实际结果 |
| --- | --- | --- |
| 同一套 Agent 在一个部署用官方 DeepSeek，在另一个部署用公司网关 | 通过 `provider` 和 `model` 选择路由。DeepSeek 路由使用 Messages 适配器；pi-ai 插件可以按配置接入其他提供方或兼容网关，负责端点、协议及模型目录。 | 主循环仍然提交统一的消息和工具声明。常规适配器路径找不到提供方时报 `NO_ADAPTER`；pi-ai 路由找不到配置的模型时报 `UNKNOWN_MODEL`。 |
| 设置页要列出公司网关提供的模型，点“获取可用模型”会不会改动当前会话？ | pi-ai 已收录的提供方可以直接查本地目录。对未收录、且支持列举模型的网关，插件按目标协议查询端点。 | 返回的是供用户采用的候选项。发现模型、保存路由配置、为当前会话选择模型是三次不同的操作。[模型发现](../../evals/agents/deepseek-harness/packages/llm/llm-pi-ai/src/discovery.ts) |
| 正在用模型 A 读十一月账单，用户把本会话切到模型 B | `agent.model.select()` 将新选择写入会话。已开始准备的 Step 保留 A，下一个尚未准备的 Step 才取 B。普通恢复从会话记录取出已有选择。 | B 可以在同一轮读取 A 已经取得的工具结果。用户无需为切换模型重发原问题。 |
| 用户选了“高推理强度”，新模型只支持其中一部分档位 | `prepareCall` 查所选模型的能力。省略强度时采用该适配器提供的默认值；显式选择了不支持的档位时，返回 `UNSUPPORTED_REASONING_EFFORT`。 | 请求准备阶段就能指出具体配置问题。换路由后，旧路由填入的默认强度和输出上限可以按新路由重新解析。 |
| 管理员在一次请求准备好之后更换了网关配置或重载了适配器 | 准备好的调用绑定当时的适配器注册和有效配置，只能派发一次。下一次尝试重新准备调用。 | 进行中的请求不会一边使用旧端点的图片能力，一边把数据发给新适配器。 |
| 官方账号可以使用，API Key 路由的密钥却缺失 | `deepseek-account` 走账号授权，`deepseek-official` 走指定的 API Key。两条路由分别解析凭据。 | 选中缺少密钥的官方路由时，调用报告凭据问题。另一个账号已登录也不会让这次请求自动改用该账号。 |

源码入口见[会话模型选择](../../evals/agents/deepseek-harness/packages/core/agent/src/model-selection.ts)、[请求准备与一次性派发](../../evals/agents/deepseek-harness/packages/llm/llm/src/index.ts)、[pi-ai 路由](../../evals/agents/deepseek-harness/packages/llm/llm-pi-ai/src/adapter.ts)、[官方密钥](../../evals/agents/deepseek-harness/packages/llm/llm-deepseek-api-key/src/index.ts)和[账号授权](../../evals/agents/deepseek-harness/packages/llm/llm-deepseek-account/src/index.ts)。

## 2. 下一次请求到底带了哪些话、哪些工具？

| 业务场景 | 处理手段与模型可见结果 |
| --- | --- |
| 用户在模型读取账单途中补充“只核对十一月” | 当前请求已经发出。面向下一步的补充先进收件箱，步骤接纳时才写入会话消息。Loop 据该时刻的有效历史、系统指令、本步工具声明和请求配置构造并冻结逻辑请求。要判断补充要求从哪次调用起生效，可以定位它首次进入哪个 Step。 |
| 同一步收到限流反馈，要重新发；会不会把用户的问题添加两遍？ | 一个 Step 只在第一次尝试时提交领取的用户消息。重试沿用该步的模型选择和工具声明，重新准备调用、读取有效历史。如果中间完成了压缩，下一次尝试会带上新摘要。两次尝试可以属于同一步，输入也可以有据可查地变化。 |
| 装入新的账单工具，目标模型却不支持在对话中途增加工具 | Loop 保存当前完整声明，工具名增减另记入会话。支持增量更新的路由可按能力发送历史增减；只支持新增的路由遇到移除时重建声明基线；不支持更新的路由直接使用当前声明。 |
| 插件在会话中更新系统指令，两种模型 API 对 system 消息的要求不同 | 以 DeepSeek Messages 为例，声明 `systemPromptUpdate: in-history` 的模型可在相应历史位置接收后续指令；未声明该能力时，适配器将仍有效的系统文本合并到顶层 system 字段。应用可以还原同一份逻辑历史，两种路由实际发送的 JSON 可以不同。 |
| 将带推理记录的会话切换模型，再接着上一轮的工具结果工作 | 通用层过滤不属于目标适配器的专用回放元数据。DeepSeek Messages 还检查模型身份，避免把旧模型的思考签名带到新模型。原会话中的文本、工具调用及结果保留，适配器按目标协议重新表示。 |

这里有两个值得分别查的问题。“那一刻模型可用哪些工具”看生效的 `request/header` 和步骤绑定；“模型依据什么内容做决定”再看当时有效的会话消息。单看工具清单无法还原输入，把整个原始日志直接拼成提示词也会带进已被摘要替换的内容。[主请求组装](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/agent.ts) · [工具声明的协议转换](../../evals/agents/deepseek-harness/packages/llm/llm/src/content.ts) · [Messages 序列化](../../evals/agents/deepseek-harness/packages/llm/llm-deepseek/src/serialize.ts) · [回放元数据检查](../../evals/agents/deepseek-harness/packages/llm/llm-deepseek/src/replay.ts)

## 3. 用户上传账单和截图，模型实际收到了什么？

| 用户给了什么 | 处理手段 | 对本次业务的影响 |
| --- | --- | --- |
| 一份 CSV 账单，希望核对每一行 | 普通文件引用在发给模型前变成文本，说明文件名、大小、摘要标识，以及执行环境可用时的只读路径。无法映射路径时，文本会说明这一限制。 | 仅上传文件不会让整张表进入提示词。模型需要调用可用工具读出明细，才能据此核对。 |
| 一张付款截图，当前路由明确只支持文本 | 模型调用服务为图片生成文本占位。用户消息和工具结果里的图片都适用，原始附件仍保留。 | 模型能知道有这张图，不能据占位说明读出截图里的金额。 |
| 同一张截图交给视觉模型 | 适配器准备符合该路由尺寸和编码约束的图片版本。DeepSeek Messages 可使用 Files API 的文件 ID 或内联图片；在文件解析失败且符合内联预算时，可用内联方式重建请求。 | 视觉模型能收到实际图像。一次逻辑调用还可能包含准备图片的 HTTP 操作，因此图片上传次数和模型步骤数要分别计算。 |
| 历史里积累了几十张截图，视觉路由容纳不下 | 路由按保留图片的数量或字节检查预算，超出时报 `IMAGE_OFFLOAD_REQUIRED`。已装配图片卸载插件时，它记录需要从输入中省略的最早图片出现位置，再请求重试。 | 重建后的请求用占位文本代表这些旧图，近期保留的图仍可参与判断。可以从会话记录查出具体哪次出现被省略。 |

源码入口见[文件句柄与文本模型的图片占位](../../evals/agents/deepseek-harness/packages/llm/llm/src/content.ts)、[图片预算](../../evals/agents/deepseek-harness/packages/llm/llm/src/request-images.ts)、[DeepSeek 图片传输](../../evals/agents/deepseek-harness/packages/llm/llm-deepseek/src/adapter.ts)和[图片卸载后的重试](../../evals/agents/deepseek-harness/packages/compaction/compaction-image-offload/src/index.ts)。

## 4. 模型边生成边返回，何时能显示，何时能执行？

| 一次请求怎样结束 | Harness 怎样处理 | 下一步会发生什么 |
| --- | --- | --- |
| 模型正在解释差异，最后正常输出一段文字 | 适配器把提供方的流式事件转换为内容块开始、增量、结束和最终原因。界面可先显示增量；Loop 随后提交组装好的助手消息以及提供方报告的用量。 | 对于没有工具调用的正常回复，步骤请求收尾。若没有后续输入或插件要求继续，用户收到本轮回答。 |
| 模型先说“我来核实金额”，接着分几段生成读取参数 | 工具名和参数增量先由组装器收集。完整回复提交后，Loop 提取工具调用，再交给本步绑定的工具批次。 | 工具结果按原调用 ID 回到历史。通常下一步模型消费这些结果再决定；可结束本轮的工具按自己的规则收尾。 |
| 单次输出达到 `maxTokens`，最后停在半个工具参数上 | 在 `max-tokens` 结束原因下，组装器从本次助手消息移除全部工具调用块，即使其中某个块看起来已经完整。Loop 在派发前返回对应结束原因。 | 此次生成的工具调用均不会执行。`maxTokens` 约束单次输出。这个版本的默认 AgentLoop 没有按一轮累计输入加输出停止工作的 token 上限。 |
| 用户看到一半点击停止；另一次则是服务端在流中拒绝作答 | 用户取消时，Loop 可保留已收到且可用的文本或推理前缀，标记为 `interrupted`，省略待派发工具。DeepSeek Messages 的流式拒答则报告 `CONTENT_REFUSED`，可先报告已消费用量，将该次失败留在尝试记录中。 | 用户停止后的可保留前缀可以进入历史；服务端拒答时，已流出的片段不会变成一次成功的助手回答。 |

源码入口见[流式尝试](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/assistant-stream.ts)、[Messages 流翻译](../../evals/agents/deepseek-harness/packages/llm/llm-deepseek/src/translate.ts)、[截断与中断时的内容组装](../../evals/agents/deepseek-harness/packages/llm/llm/src/assembler.ts)和[回复结算与工具派发](../../evals/agents/deepseek-harness/packages/core/agent-loop/src/agent.ts)。

## 5. 调用失败，应该再发一次，还是先改变输入？

| 失败场景 | 谁处理，按什么条件继续 |
| --- | --- |
| 提供方暂时限流或超时 | 适配器区分 `RATE_LIMIT`、`TIMEOUT` 等失败。挂载重试插件的主循环在同一 Step 内按路由策略退避。默认 normal 模式对指定错误最多额外尝试 5 次；服务端要求的等待时间在策略范围内时采用该值。显式选择 always 模式时，尝试次数可以不设上限。 |
| 服务端返回空回答，或者工具参数格式出错 | 正常停止却没有内容块可归为 `EMPTY_RESPONSE`，默认可重试。非法参数要看发生在哪一层。pi-ai 对完整响应中的非法工具参数报 `INVALID_TOOL_ARGUMENTS`，默认可重试；DeepSeek Messages 收到无法解析的工具输入 JSON 时可报 `MALFORMED_RESPONSE`，不在默认重试集合。已经解码且只违反工具业务字段约束的参数，由工具返回错误交给模型修正。 |
| 请求因密钥无效、账号额度耗尽或服务端要求等待过久而失败 | 官方 Messages 适配器区分认证失败、账户额度和临时限流。默认 normal 策略不对 `AUTH` 或 `QUOTA` 反复发送。对限流，若 `Retry-After` 超出允许等待上限，该策略把处理交给其他恢复逻辑；无人接手时本轮报告失败。 |
| 正在退避，用户点击停止 | 插件先记录 `llm/retry` 和预计延迟，等完且仍获准才记录 `llm/retry-started`。用户在等待期间取消时，只有重试计划，下一次尝试没有开始。 |
| 历史里已经有大量账单明细，下一次问模型可能接近窗口上限 | 启用自动压缩时，插件在 Step 开始前检查上下文压力。阈值同时考虑窗口比例、给输出预留的空间和额外余量；越过阈值后优先处理较旧、可完整替换的历史区段，保留近期消息。运行中可以先看到一次摘要调用，随后才是用户任务的下一次主调用。[阈值计算](../../evals/agents/deepseek-harness/packages/compaction/compaction-basic/src/config.ts) |
| 提供方明确报告输入超出上下文窗口 | 启用自动压缩时，压缩插件选取能保持工具调用与结果配对的旧历史区段，尝试用摘要替换。确认有效历史已经改变后，才准许重新发送主请求。普通重试次数与这类溢出恢复各有自己的限额。 |
| 用户从大窗口模型切到小窗口模型，新模型可能连第一条请求也装不下 | 压缩插件在目标步骤发出前按**新模型的容量**估算。需要摘要时，默认由**最近一次给出助手回复的模型**生成；显式的摘要路由优先。若切换检查失败，报告 `MODEL_SWITCH_COMPACTION_FAILED`，尚待接纳的输入可返回队列。 |

普通重试不会另开一轮，也不会重复派发上一步已经完成的工具。它重新发起的是模型请求，可能再次产生输入费用。直接使用 `ctx.llm.stream()` 的辅助调用没有 AgentLoop 的这层退避机制，其调用方自行处理失败。[重试策略默认值](../../evals/agents/deepseek-harness/packages/llm/llm/src/retry-policy.ts) · [重试与取消](../../evals/agents/deepseek-harness/packages/llm/llm-retry/src/index.ts) · [官方错误分类](../../evals/agents/deepseek-harness/packages/llm/llm-deepseek/src/transport.ts) · [pi-ai 响应分类](../../evals/agents/deepseek-harness/packages/llm/llm-pi-ai/src/stream.ts) · [溢出与切换恢复](../../evals/agents/deepseek-harness/packages/compaction/compaction-basic/src/index.ts)

## 6. 除了给用户回答，还有谁会调用模型？

| 业务场景 | 输入从哪里来，结果用在哪里 |
| --- | --- |
| 长会话需要为下一步腾出空间 | 摘要器取选中的历史，附上摘要指令，以 `purpose: compaction` 和独立输出上限直接调用模型。只有合格的摘要文本可进入替换消息；摘要里提出的工具调用不会执行。摘要本身被截断或没有有效文本时，该次摘要不能作为完整检查点提交。 |
| 聊天侧栏需要一个简短标题 | 启用首条用户消息标题插件时，标题生成器用所选用户消息构造专用输入；执行器按标题路由、输入字节、输出 token 和截止时间控制一次 `session-title` 调用。标题服务解释结果，主对话继续使用自己的消息历史。 |
| 一个报表显示“本轮 3 个模型步骤”，另一个报表显示 4 次生成 | 步骤属于主循环。重试可以在同一步内增加尝试；摘要等辅助请求可独立产生用量。排查时按用途、步骤和尝试记录对账。判断当前请求还能装下多少内容，则看窗口压力估算。 |

源码入口见[摘要请求与返回值筛选](../../evals/agents/deepseek-harness/packages/compaction/compaction-basic/src/summarizer.ts)、[摘要替换条件](../../evals/agents/deepseek-harness/packages/compaction/compaction-basic/src/region.ts)、[标题调用](../../evals/agents/deepseek-harness/packages/session/session-title-llm/src/index.ts)、[首条用户消息标题策略](../../evals/agents/deepseek-harness/packages/session/session-title-first-prompt-llm/src/index.ts)和[步骤与用量的观测口径](observation.md)。

## 7. 用实际记录区分三种“又调用了一次模型”

| 用例与证据性质 | 可以逐项核对的调用过程 | 这次为什么多调用 |
| --- | --- | --- |
| Marathon 第 143 轮，真实模型运行 | Go 蛋白质翻译题中，模型依次请求读取题目与测试、读取剩余测试、写入实现并运行测试，然后用第四次响应给出总结。四个主响应的结束原因依次为 `tool-calls`、`tool-calls`、`tool-calls`、`stop`。 | **消费新的工具结果。** 后三步都能使用前一步的结果。每次输出上限为 32,768 tokens，四次请求的输入和输出合计 2,342,946 tokens，该轮正常结束。[第 143 轮原始轨迹](../../.tmp/marathon-20261123-run/deepseek/turn-143.json) |
| 仓库的空响应样例，人工编写的协议快照 | Turn 1、Step 1 先有失败的 `assistant/attempt`，错误码为 `EMPTY_RESPONSE`，随后出现同一重试 ID 的计划、开始记录和一条成功助手消息。整个过程只有一对步骤开始与结束。 | **重做未成功的模型尝试。** 它展示同一步的记录形态，不能用来估算线上空回答率。[快照声明](../../evals/agents/deepseek-harness/snapshots/session/empty-response-retry-current/snapshot.yml) · [事件样例](../../evals/agents/deepseek-harness/snapshots/session/empty-response-retry-current/session.v4.jsonl) |
| Marathon 第 208 轮，真实模型运行 | 该轮有 3 次主模型响应，另有 1 次摘要。摘要前后相邻两次主请求的输入（含缓存读取）从 799,829 降至 181,350 tokens；摘要请求自身报告 629,348 个总 tokens。 | **为后续主请求整理输入。** 记录主模型步骤时得到 3，仅统计这 3 次会漏掉摘要用量。[第 208 轮原始轨迹](../../.tmp/marathon-20261123-run/deepseek/turn-208.json) |

这两条 Marathon 轨迹使用的是 Harness `2e39e70496aa02986ca6a820c5d497e816b69d7e`、pi-ai 路由和 `MiniMax-M3.1-Flash`。它们验证了工具回合和摘要调用；官方 DeepSeek 协议、图像转换、切换模型以及错误处置依据前述固定版本的源码说明。[运行计划](../../.tmp/marathon-20261123-run/plan.json) · [实际插件配置](../../.tmp/marathon-20261123-run/deepseek/cordis.json) · [Marathon 结果](../problems/marathon/marathon-0.md)
