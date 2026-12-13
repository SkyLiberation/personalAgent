# 架构边界与事实归属细则（ARC）

> 本细则在任务涉及架构分层、架构基线维护、业务事实、状态、Schema、Model、Repository、Port、Adapter、Application Capability、Runtime Mechanism、Product Aggregate、派生数据、缓存、物化投影或生产可达性时生效。现行实现从[工程架构入口](../architecture/README.md)定位。

本细则拥有本仓库的事实归属、分层与生产准入门禁。制定或维护架构决定见[架构设计与维护](../../.agents/skills/design-project-architecture/SKILL.md)。只读解释现有目录和调用链见 [Agent 代码设计分析](../../.agents/skills/analyze-agent-code-design/SKILL.md)。

## 1. 单一事实与单一写入口

业务事实必须遵守[根规范第 2.2 节](../../AGENTS.md#22-一个事实只有一个-owner)的单一归属和业务写入口。编码前须能逐字段说明责任主体、来源、写入者、生命周期、版本、失效条件和重建方式；不适用项说明原因，归属或写入规则不明确时不得编码。

同一业务事实的新旧权威字段双写、独立可写镜像及在多个业务写入口之间同步副本，均属于重复事实。validator、listener 或 converter 不能为这些重复写入口补救。由唯一来源受控刷新、面向业务只读的缓存与投影按[第 6.1 节](#61-派生缓存与投影)管理，其技术写入不构成第二业务写入口。外部协议在 Adapter 边界转换为内部契约，不属于维护第二份业务事实。

### 1.1 同一职责采用唯一契约

设计与实现必须遵守[根规范第 2.3 节](../../AGENTS.md#23-按业务职责设计架构并完整落实)的契约一致性要求。设计者必须先确定职责、适用范围和唯一契约，再逐项核对全部生产者与消费者；不能只迁移主路径或最常见的数据形态。

- 设计评审须列出该职责实际覆盖的输入形态、入口、标识与输出方式，核对类型、模型实际输入、工具返回、绑定或解析、反馈、恢复与权威文档是否遵循同一契约。对不适用项说明边界，不预建清单之外的能力。
- 同一职责的来源差异由既有边界转换为统一契约，不能把多个替代协议同时交给模型或调用方选择。具体资源编号与引用格式由对应契约拥有，不在架构规范写死某个业务场景。原始来源事实及外部协议按其责任主体保留，不为表面格式一致而篡改。
- 同一契约可以包含语义明确的不同操作或字段，也可以有实现同一 Port 的不同外部适配器。适配器有真实服务方或环境消费者，复用唯一业务入口与结果契约；等价绑定按 [CTX](context-memory-retrieval.md#3-capability-projection-与服务提供方绑定)，重试与恢复按 [EXE](agentic-execution.md#1-proposaladmission-与降级边界)执行，不能借此保留已替代协议或改变业务语义。不得借统一设计合并本来不同的权限、事实或决策归属，也不得为统一形式预建通用框架。
- 新方案接入时，必须在同一变更迁移全部受影响的生产者、消费者、说明和当前评测输入，删除被替代的字段、编号、解析、分支及指引。依据真实输入检查新契约可消费、旧契约不再接受，以及原始内容、来源与权限边界保持；验证类别遵守根规范，不新增单元测试。
- 候选比较只能在隔离代码身份或归档中进行，不能成为生产开关、别名、降级路径或模型可选的第二套方案。历史原始证据只读保留，不因迁移改写。真实兼容需求仅按[迁移边界](migration-release.md#1-迁移与兼容边界)处理，不能用“逐步统一”解释无期限并行。

- 唯一契约不限制实现数量。同一契约可以有多个实现：实现通过 Port 暴露、在 Composition Root 装配，替换实现不改变消费者可见的契约、权限与结果语义。实现数量由真实服务方或环境消费者决定，不为未来可能性预建第二套契约或空接口。
- 可替换实现必须声明它拥有的活跃资源、拆除顺序和替换时的存活边界；替换不得让已生效的权限、digest 或完成判定失效，也不得让消费者静默降级。跨持久执行、授权或恢复边界的替换按 [EXE](agentic-execution.md#1-proposaladmission-与降级边界) 与 [REL](migration-release.md#1-迁移与兼容边界) 处理。
- 被替代契约的说明按 [DOC 目录分工](../AGENTS.md#3-事实强度与文档生命周期) 进入历史落点，注明替代关系与时间，永不作为现行权威；现行正文不得继续描述已删除的字段、路径或装配参数。
- 现行正文中指向具体符号、参数、类型或行号锚点的引用必须有可执行的存在性核对；核对失败按一致性门禁不通过处理。

发现同一职责仍有未迁移分支或冲突说明时，一致性门禁不通过；不得以新方案局部成功宣称整体替换完成。

## 2. 决策所有权

决策权按[根规范第 2.2 节](../../AGENTS.md#22-一个事实只有一个-owner)分配。新增分支必须明确归属以下一种责任，不能同时充当建议、执行事实和完成判断：

`Semantic Decision`、`Deterministic Derivation`、`Policy Decision`、`Environment Fact`、`Execution Fact`、`Semantic Verification` 或 `Completion Decision`。

## 3. 强制术语与能力分层

系统目标是高内聚、低耦合、可替换、可验证、可恢复、可审计和可演进；这些目标不构成创建空壳层或提前抽象的理由。禁止把框架协议、运行机制、业务能力和产品生命周期并列称为“能力”或“运行形态”。

| 层次 | 定义与 owner | 典型内容 |
| --- | --- | --- |
| **Framework Protocol** | 跨业务成立的交互与权力不变量；不拥有业务事实 | Proposal/DecisionFeedback/Observation 契约，Execution/Verification/Completion 分离 |
| **Runtime Mechanism** | 实现 Port 并拥有必要技术执行事实；不决定业务目标或生命周期 | Model/Tool/Agent Adapter、Gateway、Queue/Lease、checkpoint/journal substrate、ArtifactRef、Trace |
| **Application Capability** | 用户可理解、可验收的业务动作；由唯一 Application Use Case 拥有语义、入口和结果契约 | grounded answer、删除知识、创建订阅、启动调查 |
| **Product Aggregate** | 拥有需要独立一致性和持久生命周期的 canonical business facts | Knowledge Item、ResearchSubscription |
| **Interface / Projection** | 转换协议或展示 canonical facts；禁止成为第二业务写入口 | API/CLI/消息 DTO、进度 View、Capability projection |

架构文档中未加限定的 `Capability` 一律指 **Application Capability**。Tool、MCP endpoint、Agent profile、Provider、Workflow 和 Project 都不得与其并列为同类能力：前四者是执行资源或机制，Workflow 是能力内部的固定编排，Project 是业务 Aggregate。`EffectiveCapabilities`、inventory 或模型可见 schema 只是按 identity、scope 和 policy 生成的只读投影，不拥有 capability definition、可用性或业务事实。

用户或顶层语义路由选择“完成什么”，而不是选择 Tool、Workflow 或 Project。Application Capability owner 根据已证明的契约调用 Service、Tool 或 Agent，执行具体 Workflow，或通过另一明确 Use Case 创建 durable Aggregate。直接 API 与 Agent 入口必须复用同一 Application 写入口。进入已准入 capability 后，模型可以按其公开 contract 提出 ToolCall 或 AgentDelegation 作为执行步骤，但不能借此改变 Goal、事实 owner 或用户产品路径。

## 4. Framework Capability 准入与边界

框架能力是 Framework Protocol 与 Runtime Mechanism 的组合。新增或抽取框架能力除满足变更证据与复杂度准入外，还必须同时证明：

1. 机制语义与具体业务无关，且被至少两个独立生产消费者需要；仅有一个消费者时，除非外部协议或安全边界强制标准化，否则保留在该 Application 内；
2. 有稳定 typed contract、owner、失败语义、版本或兼容边界及对应的 E2E 检查点或 Offline Eval 反事实；
3. 不拥有 intent、业务 payload、业务 pending 状态、领域合法迁移、语义完成标准或 canonical business facts；
4. 抽取后由 Application 通过 Port 使用，且删除的重复复杂度大于新增抽象、Registry 和适配成本；
5. 产品 E2E 仍从用户目标验证结果，不能以框架对象存在或 conformance test 代替。

框架可以统一 identity/scope 传播、Proposal/Feedback/Observation envelope、Policy/Admission/Gateway 协议、digest/幂等/审计原语、Queue/Lease、资源引用、Trace 以及 Verification/Completion 的阶段协议。具体 Application 或 Aggregate 必须继续拥有 Command payload、等待原因、审批后的合法迁移、补偿、Receipt 业务含义和 required result contract。

审批是边界范例：框架可规定认证、授权决策、确认绑定、digest 校验、审计和 typed outcome；Knowledge Lifecycle 拥有知识删除与恢复的待确认 Command、confirm/reject 后迁移和恢复行为。禁止创建通用 Approval、Task 或 Workflow 表成为第二事实 owner，也禁止要求所有业务机械实现 pause、resume 和 cancel 全套控制。

同一名称或结构若同时出现在 framework 与 domain，必须证明语义完全相同并由 framework contract 单一拥有；否则使用领域限定名称并保持独立。禁止用 converter 在两个独立可写的 `Decision`、`State`、`Receipt` 或 `Evidence` 模型间同步同一事实；来源事实与派生投影须区分契约和写入职责。

## 5. 依赖方向与模块职责

依赖方向与 Composition Root 装配遵守[根规范第 2.3 节](../../AGENTS.md#23-按业务职责设计架构并完整落实)，各层只承担以下职责。

- **Domain / Product Aggregate**：拥有 canonical facts、核心不变量、Command 适用性和确定性迁移；禁止依赖 LangGraph、ORM、模型或 MCP SDK、网络、UI 或 Prompt。
- **Application Capability**：接收 Use Case，协调 Domain、语义决策 Port、Governance Port 和 Runtime Port，并管理事务和阶段；不得猜测 payload、复制领域规则或把执行失败伪装成成功。
- **Semantic Decision implementation**：模型可提出 Goal、Intent、动态 Plan、下一步和语义验证；必须返回 typed Proposal，不能产生权限、执行事实或业务写入。
- **Governance / Runtime**：执行通用机械协议并返回 decision 或 result；不得创造 intent、target、payload、业务计划、业务 pending 状态或完成结论。
- **Interface / Adapter**：只做协议转换、身份解析、输入校验和 Port 适配；不得补全业务语义、选择业务流程或隐式创建 Aggregate。
- **Observability / Evaluation**：记录和评估事实，不改变生产业务行为。

框架对象不得跨模块成为业务契约。Repository 只保存 Domain 或 Application 认可的事实或获准派生投影；依赖装配集中在 Composition Root；禁止循环依赖和跨层反向调用。分层用于约束职责，不要求每项功能机械创建全部目录、Interface 或 Adapter。

## 6. Canonical Model 与状态

以下角色必须区分权力、写入者与生命周期，禁止同一 Model 混装它们的事实归属或写入职责：

- Definition：不可变定义；
- Proposal/Command：建议或请求发生什么；
- Event/Receipt：已经发生什么；
- Runtime Projection：当前执行视图；
- View/DTO：展示结构。

组合返回值、恢复快照和展示视图可引用这些角色的 typed 数据，并保留各自来源与写入边界；承载多类数据本身不要求拆成多个持久化模型。

权威事实的持久化须有恢复、审计、重放、授权或审批边界、长生命周期一致性等真实需求。派生值的持久化可以服务已确认的读取成本、延迟或索引查询需求，按第 6.1 节准入。“以后可能有用”不是理由。

Event 只记录已发生事实。只有具有恢复、审计、重放或长生命周期消费者的核心 Aggregate 才使用完整 Event 与 Projection；固定小状态机不得默认事件化。

内部 identity 和 scope 使用 typed 值，不接受空身份或无校验 raw dict；外部字符串在入口解析，不能把传输字面量当作授权事实。Identity、reference 或 status 跨阶段沿用时，明确权威生效与失效条件、合法消费者和边界断言，不因值相同隐式继承权限。语义边界不变时可沿用同一值，禁止为形式分层复制 ID。读取、检索、工具、Artifact 和 Memory 携带并校验适用作用域，不机械要求每种资源都有 tenant、thread 和 task。

### 6.1 派生缓存与投影

缓存、物化视图和检索索引可以持久化。来源事实继续由原 canonical owner 管理，派生存储只承担明确的读取或查询契约；业务修改经过原业务写入口，派生存储由明确的刷新责任主体维护。

1. **必要性与成本**：说明真实写入者与读取消费者、已观察到的查询需求、延迟或重复计算成本，并比较直接读取或即时计算。评估净收益时计入存储、刷新和一致性维护成本；在明确责任边界内实现必要机制，不因允许缓存预建通用框架。
2. **来源与版本**：能够定位全部来源及决定结果的派生规则。按失效与校验需要绑定来源版本、算法或配置版本；内部引用与元数据遵守 typed contract。元数据可归属条目或整批投影，不机械新增逐字段版本、ID 或状态。
3. **受控刷新与重建**：只有声明的派生写入路径可刷新、删除或重建，不接受独立业务编辑或向来源回写。明确来源更新、删除和派生规则变化的失效或刷新策略，按一致性契约选择版本校验、受控通知或有效期限，不机械新增同步事件链。增量刷新须处理重复、乱序及并发更新，防止旧版本覆盖新版本。重建从声明的来源读取，不重新执行外部副作用；发布的投影与其版本必须对应。
4. **一致性与失败语义**：明确强一致或允许的陈旧范围、刷新时机，以及缺失、过期和刷新失败时的行为。可按契约读取权威来源、重算或返回明确失败，不能默认成功。权限、审批、执行准入和完成判定须使用当前权威事实，或经权威版本与适用撤销机制校验仍有效的投影；缓存期限本身不能证明有效。
5. **权限与作用域**：隔离并校验实际影响结果的身份、作用域与可见范围。访问派生内容仍按当前授权做 Visibility，权限撤销或来源删除使内容不再可见时，不得因缓存命中继续暴露内容；不能只依赖生成缓存时的权限过滤。
6. **验证与退出**：按 [EVD 实际影响](change-evidence.md#12-按实际影响选择证据)取得适用证据。覆盖实际采用机制的未命中重建、来源更新与删除、版本变化，以及适用的陈旧拒绝和权限撤销；增量刷新另覆盖重复或乱序。核对约定读取结果、成本与失效边界，收益不成立时清理派生存储及无消费者刷新路径，不为每个缓存强制完整产品矩阵。

模型摘要、向量或外部响应的再生成不保证与原值相同。声明其再生成语义，保留决定复用有效性的已知模型、配置、来源快照或外部版本；无法确认的变化按声明的失效边界处理。需要审计、重放或恢复的原始输出由既有 Artifact、Journal 或对应事实 owner 保留，再采样不能代替原证据。技术缓存是否持久化与原始证据是否必须保存分别判断。

## 7. 生产可达性

能力落地形成正式入口、Application、真实依赖及适用核验到用户结果的最小纵向切片；仅在契约需要时引入持久化或独立 Aggregate，不能为补齐路径图新增空层。独立用例不能拼成组合能力证据。

新增生产结构按[根规范第 2.3 节](../../AGENTS.md#23-按业务职责设计架构并完整落实)说明职责、正式入口、构造或装配点、真实调用方与消费者；持久化事实或投影还须有真实写读者，注入式协作者须在 Composition Root 装配。

新增业务机制须用移除或停止消费该机制后的反事实，证明用户结果或关键约束缺失。严格保持行为的职责拆分、类型提取和辅助模块，可按 [EVD 证据选择](change-evidence.md#12-按实际影响选择证据)用职责、依赖、调用关系、契约对照及适用回放证明必要性，不为每个结构新增独立删除样本。职责或消费者无法确认时停止该新增结构准入；已确认无职责或真实消费者的新增结构应删除，不得以阶段名称或未来接入保留。

Test Double 与真实接入的证据范围遵守[QLT](quality-security.md#1-测试职责与覆盖)。不可控第三方的 Fake 须实现生产 Port，并在离线样本中核对替代边界；宣称真实交付或上线前，仍须通过对应真实环境 smoke 或 E2E。

## 8. 架构基线与持续演进

**后续设计、开发、重构和评审以 `docs/architecture/` 的现行框架为事实基线，按 [EVD 方案选择原则](change-evidence.md#5-复杂度说明complexity-justification)决定沿用、修正或替换，并随真实需求和证据维护框架。** 架构约束、代码实际落点和产品验证状态分别判断；当前目录布局与约束的差异由[代码地图](../architecture/code-map.md)明确，不将这些差异扩大为新增旁路的依据，也不为目录整齐启动范围外重构。

1. **修改前定位**：从[架构入口](../architecture/README.md)定位相关能力、事实 owner、typed 契约、正式入口、直接消费者和装配点。现行责任入口合理适用时复用，需调整时按第 3 项修订并迁移；新功能先落在拥有业务语义的 Application，满足第 4 节后才抽为跨业务机制。
2. **设计先做架构分析**：制定方案时按[第 8.1 节](#81-设计阶段的架构分析)分析现行责任、契约和依赖，再确定模块、目录、调用关系及代码落点；分析写入 [EVD 要求的唯一设计](change-evidence.md#7-强制开发与设计流程)，不能到实现前或事后才补。沿用既有边界也须给出可定位依据，不新建重复架构方案或审批流程。
3. **调整有依据且同步落地**：职责、依赖或协议确需改变时，先依据分类证据更新设计；实质边界决定按 [REL](migration-release.md#2-adr-准入)记录 ADR。在同一变更迁移生产者与消费者、装配和必要检查，更新架构及受影响专题，删除旧正文与实现，不允许代码和架构长期并行两套契约。
4. **机制不能侵占业务**：日志、计量、协议内重试等按 [COD 横切约束](code-structure.md#51-横切关注点与显式组合)显式组合。业务权限、合法迁移和完成标准保持在各自 owner；禁止通过通用 Hook、事件监听、动态导入或共享底层模块转移业务责任。
5. **评审核对真实边界**：包间允许直接依赖由 [`check_layers.py`](../../scripts/check_layers.py)拥有，变更不能仅为消除报错扩大允许集合；同一变更说明新增边的责任与必要性并同步文档。文档入口与链接由 [`check_dev_spec.py`](../../scripts/check_dev_spec.py)检查；事实归属、实际可达性和用户结果另按适用证据验收，不能由静态通过替代。

### 8.1 设计阶段的架构分析

**架构分析是确定方案结构的前置工作，不是实现后的说明。** 设计、优化及重构方案须先核对现行架构、代码地图和实际调用方，判断责任与契约是否合理适用，再决定沿用、修正或替换及代码安排。不能只列待建文件、借目录名断定分层、照搬外部项目布局，或先定抽象与模块后补归属理由。

在同一设计中写清下表适用内容；以事实坐标和取舍支撑结论，不以标题齐全代替分析。

| 分析内容 | 必须回答的问题 |
| --- | --- |
| 当前路径与问题归属 | 正式入口、直接调用方、现有契约和装配点在哪里；缺口属于用户业务动作、领域事实还是运行机制 |
| 职责、事实与权力 | 用户目标、开放语义、权限、执行事实、持久状态和完成标准分别由谁拥有；沿用或调整哪些边界，如何避免平行 owner |
| 依赖与数据流 | 谁通过哪个 typed Port 调用谁，输入输出及引用如何传递；新增依赖的方向和必要性，是否跨越权限、恢复或副作用边界 |
| 复用与替换依据 | 哪些现有入口、工具、存储和执行器合理适用，哪些需修正或替换；所选方案相对继续修补的收益、复杂度及迁移与维护成本，新增结构为什么必要 |
| 装配、消费与迁移 | 新结构的正式入口、Composition Root、真实生产消费者和恢复消费者；旧路径、重复契约及受影响文档如何在同一变更迁移或删除 |
| 验证与架构影响 | 如何检查原边界保持、新依赖合法和用户结果；哪些是已核实事实、设计决定或待证假设，需要同步哪些架构正文及检查规则 |

分析深度与改动规模相称，可用短段落或表格，不要求每项另设章节。严格复用现有边界时，定位原责任与调用链并说明保持依据即可；不为证明做过分析而新增层、类型或产品测试。纯文档修正与无方案实施的只读分析仍按 DOC 记录事实和限制，不制造代码架构改动。

责任、依赖或装配依据不清楚时，相应代码安排只能记为待定候选；先完成定位或修订设计，再推进依赖该结构的实验、实施与评审。分析发现现行架构需要调整时执行第 8 节及 REL，不以“需要通用能力”为由绕开框架准入。
