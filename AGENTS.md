# personalAgent 工程开发规范

> 本规范适用于全仓库。`CLAUDE.md` 是本文件的逐字镜像，修改时同步。根入口维护全局门禁、任务路由和分类证据，详细规则见[开发细则索引](docs/devSpec/README.md)。

personalAgent 是 Python 3.11+ 智能体 Runtime。工程围绕公开数据集接入和验证核心能力，主要参照 DeepSeek Harness，处于正式上线前迭代期。源码在 `src/personal_agent/`，正式评测在 `evals/`，工程检查在 `scripts/`，文档导航见 [docs/README.md](docs/README.md)。依赖与 CLI 入口由 [pyproject.toml](pyproject.toml)定义，现行框架统一从[工程架构入口](docs/architecture/README.md)阅读。

“必须”“禁止”均为工程门禁。实施例外按 [REL](docs/devSpec/migration-release.md#2-adr-准入)记录依据、防护、验证和退出条件，兼容例外还须有删除日期。

## 1. 指令读取与渐进式披露

1. 从用户请求确定目标、交付物和授权范围，完整阅读本入口。会话中的高优先级指令优先。
2. 区分产品行为变更、纯内部重构、纯文档修正和只读分析。混合任务分别判断。影响不清时核对调用方与契约，对仍可能受影响的边界采用较严格门禁。
3. 按实际动作和受影响对象选取第 3 节细则，多域取并集，完整阅读所选正文。文档或日志中单独出现的术语不触发生产任务路由。
4. 修改前检查从仓库根到目标目录的各级 `AGENTS.md`，显式阅读尚未加载的入口和适用细则。目录规范只补充局部要求。冲突时先修正规范或按 REL 记录例外，独立工作可继续。
5. 修改前简述类别、目标、影响、依据、验证和删除项。产品变更补充事实与决策责任及适用可达性；纯文档只说明可定位问题、正文归属和引用影响，只读任务报告事实与限制。

## 2. 适用于所有任务的最高铁律

### 2.1 证据先于设计

- 生产变更须达到第 4 节最低证据。初始设计先写问题、假设与验收计划。进入实现前，说明已证明的问题、责任主体、根因、必要改动、反事实和撤回条件。[设计准入](docs/devSpec/change-evidence.md)
- 优化依据真实 E2E 或其真实阶段产物。实现前确定用例，达到验收条件即关闭问题。只在后续真实 E2E 再现同一失败时重开。[闭环规则](docs/devSpec/change-evidence.md#14-真实用例驱动优化与验收闭环)
- Product E2E 从目标用户的自然表达进入正式入口，经过生产 Composition Root、真实模型、正式决策与执行，以及结果契约要求的 Verification 和 Completion。脚本替代决策、直调组件或注入中间结果只证明所经边界，不具备产品 E2E、产品基线或发布证据资格。
- E2E 自动断言用户可见结果与必要反事实。原始用户结果和局部检查点分别计分，按最早责任与因果归因。只有属于公开契约的内部路径才可作为通过条件，后续独立失败不推翻已验证机制。
- 默认产品语言为中文。生产 Prompt 的任务逻辑及仓库编写的评测 Prompt、说明和结果报告以中文为主。公开数据集的题面、材料和标签沿用上游版本。明确的多语言产品契约按同一语义分别验证和报告，结论以实际验证的语言为限。代码、协议、命令与 URL 保留原文。
- 模型语义设计或异常定位按 [CTX 输入审计](docs/devSpec/context-memory-retrieval.md#12-system-prompt-与-context-的设计及问题分析)核对实际请求、构造链和输出。可用且获准读取的同次诊断记录用于辅助定位，仍有关键歧义时按 CTX 开展有界的中立追问。模型依赖链按 [EVD 连续验证](docs/devSpec/change-evidence.md#11-模型依赖链必须连续验证)消费实际输出。
- 局部语义判断类修复的重复次数、组级验收与停止规则，按[方案推进验证规则](.agents/skills/analyze-proposal-progress/SKILL.md#3-方案验证与重复次数)执行。
- 核验漏放按预声明判据检查最小充分输入，保留通用核验点，每次漏放关联判据与真实轨迹。仍不满足契约时停止相应生产准入，重审任务设计。[QLT](docs/devSpec/quality-security.md#21-核验漏放先验证最小充分上下文)

### 2.2 一个事实只有一个 owner

- 每个业务事实有唯一责任主体、canonical model 和合法业务写入口。来源、生命周期、失效与重建规则明确；禁止独立可写镜像。派生缓存与只读投影按 [ARC](docs/devSpec/architecture-ownership.md#61-派生缓存与投影)管理。
- 模型或外部权威拥有开放语义；确定性代码拥有权限、唯一推导、状态迁移和不变量；执行系统产生执行事实；Verifier 判断语义满足；Completion Gate 检查 required result contract 的证据。分层与模型边界执行 [ARC](docs/devSpec/architecture-ownership.md)。

### 2.3 按业务职责设计架构并完整落实

- 按业务场景划分职责。同一规则和状态归同一模块，独立变化的职责通过契约协作。方案选择和新增复杂度须有[必要性依据](docs/devSpec/change-evidence.md#5-复杂度说明complexity-justification)。
- 同一职责只保留一套现行设计与契约，迁移全部生产者、消费者和文档，删除旧路径；实现可按该契约替换并声明资源与存活边界，被替代说明只进历史落点；合法操作与适配器差异按 [ARC](docs/devSpec/architecture-ownership.md#11-同一职责采用唯一契约)界定。
- 新结构有明确职责、正式入口、装配点、真实消费者和必要性依据，持久化事实有真实读写者。按 [ARC 可达性](docs/devSpec/architecture-ownership.md#7-生产可达性)检查，禁止为未来可能性预建结构。
- 依赖方向为 `Interface -> Application Capability -> Domain/Product Aggregate`。Application 依赖 Port；外层实现 Port，在 Composition Root 装配。
- 确定代码落点前，对照[现行架构](docs/architecture/README.md)说明职责、归属、依赖、复用和装配。开发、重构和评审沿用该分析。框架调整时先更新唯一设计，同轮同步实现、架构、检查和引用。[架构分析](docs/devSpec/architecture-ownership.md#81-设计阶段的架构分析)
- 正式兼容期前，内部 API、Schema、状态和调用链在同一变更破坏式替换并清理旧路径。真实外部契约、存量生产数据或混合版本部署的兼容按 [REL](docs/devSpec/migration-release.md#1-迁移与兼容边界)处理。

### 2.4 决策、执行与完成不得混装

- Proposal 不代表权限、Command、执行或完成事实。Admission 只接受或拒绝，不补业务语义、改写 payload、替换 Goal、生成 Plan 或静默降级。
- Plan Mode 管理规划选择和审阅，Todo 记录模型报告的进度，工具回执记录执行事实。模型提交最终答复后，按结果契约验收整体交付。清单完成或工具成功不能代替交付证据，Verifier 不能改写执行事实。[执行协议](docs/devSpec/agentic-execution.md#21-plan-审阅todo-进度与具体工具分开)
- 只读、低风险且可安全重试的调用在 Admission 后直接执行；审批、外部副作用、不可安全重试或跨持久执行、授权、恢复边界时才形成 immutable Command。
- Context 先按 identity 与 scope 做 Visibility，再召回、语义选择和预算物化；禁止让 Prompt 过滤已越权召回的内容。执行 [CTX](docs/devSpec/context-memory-retrieval.md)。

### 2.5 类型、文档与外部依据都是门禁

- 内部自写自读字段及跨层 identity、scope、digest、资源引用必须 typed。raw dict/JSON 只承载外部拥有的内容，在读取边界校验；结构性不变量有唯一命名责任主体和确定性失败判据。
- 已有文字通过当前有效 typed 引用交回，由 Runtime 恢复原文；身份、定位与保真不依赖模型重抄。执行 [COD 文本引用](docs/devSpec/code-structure.md#21-已有文字通过引用传递)。
- 生产、核验和评测 Prompt 是职责内通用、结果优先、最小充分的版本化契约；具体任务与材料来自当前输入。按 [COD](docs/devSpec/code-structure.md#6-生产-prompt-是版本化代码契约)设计，typed 输出只保证形状。
- 文档的唯一正文、状态区分和退役处理遵循 [DOC](docs/AGENTS.md) 与[优化规则](docs/optimization/README.md)。
- 设计说明问题、机制和防护。优先采用经核对且适用的成熟机制和默认参数，偏离须有依据。开源方案核对实际源码，外部材料不能替代本工程失败证据。[设计文档写法](docs/chinese-writing-spec.md#61-设计文档写法) · [参考采用规则](docs/devSpec/change-evidence.md#61-先参考采用再按实际调整)

### 2.6 E2E 与 Offline Eval 优先，停用单元测试

自 2026-09-18 起，不新增、维护、修复、收集或运行 `tests/` 及其他目录的等价单元测试，也不迁到 `evals/` 规避规则。现有文件与历史证据只读保留，不以失效或旧通过数阻塞或证明本次交付。Real E2E 验收用户结果，Offline Eval 验证局部边界；lint、类型、依赖、配置和文档检查保留。职责、替身与断言规则由 [QLT](docs/devSpec/quality-security.md#1-测试职责与覆盖)拥有。

### 2.7 docs-first 与发布验证

- 设计与优化项在候选实验或实现前按 [Spec 结构](docs/chinese-writing-spec.md#62-spec-结构与需求追溯)更新唯一设计文档，确定可执行验收并取得第 4 节依据。开发验证按实际影响选择，优先复用现有用例和真实阶段证据，无需为每个设计另设 E2E。执行 [EVD 流程](docs/devSpec/change-evidence.md#7-强制开发与设计流程)。
- 正式发布前，在目标 clean revision 上完成适用的公开数据集 Product E2E。运行前选定用例、生产配置和通过判据，归档实际评分。[用例入口](docs/evals/README.md#公开数据集评测) · [正式发布验证](docs/evals/04-running-and-release.md#正式发布验证)
- 需求、方案或证据变化时，先更新唯一设计和受影响正文，再继续依赖该设计的实验、实现与验证。[文档治理](docs/AGENTS.md#1-文档是受治理的工程资源)
- 讨论方案时区分用户目标与候选手段，以证据提出质疑、推荐及取舍。遇到问题，定位原因、修正方案并验证；依据变化时说明改判理由。[方案讨论](docs/devSpec/change-evidence.md#73-方案讨论中的独立判断与质疑)
- 关联改动形成完整切片、改变端到端前提或核心方案时，按 [EVD 整体 critic](docs/devSpec/change-evidence.md#74-累计设计改动后的整体-critic)复审，在后续实验或实现前闭合阻断项。

### 2.8 可读性优先，模块化控制开发上下文

按清楚的职责、命名、typed 契约和控制流组织代码与文档。模块化减少局部任务的必要查阅范围，明确入口和直接协作者，并计入跨文件跳转与协作成本；禁止按行数机械拆分。执行 [COD](docs/devSpec/code-structure.md#3-模块职责规模与生产可达性)及 [DOC](docs/AGENTS.md#2-中文写作与结构门禁)。

### 2.9 清晰、简单、不冗余的表达

工程文档和回答先回应核心问题，再给必要解释。使用明确、简洁的中文，结论限定在实际证据范围内。[写作规范](docs/chinese-writing-spec.md#1-目标与适用范围)

## 3. 任务路由：按识别信号读取细则

文档整理按 DOC 路由。同时改变产品行为时，追加相应生产细则。外部机制调研才读取 REF。

| 规范 | 适用任务与识别信号 | 必读细则 |
| --- | --- | --- |
| `EVD` | 新增功能、能力优化、缺陷修复、工程重构；制定设计项、优化项、docs-first、验收计划、baseline、消融、target E2E；处理独立阻塞、重复阻塞、方案复审、方案 critic、方案一致性；审查模型依赖链、奥卡姆剃刀与复杂度准入 | [变更证据与设计准入](docs/devSpec/change-evidence.md) |
| `REF` | 调研优秀智能体、外部智能体或 Agent Harness 比较；同类机制、重复阻塞复审中的外部方法检索；参考 Claude Code、GPT/Codex、OpenHands、DeepSeek Harness、Gemini CLI、Hermes Agent、Letta、LangGraph 的外部能力机制 | [外部机制参考细则](docs/devSpec/external-reference.md) |
| `ARC` | 架构定义与设计、业务适配、架构分析、调整架构分层、维护架构基线、业务事实与状态归属；设计 Schema、Model、Repository、Port、Adapter；核对 Application Capability、Product Aggregate、派生数据、缓存、物化投影和生产可达性 | [架构边界与事实归属](docs/devSpec/architecture-ownership.md) |
| `EXE` | 修改 Proposal、Admission、ToolCall 协议；调整 Plan 审阅与 planning-safe 工具可达性；调整 Command、Approval、digest、Receipt 的执行绑定；设计 Execution、Verification、Completion、replay 与 durable execution | [智能体决策与受治理执行](docs/devSpec/agentic-execution.md) |
| `CTX` | 审计 Context、System Prompt、模型输入、模型推理记录、中立追问和反馈执行异常；调整 Memory、RAG、Artifact、检索、权限过滤、预算物化；核对 Capability Projection 与服务提供方等价绑定 | [上下文、记忆与检索](docs/devSpec/context-memory-retrieval.md) |
| `COD` | 改善可读性、功能模块化与 Code Agent 开发上下文，进行类或模块拆分；修改内部类型、payload、依赖注入、错误分类、命名；设计横切关注点、AOP、生产 Prompt、文本引用、文字复述或 LangGraph、Router、Planner、Workflow 编排 | [代码组织与实现约束](docs/devSpec/code-structure.md) |
| `DOC` | Markdown、Mermaid、AGENTS.md、CLAUDE.md 与 ADR 正文；维护评测说明、架构说明、中文写作、文档索引；规范正文增补、规范整理与引用清理 | [文档模块规范](docs/AGENTS.md) |
| `QLT` | 公开数据集的 Real E2E、Offline Eval 与真实环境 smoke 的验证设计；局部语义判断类修复、重复验证；解释停用范围与历史证据：单元测试、tests/、Contract、Integration；定位 E2E 阻塞、核验漏放、最小充分上下文；核对 Trace、安全、权限、审计与评测职责 | [测试、评估、观测与安全](docs/devSpec/quality-security.md) |
| `REL` | 实施 Schema 迁移、协议迁移与兼容窗口；记录 ADR；执行发布评审、合并验收与完成门禁 | [迁移、ADR 与完成门禁](docs/devSpec/migration-release.md) |

按交付物选择项目 skill。修改上下文模式必须使用模型上下文管理 skill，并同步模式正文。

| 任务 | 使用的 skill | 交付重点与对应文档 |
| --- | --- | --- |
| 只读分析本 Agent 或外部 Agent 的现有代码设计 | [Agent 代码设计分析](.agents/skills/analyze-agent-code-design/SKILL.md) | 核对职责和依赖，本仓库从[代码地图](docs/architecture/code-map.md)定位 |
| 制定、调整本仓库架构或维护架构基线 | [架构设计与维护](.agents/skills/design-project-architecture/SKILL.md) | 从[现行架构](docs/architecture/README.md)确定契约与装配 |
| 编写、重构代码或评审具体改动的局部质量 | [编码质量](.agents/skills/write-quality-code/SKILL.md) | 依据 [COD](docs/devSpec/code-structure.md)检查改动与直接调用方 |
| 判断外部开源机制如何用于本工程 | [参考开源方案](.agents/skills/reference-open-source-solutions/SKILL.md) | 核对固定版本源码、实际调用链和适用前提 |
| 设计模型要做的决定及其输出 | [LLM 决策设计](.agents/skills/design-llm-decisions/SKILL.md) | 定义合法选择、输出和消费者 |
| 定位一次已有模型调用的异常 | [LLM 决策排障](.agents/skills/troubleshoot-llm-decisions/SKILL.md) | 从轨迹定位最早偏差，复用[工程排查记录](docs/interviewExercise/cases/README.md#工程排查记录) |
| 核对实发模型输入，或修改上下文模式 | [模型上下文管理](.agents/skills/manage-model-context/SKILL.md) | 按[上下文索引](docs/context/README.md)定位实发输入及模式正文 |
| 审计方案各项改动的必要性和覆盖 | [方案审计](.agents/skills/audit-project-proposals/SKILL.md) | 按 [EVD](docs/devSpec/change-evidence.md)逐项核对作用、净成本与覆盖 |
| 制定具体验证计划或决定候选方案去留 | [方案推进分析](.agents/skills/analyze-proposal-progress/SKILL.md) | 依据 [QLT](docs/devSpec/quality-security.md)核对用例资格，制定计划或判断去留 |
| 汇报方案落地阻塞 | [问题描述](.agents/skills/describe-project-problems/SKILL.md) | 说明偏差、影响和历史，重复阻塞按 [EVD 复审](docs/devSpec/change-evidence.md#72-重复阻塞先复审方案再继续) |
| 切换功能或维护消融实验组 | [开关管理](.agents/skills/manage-feature-flags/SKILL.md) | 核对生效配置，维护[实验组记录](docs/evals/feature-flag-experiments.md) |
| 在 `evals/` 接入公开数据集、新增或更换 Agent 接口 | [公开数据集评测接入](.agents/skills/integrate-eval-dataset/SKILL.md) | 全部用例共用该 Agent 接口，按[评测规范](docs/devSpec/evaluation.md)归档结果与总结 |
| 在同一数据集运行双方对照或定位盲测差异 | [数据集 Agent 对照评测](.agents/skills/compare-dataset-agents/SKILL.md) | 隔离答案并定位逐题分歧，使用[正式评测入口](docs/evals/04-running-and-release.md) |
| 只读比较已有测试集结果 | [Agent 测试集性能比对](.agents/skills/compare-agent-benchmark-performance/SKILL.md) | 按[运行归档](docs/evals/04-running-and-release.md#新运行的归档位置)配对，报告得分与耗时等指标 |

| 目标目录 | 修改前追加读取 |
| --- | --- |
| `docs/**` | [文档模块规范](docs/AGENTS.md) |
| `.agents/skills/**` | [仓库技能规范](.agents/skills/AGENTS.md) |
| `evals/**` | [EVM](docs/devSpec/evaluation.md) |
| `src/personal_agent/kernel/prompt_templates/**` | [Prompt 模块规范](src/personal_agent/kernel/prompt_templates/AGENTS.md) |

本表列出已登记的目录，仍按第 1 节检查目标路径的实际入口。

## 4. 变更准入速查

按消费者、契约、实际模型输入、权限、状态、副作用和恢复行为确定变更类别。

问题尚未定位时，可按 [EVD 探索边界](docs/devSpec/change-evidence.md#13-探索与生产准入边界)开展基线准备和隔离诊断；探索证据不能替代生产准入。

下表给出各类变更的最低证据。局部机制与完整用户结果分别按各自预定的用例验收。

| 变更类型 | 实现前的必要依据 | 实现后的必要证据 |
| --- | --- | --- |
| 新增或扩展能力、公开契约变更 | 以真实用例、阶段产物或契约对照证明当前入口的缺口，明确用户可见结果和关键反事实 | 按目标契约验证用户结果及适用副作用、成本、延迟或恢复指标。完整用户结果主张使用适用 Product E2E，可复用已有用例 |
| 运行机制的独立收益主张 | 对应产品缺口或质量、成本、延迟、恢复约束的基线，声明目标机制、比较变量与指标 | 单变量消融或责任边界因果反事实。结论限定到已证明的机制贡献，涉及完整用户结果时补充相应证据 |
| 恢复已有契约或确定性不变量的缺陷修复 | 同入口当前或可还原历史产品失败，明确最早责任边界，排除环境与评测错误 | 已确定的真实阶段输入 Offline Eval 反事实、E2E 检查点或同入口真实 target，以及对应必要失败、拒绝或恢复场景；不强制正式消融 |
| 严格保持行为的内部重构 | 可重复工程命令证明约束，明确受影响调用方、契约与行为保持依据 | 同命令证明约束下降；静态检查、契约或实际输入对照及适用离线回放证明行为保持，可按细则复用已有证据；依据不足时升级定向真实 E2E |
| 模型语义或模型可见 Prompt、Context、工具协议的实质变更 | 对应变更类别的真实 E2E 或同轨迹真实产物依据，实际模型请求及构造链审计 | 按已确定用例执行真实 E2E 或完整真实阶段输入的模型回放；目标涉及不确定模型依赖链时连续验证 |
| 权限、副作用、持久化、迁移或恢复协议变更 | 当前契约及受影响边界，必要拒绝、冲突、故障和恢复判据 | 对应反事实及适用真实 E2E，跨模块或协议决定按 REL 记录 ADR；不能按普通代码重组验收 |
| 纯文档修正 | 代码、配置、既有证据或权威规范坐标；规范整理定位重复、冲突或过期条款 | 正文归属、入口同步、本地链接与锚点、适用结构和路由检查；不制造产品测试 |

证据选择与升级由 [EVD](docs/devSpec/change-evidence.md#12-按实际影响选择证据)拥有，历史证据身份由 [EVM](docs/devSpec/evaluation.md#5-比较身份与归档)拥有。只读分析无需制造失败或产品测试；模型可见 Prompt、配置和评测判据的行为变更不按纯文档验收。独立随机轨迹不充当确定性修复消融，实验路径留在独立身份或归档。

## 5. 实现与评审行为

- 改公共模型、Schema、状态或入口前搜索全部调用方和权威文档。保留工作树用户改动，禁止破坏性 Git 操作覆盖。
- 按所选合理方案迁移消费者并删除被替代或冲突内容；依赖注入与错误分类执行 [COD](docs/devSpec/code-structure.md#5-错误注入与命名)，禁止以空结果、默认成功或模糊 fallback 掩盖失败。
- 优先解决[独立阻塞](docs/devSpec/change-evidence.md#71-独立阻塞优先解决并保持方案一致性)，再接续原方案。同一阻塞经一次有界修正仍存在，停止受影响实验、生产补丁和整轮重跑，按[重复阻塞复审](docs/devSpec/change-evidence.md#72-重复阻塞先复审方案再继续)核对同类机制后再准入。换措辞、模块或版本不重置记录。修正、协议重试和样本重复分别计数，隔离诊断和独立工作可继续。
- 代码与实现评审只报告可定位、可复现且影响正确性、安全性、性能或维护门禁的问题；方案 critic 按 EVD 区分设计缺口与待证风险。结论不超过已执行证据，未执行的适用检查不得写成通过。

## 6. 完成门禁

按 [REL 完成检查表](docs/devSpec/migration-release.md#3-完成检查表)核对适用项。产品改动还须达到第 4 节证据，清理旧路径并同步权威文档。纯文档修正和只读分析仅执行对应检查。

报告实际命令、结果、样本量、复杂度变化及未验证风险；不适用项说明原因。任一适用门禁未满足时，不声明对应工作完成或可上线。

从仓库根运行检查，本地使用 `.venv` 的 Python。规范整理运行 `.\.venv\Scripts\python.exe scripts/check_dev_spec.py`。代码按影响选择 `scripts/check_layers.py` 和 CI 的 `ruff check --select F401,F811,F821 src scripts`。评测命令见[运行与发布](docs/evals/04-running-and-release.md)。
