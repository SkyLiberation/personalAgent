# ADR 0120　工具声明与系统指令分工

## 问题和依据

MS-Eval 薪资表任务的[首个请求](../../.tmp/mcp-client-1218/recovery/sf-workforce-compensation-sheet/sdk/8209fd1f13ca413083106972ccdc04e2.http.request.json)尚无工具回执，已有 19,807 个输入 Token。64 个 MCP 名称分别进入系统约束、原生声明、动态角色说明和角色参数枚举。69 个工具说明还附加了同一条参数与计划规则。回执压缩无法影响首请求。假设只调整声明的表达位置就能缩短前缀，保留工具选择和执行范围。

## 决定与职责

| 编号 | 条件与决定 | 防护与代价 |
| --- | --- | --- |
| TD-1 | [工具插件](../../src/personal_agent/plugins/core/tools/session_tools.py)筛选当前可见能力，由同目录的[声明构造](../../src/personal_agent/plugins/core/tools/requests.py)统一处理普通工具与文件等组合动作。系统模板只说明通用协议、默认可能写入和重试前核对。 | 仅在全部分支满足时把只读、规划可用、安全重试等例外放入对应工具说明。核验产物按分支能力提示。授权仍由准入与派发复核。控制和交付动作保留各自声明。 |
| TD-2 | [动态角色插件](../../src/personal_agent/plugins/subagent/dynamic_role/plugin.py)按父任务和预设计算可选注册名。参数枚举提供合法值，仅对预设之间的差异补充选择条件。 | 注册名和模型调用名可能不同，子会话还可进一步缩小范围，保留这一枚举。无候选时只允许空数组。执行时按实际路径复核，子会话逐次验权。 |
| TD-3 | [系统提示插件](../../src/personal_agent/plugins/core/system_prompt/assembly.py)保留区块选择和可见性校验，删除能力清单拼装。[应用层](../../src/personal_agent/application/conversation/model_actions.py)负责解码和拒绝反馈。 | 重试仍使用登记请求。首条系统消息只计一次，合并为 `system_prompt_chars`，动作单独计量。删除原两项统计与包装模板，无兼容读取、迁移、缓存或新增模型调用。 |

按规则分组仍须在系统消息维护另一份名称列表。直接去掉角色枚举会丢失合法注册名。上述分工把规则与工具绑定在同一声明，保留当前角色选择能力。

## TD-5 文件工具与 Bash 的选择

[共享工作区首请求](../../.tmp/sandbox-20261224/shared_final/sdk/1646c97c223d48fd867c43f25fb6ee3a.http.request.json)同时声明读取、搜索和 Bash，却只说明写入偏好。该步 `tool_edit` 的路径仅允许 `artifacts/`，说明仍承诺工作区原地更新。这证明声明和可用范围有差异，尚不能证明误选率。

按 [DSH P.1](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/docs/core-guidelines/prompt.md)区分单工具说明与跨工具选择。采用单份英文模型指令，用户材料、外部工具声明和回复语言不随之改写。业务插件声明指令，沿用现有步骤和系统区块装配，不增加工具路由、权限入口、兼容开关或旧数据迁移。

| 条件 | 责任与验收 |
| --- | --- |
| TD-5a 同步开放 Bash 和文件操作 | 文件插件按本步可见操作提示已知文本路径优先读搜、整文件写入和局部编辑的区别。只有搜索权限时不能要求读取，只有草稿编辑时不提示工作区编辑。 |
| TD-5b Bash 可用 | Bash 插件说明执行程序、路径发现及检查结果的责任。拒绝不能换路径绕过，后台受理不代表成功。权限、审批和版本校验仍由执行链负责。 |
| TD-5c 原生或 PTC | 使用同一批有效操作，PTC 只通过本步 SDK 调用。对照共享、只读、仅文件和无工作区的真实请求，检查不出现不可用工具、错误路径承诺和重复指导。必要条件不成立时撤回对应指令。 |

## TD-6 单套英文模型指令

运行时只维护一份英文生产指令，回答沿用用户要求的语言。旧实现维护 491 对模板，模型服务在发送前还要再次翻译 Schema。按业务归属直接定义工具参数、指令和模型反馈，系统插件负责区块选择、排序及版本登记。保留独立版本的区块和既有共享反馈的消费契约。删除源码译文配对、翻译字典、部署语言选择及发送时的 Schema 遍历。第三方声明和原文按原值传递。旧请求不迁移。

用 [MS-Eval 首个实发请求](../../.tmp/ms-pa-market-1222-2057/run/ecommerce-market-benchmark/sdk/5980afaf85834deba8e8aee9072684fe.http.request.json)检查 TD-5 的路径冲突。上面的共享工作区样本来自固定响应回放，只用于检查阶段输入。TD-6 核对保留的英文模板和变量、语言开关残留、装配导入、依赖边界及中文用户的回答约束。模型遵循程度和成本变化须另行实测。

协作插件按本步可见操作选择等待和沟通提示。看板插件提供所需操作和具名版本正文，成员与看板工具直接传入自己的说明。共享构造函数只负责生成声明与绑定，无需按工具名猜测提示键。迁移时核对正文与变量保持一致。

**TD-5、TD-6 阶段检查。** 从 MS-Eval 的 32 份实发请求和固定响应回放的 31 份请求提取文件分支、路径和可见操作，离线重建文件声明及原生、PTC 指令。63 份样本的文件操作集合和各分支根路径保持一致，草稿编辑未承诺原地更新，读搜指导按可见操作出现。Web 与非 Web 依赖图均可构建。该检查未调用模型或执行命令，不能证明工具选择率、回答语言遵循程度或端到端任务结果。

## TD-7 按业务职责维护模型文案

单语言配置下，404 条集中条目中有 318 条只在一个生产源码文件出现字面量引用，21 条出现于多个文件，65 条须结合动态查找核对。114 个生产文件涉及提示目录或其默认值。字符串查找使工具说明、状态与错误反馈的修改同时依赖内核目录和业务代码。目标是移除这一依赖并保持已用正文、变量、区块版本和实际可见条件。

采用 DSH 的单工具声明、插件区块和领域共享函数做法。单一消费者直接拥有文本或格式化函数。跨模块共享时由相应业务责任方导出具名定义。错误码、状态与操作名只在对应业务内部映射。版本参与请求、区块或回放时保留具名版本值。内核只定义共享的版本值契约，装配层不注入提示资源。目录落点见[提示入口](../llm-prompts.md)。

验收对照旧条目的可达调用点、英文正文、占位符及实际消费的版本，逐项核对动态分支，检查源码无全局查找或注入、两种部署装配和归档请求投影。正文、分支或版本发生非预期差异时修正迁移。保留集中目录只会保留跨层依赖，另建插件级目录仍会引入无须运行时解析的字符串键。本次不改变权限、存储或工具选择规则，不主张模型质量改善。

**TD-7 核对结果。** 386 条有消费者的英文正文与原目录逐条一致，其中 17 条保留实际使用的名称和版本。结合动态映射复核后，另外 18 条未找到消费路径，随旧目录删除。对同批 32 份 MS-Eval 实发请求重新序列化历史，496 组工具交互和 39 条运行时反馈均与归档请求的消息内容及顺序一致，计数含多步重复历史。没有重跑模型。

## 参考与差异

核对 DeepSeek Harness `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。[MCP 连接](../../evals/agents/deepseek-harness/packages/mcp/mcp-client/src/connection.ts)只为按需加载创建目录。[工具定义](../../evals/agents/deepseek-harness/packages/mcp/mcp-client/src/tools.ts)通过 [pi-ai](../../evals/agents/deepseek-harness/packages/llm/llm-pi-ai/src/context.ts)传递名称、说明和参数。[系统提示](../../evals/agents/deepseek-harness/packages/core/system-prompt/src/index.ts)的 personaPrefix 默认为空。[子任务](../../evals/agents/deepseek-harness/packages/subagent/tool-subagent/src/index.ts)通过 agent_preset 枚举预设。采用原生声明和全局指令分工，保留本工程的动态角色与执行约束。[MS-Eval 的 DSH 适配器](../../evals/MS-Eval/presets.py)额外编写的角色目录不属于原生默认行为。按需目录仍须展示未加载工具以供发现。

## 验收

使用原 MS-Eval Web 入口、MiniMax-M3.1-Flash、英文、无预算插件、相同上游和评分器，独立运行一次 `sf-workforce-compensation-sheet`。模型自主选择工具。检查首请求工具顺序、参数、用户题面和模型配置保持，系统消息无 MCP 清单，说明无重复名单和通用后缀，参数仍含合法注册名。比较前缀字节与首请求实测输入，核对相邻请求稳定性和调用配对。工具缺失、选择范围变化或失去约束时撤回相应设计。按上游评分单独验收交付。历史双方通过的 32 题仅作输入对照，不据此推断全量成本。静态检查覆盖模板、依赖和文档。

## TD-4 外部工具原文

[MS-21 新题](../problems/MS-Eval/README.md#新题缺分的两个阶段)有 12 题在首次模型请求前就因中文描述查表失败。外部服务随时可以增加工具或更改措辞，逐条补译无法保证可用。英文入口必须接受上游原文，内部英文资源仍须完整。

同一版本 DSH 的 [连接同步](../../evals/agents/deepseek-harness/packages/mcp/mcp-client/src/connection.ts#L224)调用 [工具注册](../../evals/agents/deepseek-harness/packages/mcp/mcp-client/src/tools.ts#L253)，直接保留说明和参数。按需加载仅推迟注册。[原生注册表](../../evals/agents/deepseek-harness/packages/core/tools/src/native-registry.ts)保留定义，[模型序列化](../../evals/agents/deepseek-harness/packages/llm/llm-deepseek/src/serialize.ts#L161)直接读取这两项。采用这个分工。

[客户端](../../src/personal_agent/plugins/mcp/client/tools.py)校验远端 Schema，并在绑定中记录远端名称。[工具声明构造](../../src/personal_agent/plugins/core/tools/requests.py)据此区分直接暴露的远端工具和自有动作。仅对自有声明使用语言资源，保留 TD-1 追加的执行约束。按需加载器本身由本地定义。移除 [SDK](../../src/personal_agent/plugins/llm/llm/infra/sdk.py)发送时对整组工具的再次翻译，避免翻译嵌套参数或误改恰好命中字典的外部文本。独立的结构化输出由[协议适配器](../../src/personal_agent/plugins/llm/llm/infra/chat_protocol.py)准备本地化参数。授权、工具选择、校验、重试和输出协议保持原样，无新配置或持久字段。

实施前固定 MS-21 第 2、7 题，各运行一次英文 Web 原题，沿用原模型、无预算插件和每题 1,800 秒上限。两题都须收到模型响应，首请求覆盖已授权 MCP 清单，13 项中文工具的说明原文、嵌套参数和严格模式与服务声明一致。允许附加原有执行约束。缺项、误译或原错误再现时停止并复审。另核对其余 10 题相关工具定义覆盖范围。上游评分单列，保留原批次成绩。

**TD-4 已通过定向验收。** 在 MS-21 产品快照上仅替换本次修改的 4 个源码文件。[声明审计](../../.tmp/ms-mcp-language/audit.json)对照了 12 道失败题的工具清单。两题首请求均收到 HTTP 200，13 项不同的中文工具全部保留说明原文和参数结构，其中 12 项包含中文参数元数据。两题均提交终答，未复现翻译异常。

| MS-21 序号 | 首请求 MCP 工具数 | 含中文说明 | 模型请求数 | 上游检查 |
| --- | ---: | ---: | ---: | --- |
| 2 | 89 | 13 | 54 | [32/32](../../.tmp/ms-mcp-language/target/12306-howtocook-team-trip-catering-excel-gcal/evaluation.log) |
| 7 | 100 | 5 | 110 | [19/19](../../.tmp/ms-mcp-language/target/howtocook-scholarly-health-study/evaluation.log) |

[独立汇总](../../.tmp/ms-mcp-language/summary.json)记录已知输入 10,595,926、输出 82,504 Token，1 条候选响应缺少用量。首轮只比对其余 10 题的历史工具定义。随后按相同配置补跑这 10 题，见[全部 12 题的复测结果](../problems/MS-Eval/README.md#外部工具翻译错误修复后复测)。原批次得分保持不变。[运行计划](../../.tmp/ms-mcp-language/target/plan.json) · [封存清单](../../.tmp/ms-mcp-language/final.sha256)

## 必填参数的反例与一次修正

首版 v63 的[第九次请求](../../.tmp/tool-declarations-0120/verified/sf-workforce-compensation-sheet/sdk/fe392ae7990b416b8327f65b0adf9045.http.request.json)保留了工作簿元数据工具的必填参数，模型却返回空参数。下一步[反馈](../../.tmp/tool-declarations-0120/verified/sf-workforce-compensation-sheet/sdk/910ce049d3c040f1a10ebc4ac5cf8c75.http.request.json)已指出缺少 `filepath`。截至第 41 次请求，同一轨迹出现 30 次涉及该字段的拒绝。不同推理配置的诊断轨迹也发生漏传。旧的 32 道题末次请求中未见同类字段反馈。无法由独立轨迹确认因果。

补全 TD-1 的全局参数规则。每次调用按当前 Schema 完整提交必填项，字段名区分大小写，前一次参数不自动继承。DSH 的 [pi-ai](../../evals/agents/deepseek-harness/packages/llm/llm-pi-ai/src/stream.ts)将参数异常交给调用链处理。本工程仍由已绑定的 Schema 拒绝并反馈，不能代填。保留全部已有运行，使用上述同配置新会话再验证一次。单列缺少必填字段的反馈、是否反复阻断交付和整题评分。若再次持续阻断，停止继续改写提示，重新审查工具参数传递链。

## 定向结果

已实施 v64。[对齐配置的首请求](../../.tmp/tool-declarations-0120/v64/sf-workforce-compensation-sheet/sdk/9bbad32e484c415e812ca61ea43500df.http.request.json)与基线题面、模型设置、73 项工具顺序、参数和严格模式相同。64 个 MCP 名称在系统提示、原生调用名、描述、参数中的次数从 64、64、64、64 变为 0、64、0、64。最后一组是子角色可选注册名。69 个业务工具的约束按原记录核对。[审计](../../.tmp/tool-declarations-0120/v64-audit.json)检查了 30 对相邻请求，系统指令与工具声明稳定，旧消息完整保留。40 个调用与回执配对，未见参数拒绝。

| 英文薪资表原题 | 基线 | v64 |
| --- | ---: | ---: |
| 首条系统正文及工具声明，紧凑 JSON 字节 | 77,162 | 58,148 |
| 首请求输入 Token | 19,807 | 15,726 |
| 模型请求数 | 16 | 31 |
| 工具调用数 | 28 | 40 |
| 整题输入 Token | 378,114 | 668,576 |
| 整题耗时，秒 | 64.25 | 98.52 |
| 上游得分 | [1](../../.tmp/mcp-client-1218/recovery/sf-workforce-compensation-sheet/report.json) | [1](../../.tmp/tool-declarations-0120/v64/sf-workforce-compensation-sheet/report.json) |

该题满足声明去重和交付判据。模型选择的工具批次不同，表格操作增加，不能从前缀缩短推断整题节省，也不能用一次通过估计漏参概率。未重跑全量，中文仅核对模板注册。

早期临时配置缺项在启动前退出。v63 的[非同配置诊断](../../.tmp/tool-declarations-0120/target-audit.json)得 1 分，28 次调用收到缺字段反馈。该次动态角色子会话 6 次请求均只获得所授的 6 个工具。另一次同端点请求在模型鉴权阶段返回 401，未取得模型输出。[同配置 v63](../../.tmp/tool-declarations-0120/verified/sf-workforce-compensation-sheet/report.json)的子会话持续漏参，在第 97 次请求后主动停止隔离服务，没有有效评分。记录中的 502 来自停止后的轮询。两项失败均保留。v64 没有派工，多预设差异、空集合和窗口恢复未做真实路径验证。
