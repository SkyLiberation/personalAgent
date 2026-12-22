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
