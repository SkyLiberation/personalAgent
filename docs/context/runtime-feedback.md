# Runtime 拦截反馈

本文盘点 Runtime 在运行受限、拦截动作、阻止交付或返回执行失败时交给模型的反馈。每项按触发场景、模型实际可见的信息和处理出口整理。固定文案按原意摘录，运行时才产生的字段值、异常详情和核验意见按其来源说明。审查以整次请求为单位，包括原动作、同批结果、当前工具声明及动态反馈。[上下文管理 skill](../../.agents/skills/manage-model-context/SKILL.md) · [上下文细则](../devSpec/context-memory-retrieval.md#12-system-prompt-与-context-的设计及问题分析)

当前反馈按产生方和接收方说明。旧版 58 个 `DecisionFeedback` 构造点的盘点及其结果保留于第 8、9 节的历史审查记录。


反馈先说明动作及结果，再用文字解释字段诊断和修复方式。原调用已随协议配对时沿用其实际参数；未配对的提议仍保留必要参数。静态枚举以本次实发 Schema 为准。动态引用结合当时可见的材料或工具回执解释，派发时按当前权限与状态校验。[工具参数范围](../devSpec/code-structure.md#工具参数范围与可修复拒绝)Toolathlon 第 13 轮的 `$.resource_id` 枚举错误用于验证模型收到具体字段、限制和未执行说明。

2026-11-10 Toolathlon 的第 4、6、7 次主决策把整数字段提交成字符串。下一请求收到了类型说明，第 5 轮曾正确提交，随后同类错误复现。补充一次有界修正。若字符串是标准 JSON 整数且该数字通过原字段 Schema，拒绝回执同时展示实际字符串与可直接提交的数字写法。Runtime 仍拒绝原调用。使用该归档中的原参数验证类型和取值边界，再在相同配置下重跑一次 `detect-revised-terms`。首次失败归档独立保留。 三个真实拒绝阶段的中英文回放及成功调用反事实通过。重跑未再次出现该类型错误，模型是否使用新提示在该轨迹中未触发验证。反馈回放（`.tmp/readable-context-20261110/integer-feedback-replay.json`）

### 显式允许的整数表示

Toolathlon `detect-revised-terms` 再次运行时，第 10、11 轮在原生工具调用中两次把同一页码传为字符串。第 11 轮的实际请求带有上一轮配对的整数示例，模型仍原样重试。最早失败点是 Application 的动作解码，MCP 未收到这两次调用。已有反馈能解释拒绝，复审后用字段级读取契约处理含义唯一的表示差异。PydanticAI 固定版本的 Toolset 装配字段验证器，ToolManager 在执行前读取已验证参数。本工程采用该边界分工，继续限制可转换的字段及表示。[Toolset 装配](https://github.com/pydantic/pydantic-ai/blob/922ee561846333665a5bd5391e175b4b20867667/pydantic_ai_slim/pydantic_ai/toolsets/function.py#L779-L789) · [ToolManager 参数读取](https://github.com/pydantic/pydantic-ai/blob/922ee561846333665a5bd5391e175b4b20867667/pydantic_ai_slim/pydantic_ai/tool_manager.py#L566-L579)

本地工具映射可逐字段允许规范十进制整数字符串。Toolathlon 的 PDF 页范围读取允许 `start_page` 和 `end_page`，PDF 内容搜索允许 `page_size`。`university-course-selection` 的真实调用曾以字符串 `"40"` 提交该页大小，上游声明为可选整数。模型收到的整数声明和原始响应均保留。动作解码在形成 Proposal 前把已允许字段的标准整数字符串读为整数，沿用已有提示所用的 18 位限制。保留 Schema 已接受的原生整数和可空值。小数、布尔、非标准字符串、缺失必填字段与超出 Schema 约束的值仍走原拒绝与反馈。Application 仅从本次已封存的动作定义读取许可。Admission、权限判断与 MCP 继续消费原内部契约的参数。原始运行（`.tmp/ta14-rerun-1111/batch-01/university-course-selection/report.json`）

工具动作解码、类型修复提示和文稿坐标共用 Kernel 的十进制整数字符串读取函数。工具解码和修复提示沿用有符号整数及 18 位限制，文稿坐标沿用正整数表示。调用方继续拥有字段许可和数值约束，统一函数只识别并读取数字表示。[共用读取函数](../../src/personal_agent/kernel/decimal_integer.py) · [Toolathlon 映射装配](../../evals/Toolathlon/runner.py)

验收回放同一真实轨迹中的四次字符串调用和同轨迹原生整数。真实原始响应不变，转换后 Proposal 和实际 MCP 请求须传相同页码整数。非标准字符串、错误类型、缺字段和未开放转换的调用仍被拒绝。随后同配置重跑该场景一次，分别记录页码失败是否消除、是否到达压缩和官方评分。若模型未输出该表示，实跑单列未触发。

验证已完成。归档中四次字符串页码均解码为同值整数，原生整数调用保持原值，13 项拒绝反例通过。把四次真实失败响应及一次同轨迹原生整数响应重放到真实 Toolathlon PDF MCP，均经过动作解码、准入和网关，五次执行成功，服务端收到的页码均为整数。该回放没有重新调用模型。独立整例重跑通过 PDF 与只读预检，第 5 轮返回 `plan_ready` 等待用户确认。该轨迹未触发字符串转换或历史压缩，未产生 CSV，官方评分失败。归档见 `.tmp/model-tool-integers-20261110/`。

补充回放已验证，原轨迹的 `page_size: "40"` 生成整数 `40`，真实 PDF MCP 收到该整数并执行成功。直接入口收到字符串时返回类型错误，远端调用记录仍只有一次。11 项拒绝反例通过，文稿坐标 Schema、样本判定及原有修复提示的前后对照一致。本次验证覆盖表示读取和工具派发。回放（`.tmp/decimal-arguments-1111/target.json`） · 真实 MCP 请求（`.tmp/decimal-arguments-1111/smoke/report.json`）

## 1. 反馈进入 Context 的位置

- **批次协议拒绝发生在执行前。** 调用身份、名称、封套或独占关系不合法时整批未执行。有合法调用身份时，原调用及配对结果进入下一次主循环请求。上一步因响应封套无法配对而被拒时，已可见的 Runtime 反馈带上原响应引用。目标 Adapter 将拒绝原因和可公开的正文、调用 ID、工具名与参数写入同一条系统消息。完整响应继续由 Journal 保留。[原生历史投影](../../src/personal_agent/application/conversation/model_history.py) · [主请求构造](../../src/personal_agent/application/conversation/decision_request.py)
- **符合条件的只读批次按调用反馈参数错误。** 结构已通过批次检查、所有成员均为当前可独立处理的只读工具且至少一项参数合法时，失败工具的回执只说明该调用未执行，并带对应字段诊断。合法项仍受 Admission 和预算约束。模型按原调用顺序收到拒绝及实际结果。总预算或运行截止在派发前阻断时，同批按调用保存参数和预算拒绝，供后续历史接续。 [只读工具批次](../optimization/completed/readonly-tool-batch-decoding.md)
- **业务准入可逐项拒绝。** 同批其他获准动作仍可能执行。被拒项、同批实际结果和未接纳的控制动作各自沿原调用回传。工作区变更需要用户确认且必须单独提交。混入其他业务动作时，运行系统在派发前拒绝整批业务动作。[动作准入与派发](../../src/personal_agent/application/conversation/tool_execution.py)
- **普通工具额度耗尽时追加收尾反馈。** 只要还能发起主决策，Runtime 就在原生工具交换之后的 Step Context 提供本轮额度状态及作答指引。该反馈不需要先发生拒绝。随后仍提交的超额动作按原调用接收拒绝回执。[收尾反馈与实发请求](agent-loop.md#11-普通工具额度耗尽后的收尾反馈)
- **执行反馈跟随原调用。** 工具拒绝、执行失败、资料缺失或业务交付缺口进入主循环；已发生的修复按顺序接续。目标工具直接返回其执行结果。[上下文模式](agent-loop.md#3-角色历史与压缩边界)
- **适配层修复使用原请求及同次被拒响应。** 结构化输出修复将原响应与校验信息放入下一次模型请求。有原生调用时保留配对，无合法调用身份时保留可用的原响应数据。主循环关闭适配层的自动动作修复额度，应用层负责该循环的动作纠正。[模型适配](../../src/personal_agent/infra/structured_model.py) · [主循环请求](../../src/personal_agent/application/conversation/decision_request.py)

## 2. 模型输出和动作协议

| 出现场景 | 模型收到的反馈及处理出口 |
| --- | --- |
| 结构化 JSON 输出解析或类型校验失败，仍有输出修复额度 | 要求针对原任务重交完整 JSON 对象。附上校验详情及输出 Schema，保留实际被拒响应。修复文字要求遵守必填、类型、枚举和互斥约束。 |
| 原生结构化输出工具参数校验失败，仍有修复额度 | 指定本次唯一输出工具，要求重交完整参数。原调用、校验详情和当前工具 Schema 同时可见。两类结构化修复的校验文字均取前 2,000 个字符。 |
| 工具调用模式要求提交动作，但响应没有调用或参数不是合法 JSON。适配层分支有剩余额度且可续接 | 要求用当前已声明工具重交整批调用，参数为 JSON 对象，明确上一批未执行。附原响应及原因代码。当前主循环使用下列应用层反馈。 |
| 主循环提交未声明的动作名 | “动作 {实际名称} 不在当前请求的工具列表中。本批动作均未执行。”通用后续要求依据当前声明选择动作。 |
| 主循环动作协议校验失败 | 通用反馈为“本次动作集合不符合声明的交互协议”，说明整批未执行。附上可用的被拒动作、字段路径和错误类型，要求依据现有诊断及当前工具声明继续。可能涉及缺少调用、缺失或重复调用 ID、不支持的调用类型、参数 JSON 无效或参数不是对象。具体进入应用层或终止取决于适配层是否保留可交接的响应。 |
| 工作计划、业务工具、子 Agent、回答或目标动作参数不符合声明 | 符合条件的只读批次按调用反馈，其余使用上项通用反馈。Schema 类型错误可按实际字段路径、收到的类型和期望类型给出修复提示，数组被单属性对象包裹时指出实际数组所在位置。原参数从配对调用或被拒原件取得。 |
| 多个计划混批，或澄清、状态报告、执行限制和其他动作混批 | 拒绝整批。独占拒绝会指明应单独提交的动作。 |
| 动作定义重名、类型不受支持或原生响应无法恢复 | 有可交接响应时走协议拒绝或正文解码反馈。无可用响应或无法安全恢复时，由运行系统以输出无效或调用失败结束。定义及装配问题需要运行侧处理。 |

[动作协议解码与反馈](../../src/personal_agent/application/conversation/model_actions.py) · [服务方响应解析](../../src/personal_agent/infra/model_response.py) · [修复提示](../../src/personal_agent/kernel/prompt_templates/runtime.py) · [目标和协议提示](../../src/personal_agent/kernel/prompt_templates/conversation.py) · [通用拒绝及原件提示](../../src/personal_agent/kernel/prompt_templates/supplemental.py)

## 3. 目标、规划与进度

| 出现场景 | 模型收到的反馈及处理出口 |
| --- | --- |
| 会话目标已存在、目标版本过期、来源无权变更或阻塞轮数不足 | Goal 工具在原调用 ID 下返回具体错误。模型可以查询当前目标，再依据当前真实委托决定下一步。 |
| 已接纳本轮暂停、只读或先审阅请求 | 运行时报告生效模式并收窄可用工具。Plan Mode 仅允许规划安全操作，送审步骤结算后等待用户决定。 |
| Todo 更新拒绝或历史清单压缩 | 更新拒绝通过原调用返回。压缩覆盖当前回执时，运行时在步骤上下文尾部补回清单及可用引用。 |
| 正在运行的自动轮失效 | 目标已暂停、版本变化或用户接管时，Runtime 停止旧轮并报告受限结果。 |

[会话 Goal 工具](../../src/personal_agent/application/conversation/session_goal_tools.py) · [Plan 审阅工具](../../src/personal_agent/application/conversation/plan_mode_tools.py) · [Todo 工具及投影](../../src/personal_agent/application/conversation/todo_tools.py)


## 4. 工具与委托准入

| 出现场景 | 模型收到的反馈及处理出口 |
| --- | --- |
| Python 或实验工具缺本任务执行许可 | 指出未绑定获准环境，改用本任务可用能力或说明缺少环境。 |
| 调用 ID 已绑定一次已提交动作 | 指明已占用的调用身份。先使用已有结果，需要新操作时发起新调用。原生协议绑定调用身份。 |
| 同批提交完全相同的安全工具请求 | 指出同批首个动作 ID 及两次调用之间没有新观察。保留一项，观察后再决定是否需要不同的后续请求。 |
| 读取、搜索、其他工具或子 Agent 未装配或当前不可用 | 指明实际工具或 Agent 名称，要求选择可用能力或如实说明限制。 |
| 澄清调用混入其他动作或问题参数不合法 | 整批拒绝。确需用户补充时，单独调用澄清并填写一个具体问题。测试模式提交已撤下的动作时，按未声明工具退回并提示使用当前可用动作。[回答测试模式](../topics/runtime.md#回答测试模式) |
| 文件读搜或已登记工具参数校验失败 | 保留原调用和异常详情，要求只改参数以满足本次声明的 Schema。可修复程度取决于具体异常是否写出字段、错误值及约束。 |
| 文件引用不在当前任务输入或已提交回执允许的集合 | 要求使用当前输入或已提交回执提供的确切 `file_path`。 |
| 相同抓取请求已有外置结果，又重复抓取 | 按原调用 ID 配对返回「重复工具调用，本次未执行。」 |
| 保存所选文字为空、不是已有用户消息中的精确片段，或来源重复 | 给出具体选段位置、来源消息索引和合法用户索引。选取该用户消息中的非空连续原文。 |
| 保存或删除能力没有装配 | 如实说明无法保存或准备删除，避免宣称操作已完成。 |
| 工作区变更的业务校验拒绝，或缺少必要输入 | 返回实际异常文字。要求说明拒绝或询问缺失业务输入，保持用户目标。 |
| 同一 Agent 已返回产物，又重复委托 | 先使用已有产物综合。确需独立下游任务时，选择不同可用 Agent 并绑定已观察的产物引用。 |
| 已有成功产物，但后续委托没有绑定该产物 | 要求为真实依赖任务填写已提供的产物引用，否则综合现有成果。 |
| 本批普通工具调用超出次数额度 | 超额项按原调用返回 `budget_exhausted`，说明该调用未执行。反馈要求先使用本批已取得的结果，额度用尽后直接作答并说明证据缺口。 |
| 本批 Agent 委派超出次数额度 | 超额项按原动作返回 `budget_exhausted`，指明委派额度耗尽，提示停止或请求追加。 |
| 发起下一主决策时普通工具次数额度为零或已用尽 | 普通工具声明保留。末尾的 Step Context 提示依据已有结果直接作答，并说明仍无法核实的部分。步数、累计 token 或截止时间阻止主决策时，本次反馈没有可发送的模型请求。 |

[工具和委托准入](../../src/personal_agent/application/conversation/tool_execution.py) · [批次额度分配](../../src/personal_agent/application/conversation/budget_plugin.py) · [工具参数校验](../../src/personal_agent/governance/registry.py)

## 5. 原件、执行结果与治理拦截

以下反馈沿工具或委托结果返回。运行系统保留动作身份、状态和具体结果。动态错误可能来自确定性校验、执行环境或外部服务。已注册能力是否能进入当前模型请求，仍由当次工具声明与执行入口决定。

| 出现场景 | 模型收到的反馈及处理出口 |
| --- | --- |
| 已提交的附件或原件无法恢复 | 给出具体资源引用，说明原件不可用且未替换。使用仍可用原件继续，恢复后再读，或如实说明缺失。 |
| 工具长结果被外置，或保存原件失败 | 限长回执、可用原件和失败原因见[工具输出超限的处理](tool.md#2-外置原件并返回限长回执)。 |
| 读取或搜索的文件路径不可用、对应多个引用、越权或快照版本不匹配 | 返回文件不在可读集合、对应多个确切引用、归属不符或快照不匹配。原调用提供请求 ID。找不到版本、原件不存在或原件不是可读 UTF-8 时返回对应异常，部分存储错误仅附异常类型和文字。 |
| 文件读取起始行或列越界 | 坐标预检先返回 “text position is beyond EOF” 或 “text position is beyond the line or inside a newline”。模型可见原请求位置，异常未带总行数或该行实际长度。带总行数的专用模板在此越界路径未被使用。 |
| 读取容量不足以同时返回正文和续读参数 | 报告输出容量不足，未说明可执行的调整或替代读取方式。 |
| 搜索命中位置超出原文、分页偏移超出匹配数、单条记录超容量 | 分别报告位置或分页错误。单条记录过大时给出按原资源读取的出口。偏移越界未返回实际命中数或可用起点。 |
| 读取或搜索成功但只返回局部窗口 | 说明实际返回行列、续读参数、原文范围及是否截断。搜索命中可用于读取起点。匹配过多可缩小关键词。零命中和当前窗口结束均不证明全文已读。 |
| 文件编辑被拒 | 不可见资源、只读原件和缺接受记录按各自错误返回。精确编辑失败报告零匹配或匹配次数、目标格式或大小问题。Artifact 使用原写入反馈，任务容器的 `/tmp` 使用 Bash 退出状态及 stderr。两者均与原调用配对。 |
| 任务文件未观察或版本已变化 | `FS_NOT_OBSERVED` 提示先用 `tool_read_file`，`FS_STALE_VERSION` 提示重新读取。回执保留原编辑调用 ID，供下一步修复。运行器保管观察到的摘要，成功读取和编辑返回原文或修改结果。 |
| Bash 命令执行失败或被拒 | 原生工具消息带回 stdout、stderr 和退出码，超时与输出截断按进程事实标记。授权、预算或工作区快照失败时返回实际错误。工具回执关联原输出文件。 |
| 网页读取或搜索失败 | 按实际结果返回访问限制、无正文、上游抓取失败、临时网络错误或未交付结果。网页读取错误由工具声明、原 URL 与错误详情共同提供判断依据。搜索服务的动态错误沿工具失败回传。 |
| MCP 工具被允许调用，但包含未声明参数，或远端返回不合法结果 | 额外参数反馈列出实际字段。远端标记失败时只说明该工具返回错误结果。输出结构不符时附失败位置及具体校验错误，结构化内容与 JSON 文本不同时指出二者冲突。 |
| 普通 MCP 写调用进入派发后进程中断，恢复时无原结果 | Journal 登记用于识别原调用。恢复生成 `unknown` 工具结果，并用原调用 ID 紧接原模型的工具调用。反馈说明写入可能已生效、先用只读工具核对、无法核实时如实说明。新说明只进入这条工具消息，主 Prompt、工具定义和既有历史顺序沿用原契约。具体故障验收见 [普通 MCP 写调用的进程恢复](../mcpDesign/README.md#普通-mcp-写调用的进程恢复)。 |
| 工具网关拒绝权限、主体、来源、域名或高风险动作 | 指出被拒的工具、权限域、主体或来源等具体条件。目标域名不允许时提示域名限制，高风险确认缺失时提示需要用户确认。授权绑定不符时给出缺授权、授权指向不同工具或调用、确认绑定缺失、资源定位不匹配等原因。合法替代动作并非各分支都返回。 |
| 工具速率限制、超时、缺少幂等身份或原调用仍在执行 | 速率限制提示稍后再试。超时给出配置秒数。幂等拦截说明缺键或已有执行且无回执可重放。一般执行异常转交有限长度的异常字符串，兜底可能只说“工具未执行”或“工具执行失败”。 |
| 子 Agent 执行失败、超时、取消或产物不可用 | 返回子运行身份、实际状态、已经得到的产物引用与预览。抛异常的分支只返回异常文字，包括容量或提交状态未知、权限不符、授权绑定不同 Agent 或调用、子运行不属于当前父任务等实际原因。不同状态是否有可恢复结果，以真实回执为依据。 |
| 检索实验工具请求或运行条件无效 | 实际拒绝包括缺接受记录或部署授权、请求摘要或部署身份不符、输入结果重复或并非本轮成功结果、程序或配置不可读或非本轮正式草稿、排名或深度不满足配置、已派发最终评测后再开发、冻结未提交或试图更换。回传实际异常及原请求。 |
| 冻结或最终检索实验违反业务边界 | 反馈区分只能冻结开发结果、查询事实覆盖不足、输入排名不符、基线输入不可信、候选源码或配置身份不一致、最终数据快照变化、开发与最终查询重叠、实现或模型不符及候选身份不符。 |
| 检索实验环境或执行状态异常 | 回传部署、输入快照、私有评分或文本投影身份变化、时钟或期限错误等具体异常。返回回执时保留实际状态和诊断入口。终态未知时说明原预留额度仍保留。交付还要检查原执行、冻结与结果事实，缺口见下节。 |

[工具执行与读搜](../../src/personal_agent/application/conversation/tool_execution.py) · [读取窗口](../../src/personal_agent/application/conversation/file_reading.py) · [搜索窗口](../../src/personal_agent/application/conversation/file_search.py) · [读搜文案](../../src/personal_agent/kernel/prompt_templates/reading_feedback.py) · [文稿约束](../../src/personal_agent/application/artifacts/text_coordinates.py) · [Bash 回执](../../src/personal_agent/tools/bash.py) · [工具网关](../../src/personal_agent/governance/gateway.py) · [权限判定](../../src/personal_agent/governance/policy/engine.py)

[网页读取](../../src/personal_agent/tools/web_read.py) · [MCP 输出检查](../../src/personal_agent/tools/mcp.py) · [Agent 执行](../../src/personal_agent/agents/gateway.py) · [实验执行](../../src/personal_agent/application/retrieval_experiment/service.py) · [实验边界](../../src/personal_agent/application/retrieval_experiment/rules.py)

## 6. 回答与研究交付拦截

| 出现场景 | 模型收到的反馈及处理出口 |
| --- | --- |
| 回答正文为空或状态参数不合法 | 返回解码或参数反馈。普通答案可直接重提完整正文，受限或失败可单独调用 `control_report_turn_status`。 |
| 后台工作仍在运行或结果待领取 | 普通答复在交付前收到 `deferred_results_pending`。按本步封存声明优先提示等待指定工作，其次提示等待成员更新，引用实际调用名。没有可用等待工具或调用额度已用完时，只说明仍需核对结果。反馈按部署语言进入下一次请求，保留原回执顺序。 |
| 检索实验或 Python 报告交付不完整 | 返回实际缺口列表及相关引用，要求补齐已定位的执行、材料或报告缺口。包括报告未提交或还有反馈、提交身份不符、最终答案与报告不同、Python 执行未决、输入或输出原件不可恢复。检索实验还覆盖真实成功记录、最终评测缺失或歧义、冻结和文件缺失、候选源码缺失、开发实验不全、选中身份不符、数据集分区、基线及选中结果、全量覆盖和逐查询事实。 |

[回答模块](../../src/personal_agent/application/conversation/answer_results.py) · [工具回执投影](../../src/personal_agent/application/conversation/interaction_projection.py) · [报告完成检查](../../src/personal_agent/application/conversation/research_delivery.py) · [实验缺口](../../src/personal_agent/application/retrieval_experiment/delivery.py)

## 7. 状态回执与终止边界

- **目标、审阅和进度。** `get_goal` 返回目标及进程激活状态。Goal 更新回执给出状态和版本。Plan 回执通过审阅版本恢复提交的原文。Todo 回执通过清单版本恢复成员引用和状态。[目标服务](../../src/personal_agent/application/conversation/session_goal.py) · [历史回执](../../src/personal_agent/application/conversation/model_history.py)
- **用户确认和直接结束。** 等待计划确认、准备保存或删除、用户取消或确认后的执行结果，由用户交互或实际执行回执承载。运行时限或总预算耗尽、服务方不可用、容量拒绝、记录恢复失败，按各自边界结束或报告失败。预算允许继续时，重复被拒的动作也按原调用回送每次拒绝反馈。[动作拒绝后的下一步](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/conversation-loop-boundaries.md#L881) · [服务停止分支](../../src/personal_agent/application/conversation/turn_loop.py)
- **历史压缩拒绝。** 来源、快照、覆盖范围或决策身份不匹配，原件导出失败，摘要为空、截断或没有缩减，来源变化与激活冲突，以及没有安全旧前缀，均按历史恢复或容量失败处理。摘要不激活，仍按原记录处理。[摘要处理](../../src/personal_agent/application/conversation/history_compaction.py)
- **内部反馈。**控制动作延期文案仍可渲染，当前源码没有生成该延期状态的调用点。通用网关的无待执行工具调用、仅内部流程使用的工具错误，以及专用入口的工具反馈按实际消费者区分。只有进入模型请求的内容才适用入模反馈审查。[工具入口](../../src/personal_agent/application/conversation/tool_execution.py) · [控制回执](../../src/personal_agent/application/conversation/model_history.py) · [能力暴露](../../src/personal_agent/governance/registry.py)

## 8. 表述审查

判定依据是负责修复的下一次请求能否回答四个问题。哪项动作或字段被拦截，实际值或缺失事实是什么，违反了哪项具体条件，当前能采取什么合法处理。原调用或同次回执已经提供的信息可合并判断。对无可执行修复的限制，反馈应说明可采取的替代动作、所需的外部条件或结束方式。[拦截反馈规则](../../.agents/skills/manage-model-context/SKILL.md#2-快速定位实际上下文)

下表记载提交 `88ae1c1` 对应工作树的反馈审查。当时的目标补丁和前置核验已退役。保留原表用于追溯旧归档。

| 场景 | 模型可见表述或缺失 | 审查结果 |
| --- | --- | --- |
| 目标正文满足字符上限，但违反独立的 UTF-8 字节上限 | 目标正文校验能产生“超过 65,536 字节”的具体诊断。转交模型时只保留字段路径和 `value_error`。当前目标 Schema 表达字符上限，目标通用修复文字没有给出字节条件。 | **缺具体违规条件。** 模型能定位 `objective`，却收不到实际触发的字节约束。 |
| 一批提交多个工作计划，或目标维护、回答提交混入其他动作 | 解码器已知道“最多一个计划”或“必须独占”，转交时使用“动作集合不符合声明的交互协议”或通用目标修复要求。对应分支没有字段诊断。 | **具体原因在交接中丢失。** 原批次能说明模型做了什么，反馈仍需说明应拆批还是只保留一个计划。 |
| 输出修复的校验诊断超过 2,000 字符 | 仅拼接校验文字前 2,000 字符。修复提示仍要求纠正反馈列出的全部错误。 | **长诊断分支信息不全。** 截断可能去掉后续错误位置或约束，反馈没有给出裁剪范围。 |
| 读取行列或搜索分页越界 | “text position is beyond EOF”“text position is beyond the line or inside a newline”或“搜索结果分页偏移超出匹配记录数”。原调用提供错误值，反馈未提供相应的合法边界。 | **缺合法范围。** 读取可给实际总行数或行长度，搜索可给匹配记录数及可用偏移。 |
| 抽取的验收条件缺合法用户原文 | 提示“本次验收条件无法恢复到合法用户原文”，要求用户明确验收条件。当前反馈不附未接纳的具体条件或来源位置。 | **缺被拒对象。** 模型无法从这条反馈定位哪项条件需要澄清。 |
| 后台要求无合法来源 | 一方面要求在当前对话继续，另一方面提示确有需要时请用户明确后台要求。当前服务对明确后台要求走不支持的结束分支。 | **出口描述缺能力边界。** 反馈应让模型知道补充说明可以澄清用户意图，但当前部署仍只能在对话内执行。 |
| MCP 远端响应标记为错误 | “MCP tool {工具身份} returned an error result.” 该分支未交接远端错误内容，也未说明可采取的下一步。 | **只给失败状态。** 需要按实际响应给出可公开的原因及合法处理，远端无可用细节时说明这一事实。 |
| 工具、读搜、Agent 或核验返回通用失败 | 分支仅转发异常文字或“工具未执行”“工具执行失败”等兜底消息。工具网关也有仅给“稍后再试”或执行超时秒数的文案。 | **按实际失败检查。** 具体异常可与原动作合用。只有兜底句或缺少合法下一步时，无法指导修复。 |

[动作诊断投影](../../src/personal_agent/application/conversation/model_actions.py) · [协议修复截断](../../src/personal_agent/infra/structured_model.py) · [准入及延期处理](../../src/personal_agent/application/conversation/tool_batch.py) · [坐标预检](../../src/personal_agent/application/artifacts/text_coordinates.py) · [搜索范围](../../src/personal_agent/application/conversation/file_search.py) · [检索实验交付](../../src/personal_agent/application/conversation/research_delivery.py)

有具体修复路径的例子包括目标待维护时的未知动作拒绝、计划步骤绑定错误、独占动作混批和已有产物后的依赖委托。它们分别提供实际名称及可用动作、错误步骤及合法 ID、应单独提交的工具名，或真实产物引用及下一步。语义核验的动态意见仍按每份报告判断。结构中存在修订字段只能证明承载可用，具体性取决于该次意见的内容。

已复核 2026-11-04 归档的实发请求 `0d1533f8ad754b6e9c0cb4d5dc8e0266.http.request.json`。第 4 条消息是与原目标调用配对的工具反馈，包含目标未通过、逐项结果、实际修订意见及修复要求。该归档用于确认这次反馈的实际承载。当时的文稿及开关分支按封存版本源码审查，其余未触发分支保留为静态结论。[归档与证据范围](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/completed/verification-context-goal-binding.md#L26)

## 9. 硬编码审查

通用类型修复使用固定句式，字段路径、实际类型和合法类型由本次 Schema 校验生成。旧版判决短记录曾以相同方式使用真实判决身份及稿件摘要。[类型修复](../../src/personal_agent/application/conversation/model_actions.py) · [历史判决](goal-verifier.md)

### 9.1 已修改

| 出现场景 | 原问题 | 当前做法 |
| --- | --- | --- |
| 相同请求再次抓取 | `pw-104232` 第 19 轮的三条拒绝都指定了本地读搜工具。 | 当前请求只保留重复和未执行的事实，与被拒调用配对。模型从已有上下文和当前声明决定下一步。 |
| 创建文稿、提交补丁或生成补丁后正文超过限制 | 三处错误文案另写固定数字 `65536`。 | 判断与文案都读取 `DRAFT_MAX_BYTES`。已用 UTF-8 边界反事实核对原有通过、失败和文字。 |

历史验证覆盖两个真实拒绝阶段、仅声明读取和资源超出声明范围的反事实，以及三项字节限制，共 7 项。检查到 SDK 请求构造，无新模型或工具调用。现行精确编辑的字节判断见[编辑契约](../optimization/to_verify/program-artifact-contract.md#模型编辑工具)。[外置原件反馈设计](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/completed/runtime-feedback-repair.md#L5) · 回放结果（`.tmp/runtime-feedback-declarations-20261106/final-review-regression/report.json`） · [反馈物化](../../src/personal_agent/application/conversation/context_materialization.py)

重复抓取的反馈按 `offloaded_output_refetch` 区分。Admission 仍按已提交外置结果的工具名和参数摘要判定。主请求生成新反馈时使用具名中英文提示，重建旧 Journal 时也按同一契约投影。已封存请求保留原文。以 `pw-104232` 第 18 轮三条原提议和第 19 轮完整请求做离线回放，检查拒绝、调用配对、两种语言及无修复建议。离线回放通过。三个重复提议仍被拒绝，三条后继工具消息与原调用配对，其他交互内容及第 25 轮 `page_size` 类型修复保持原样。报告保存在 `.tmp/tool-feedback-brief-20261110/result.json`。

### 9.2 其余硬编码问题的修正

| 出现场景 | 原问题 | 当前做法 |
| --- | --- | --- |
| 历史快照被拒作引用 | 指引固定使用内部读搜工具名。 | 复用原件读搜投影，按快照 ID 及当轮工具声明生成指引。快照仍不具备证据资格。 |
| 原生调用 ID 已绑定一次已提交动作 | 把 Runtime 管理的 `action_id` 列为可编辑参数。 | 先使用已提交结果，确需新操作时发起新的合法调用。 |
| 退役前的知识保存或删除被拦截 | 固定英文、内部工具名和共用来源说明缺少具体错误。 | 当时改用对应语言、实际位置和范围。退役决定见 [ADR 0061](../adr/0061-remove-local-knowledge-management.md)。 |

历史验证包含 12 项真实阶段及确定性反事实、8 项审查补充回放。E14 和 E22 正式入口覆盖保存、删除、确认和相应副作用反事实。当时的目标协议及证据由对应实施记录保存。[实施与验收](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/completed/runtime-feedback-repair.md#L13)
