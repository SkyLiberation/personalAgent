# Skill 加载与目录投影重构 Spec

**问题编号** `CONVERSATION-SKILL-LOADING-001`　**日期** 2026-11-30　**状态** 候选设计，待实现与验收

将一次模型请求的技能目录解析收敛为一次，将一次获准加载的技能包选择收敛为一次。用选中的技能包提供正文和脚本资源。技能脚本继续通过当前任务的已提交回执进入 Bash，首阶段以消除重复计算和职责交接为目标。

## 1. 问题与依据

范围是 Web、CLI 和飞书共用的 Conversation 技能发现与加载链路，主要使用者是通过 `tool_load_skill` 获取流程说明或随包脚本的 Agent。现行行为由 [Skill 专题](../../context/skill.md)和[脚本资源决定](../../adr/0058-skill-script-resources.md)维护。本 Spec 定义候选及其验收。

| 已核实的问题 | 现行实现与影响 |
| --- | --- |
| 同一份请求两次合并可见技能目录 | `ConversationService` 先调用 `SkillCatalog.visible()` 判断加载工具是否可用，再用相同作用域生成 `<available_skills>`。每次 `visible()` 都重新合并来源并选择同名项。两段逻辑分别位于[工具筛选](../../../src/personal_agent/application/conversation/service.py#L2773)和[请求构造](../../../src/personal_agent/application/conversation/service.py#L2381)。 |
| 同一次加载两次选择技能来源 | `load_skill` 已经选出技能并返回正文、名称和来源。启用 Bash 时，Conversation 再用名称查询可见目录，取得包目录并准备脚本。两个消费方对同一次调用各做一次同名选择。[加载工具](../../../src/personal_agent/tools/load_skill.py#L30) · [脚本准备](../../../src/personal_agent/application/conversation/service.py#L3445) |
| 相同目录反复进入请求 | Netflix Task 2 的一份 Web 实跑归档中，106 份声明加载工具的实际 HTTP 请求都带有同一份目录，整题实际只调用一次 `tool_load_skill`。首次加载前目录在 `messages[2]`，加载后下一次请求的 `messages[3]` 已有正文回执，`messages[4]` 再发送同一条目录，其中 `name` 为 `longds-bench`。该样本证明目录重复构造与发送，缓存成本和用户收益待量化。[加载前请求](../../../.tmp/longds-task2-deepseek-flash-pair-20261128/personal/sdk/593febcdbcd44f5b8218ce2f989a1997.http.request.json) · [加载后请求](../../../.tmp/longds-task2-deepseek-flash-pair-20261128/personal/sdk/c3d507cf34ba45d5a3bd553f18e61340.http.request.json) |

## 2. 需求与行为规格

| 编号 | 触发条件与验收结果 |
| --- | --- |
| `SKL-1` | 在一份请求构造中，可见技能目录只合并一次。能力筛选和目录渲染消费同一结果。目录更新、压缩引起的运行输入刷新以新投影为准。技能工具的可用性、消息位置和原生定义可通过实发请求对照。 |
| `SKL-2` | 网关接纳 `tool_load_skill(name)` 后，`SkillCatalog` 只做一次优先级选择。正文和可选脚本由同一获准包产生。未知、不可见、禁止模型调用的技能按现有工具拒绝语义处理。 |
| `SKL-3` | 当前任务具有适用 Bash 绑定且工具组启用时，成功回执可以提供脚本根与引用。脚本准备失败时，Conversation 提交失败回执。Bash 准入以已提交的当前任务资源为准，冻结只读输入。重载相同版本时复用已有引用，版本变化时按现有规则取得新版本。 |

第 6 节记录目录跨步复用，第 7 节记录个人 Web 实例的目录装配。两者各自取证和验收。首阶段的验收依据是调用数量、契约等价和既有真实阶段回放。

## 3. 架构与实施决定

DeepSeek Harness 的本地文件提供方返回技能候选和文件定位。`ctx.skills.get()` 沿胜出候选回调原提供方，`tool-skill` 按需把完整正文和资源根交给模型。它的步骤回调通过已可见目录决定是否再次发布。参考版本为 `841f76d3c51966375ebed9b25512ebce4ac02079`。[本地提供方](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/skill/skill-filesystem/src/index.ts#L186-L233) · [注册表](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/skill/skill/src/index.ts#L503-L519) · [目录发布](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/skill/tool-skill/src/index.ts#L222-L257)

选择显式装配的 Conversation 技能加载用例。当前文件系统是实际生产来源，项目、用户和随包是这个来源的现行作用域。沿用同一个文件适配器及启动时形成的 `SkillCatalog`，可在保留现有来源和入口的前提下减少全目录合并。采用独立插件注册、目录监听和通用步骤中间件会增加装配与失效协调。现有 [Conversation 请求构造与历史边界](../../architecture/hooks.md#模型请求准备与历史压缩)足以承载本轮投影。

| 责任主体 | 输入、输出与装配 |
| --- | --- |
| 文件适配器 `infra/skill_files.py` | 从受信配置读取已安装 Skill。读取 `scripts/` 时沿用普通文件、路径和大小校验。输出现有 `InstalledSkill` 或 `SkillScript`。 |
| `SkillCatalog` 与加载用例 `application/conversation/skills.py` | `SkillCatalog` 拥有作用域选择和同名优先级。加载用例用网关传递的作用域按名取得正文，再沿相同的胜出身份准备可选脚本资源。 |
| `tools/load_skill.py` 与 `ToolGateway` | 工具适配器校验 `name`，读取受信工具上下文，调用加载用例的正文读取阶段。网关执行 `skills:read` 策略、现有超时与审计。 |
| Conversation、Journal 与 Artifact | Conversation 构造模型请求并提交原调用对应的 `ActionObservation`。Journal 记录本次加载事实和可用脚本清单，Artifact 拥有文件字节与版本。Bash 准入通过已有资源投影冻结输入。 |

[Runtime 组合根](../../../src/personal_agent/orchestration/runtime.py#L427)负责装配技能目录、读取脚本的适配器、Artifact 接口和现有任务资源投影。`ConversationService` 持有显式技能协作者，资源准备通过现有调用链执行。装配沿用 [工程代码地图](../../architecture/code-map.md)的依赖方向。

## 4. 方案与契约

### 4.1 请求内复用同一目录

1. 在现有有效能力投影时计算当前主体、会话和入口的技能视图。临时投影把技能名称和描述交给请求构造，并用同一份视图判断工具是否具有可加载条目。目录仍受工具组、策略、阶段和额度控制。
2. 请求构造直接消费本次投影，将 `<available_skills>` 放入原 Step Context 位置。上下文准备钩子要求刷新运行输入时，一起刷新能力和目录。投影随请求构造结束释放，无需跨请求缓存。
3. 网关接到实际调用时重新校验权限及作用域。目录仅作模型提示，执行采用当前权威输入。设计沿用现有工具名、参数和回执格式。[原能力入口](../../../src/personal_agent/application/conversation/service.py#L2695) · [原请求刷新入口](../../../src/personal_agent/application/conversation/service.py#L2244)

### 4.2 一次选择后按已选身份准备脚本

1. 获准的 `tool_load_skill(name)` 进入加载用例的正文读取阶段。`SkillCatalog` 按现行优先级选出技能，返回已有 typed `LoadedSkill`，包含名称、来源和正文。名称与来源在传入的认证主体、会话和入口下定位同一个启动时已安装的包。
2. Conversation 在网关返回成功后，将 `LoadedSkill` 和当前受信执行作用域交给加载用例的脚本准备阶段。用例在当前作用域的**指定来源**按名称定位已选包并检查可调用性及定义一致性。该阶段精确定位选中条目，删除原先重新调用 `visible()` 选择胜者的做法。身份无法匹配时按现有失败契约交回，停止发布。Conversation 通过常规回执写入口提交结果。
3. 将脚本准备留在网关调用之后。当前网关给工具执行施加超时并记录结果，可能通过线程执行。文件发布归技能加载用例，沿用现有调用阶段与幂等发布键。这样正文读取的网关失败和脚本准备的回执失败各有原责任边界。[网关调用策略](../../../src/personal_agent/governance/gateway.py#L198) · [现行准备阶段](../../../src/personal_agent/application/conversation/service.py#L3656)
4. 准备脚本之前检查当前轮次的 Bash 配置与工具组。对当前任务已提交的加载回执复用相同字节的 Artifact 引用。记录的引用按主体、任务分支、内容摘要和大小核对。加载成功时由 `ActionObservation.skill_scripts` 记录资源根和脚本清单。未完成的准备流程可以重用同轮幂等发布结果，只有成功回执才使引用进入任务可见集合。
5. 原生工具结果通过现有渲染输出正文与 `<skill_resources>`。长正文外置、历史裁剪和摘要沿用各自的投影。Bash 从当前任务已提交的成功回执冻结引用。同批工具调用按原资源可见边界处理，恢复使用原已提交回执和冻结命令。[模型回执渲染](../../../src/personal_agent/application/conversation/interaction_projection.py#L101) · [技能资源投影](../../../src/personal_agent/application/conversation/resource_projection.py#L54) · [Bash 准入](../../../src/personal_agent/application/conversation/tool_admission.py#L101)

## 5. 验收、迁移与退出

首阶段按行为保持目标验证。用现有真实输入执行有界离线回放，比较同一输入和设置下的基线与候选。模型调用预算为零。权限、模型可见内容或恢复出现无法解释的差异时，停止该切片并按[证据选择](../../devSpec/change-evidence.md#12-按实际影响选择证据)重审，必要时补定向正式入口验证。

| 范围 | 样本与预先声明的通过条件 |
| --- | --- |
| `SKL-1` | 回放第 1 节的两份 LongDS 请求。对照 SDK 序列化、工具定义、消息角色与顺序、目录区块及配对位置。使用相同输入记录 `visible()` 次数。正常披露分支的每次构造由两次降至一次，模型可见输出等价。无权或额度收尾的既有输入仍按原可用性规则披露。 |
| `SKL-2` | 复用 Skill-Use-Bench 的[工程级与用户级技能验证](../../problems/Skill-Use-Bench/SF03_t1_merge_unordered.md#工程级与用户级技能验证)。对可见同名项、主体隔离和作用域恢复样本各回放一次。胜出来源、正文及原拒绝条件与基线一致。获准加载只触发一次同名选择。 |
| `SKL-3` | `line-report` 的[正式 Web 取证](../../../.tmp/skill-script-resources-20261125/target/report.json)用来比对成功回执、随包依赖和执行清单。使用[四份封存的 LongDS 重载输入](../../../.tmp/longds-skill-reload-20261129/identity.json)逐份回放。相同版本复用原引用，后继 Bash 接受合法输入，跨主体、跨任务和撤回反例按既有作用域规则拒绝。现有覆盖不足的失败、恢复和同批准入分支按影响登记证据缺口。 |

实施次序为 `SKL-1` 的请求投影复用，随后实施 `SKL-2` 和 `SKL-3` 的同一加载契约。同步迁移 Composition Root、工具适配器、Conversation 结果交接和技能投影消费者。删除请求构造阶段的第二份目录解析，以及脚本准备中的第二套同名选择。将脚本准备和失败映射集中到加载用例。已有 Journal 字段、Artifact 引用和工具调用协议负责读取既有记录。

代码落地后执行 [分层检查](../../../scripts/check_layers.py)、适用的导入检查及 `git diff --check`。通过既定回放后更新 [Skill 现状](../../context/skill.md)及 [代码地图](../../architecture/code-map.md)。如在落地时确定要改变权限归属、持久化或审计语义，按 [ADR 准入](../../devSpec/migration-release.md#2-adr-准入)记录决定并调整验收。任一构造次数目标未达到，或任一权限、回执、恢复判据失守，即撤回相应切片并保留原有证据身份。

## 6. 独立候选：会话历史中的目录复用

DeepSeek 查询当前可见历史中已有的目录，在内容一致时复用它。personalAgent 的当前目录属于每步临时输入。采用上游做法的前提是会话历史能提供一份与当前授权匹配的目录投影，并在权限变化、任务切换、历史压缩或恢复后重新判断其可见性。

先用已封存的实发请求定位重复附加和前缀变化。若后续开展此比较，固定任务、模型、端点及无关配置，对照完整请求、技能发现与重载行为、提示缓存用量和输入成本。目录变动、工具撤销或压缩后出现陈旧目录即否决该候选。它作为独立的模型输入变更单独取证，首阶段完成判据以第 5 节为准。

## 7. 个人 Web 实例的 Skill 目录

**`SKL-4`** 采用 [Web 实例所有者与调用者身份 Spec](web-owner-identity.md) 的固定 owner 后，后端启动时自动发现该进程主目录下的用户级 Skill。任何已认证设备连接同一实例都会看到同一份用户级目录。当前配置要求为每个主体填绝对 `home`，即使部署只服务一位 owner 也要重复声明身份和路径。参考 DeepSeek 在文件系统提供方初始化时解析运行环境主目录的方式，复用本工程已有的目录扫描器和启动快照。[现行配置](../../env.md) · [DeepSeek 路径解析](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/util/home-paths/src/index.ts#L127-L153)

### 7.1 装配与作用域

| 来源 | 目标配置与可见性 |
| --- | --- |
| 用户级 | Web 组合根把固定 owner 传给 Runtime。文件适配器从后端进程的主目录依次扫描 `.dsh/skills/` 和 `.agents/skills/`。未安装这两处目录时省略用户级来源。目录已安装但无法读取或不符合现行包校验规则时明确失败。主目录以服务运行账号为准。 |
| 工程级 | `PERSONAL_AGENT_SKILL_SCOPES.projects` 每项只配置 `session_id` 和可信宿主绝对路径 `root`。同一会话最多绑定一个工程根。Web 组合根把这些绑定限定在固定 owner 下。业务 API 及模型输入无法选择任意宿主目录。 |
| 随包 | 继续使用 `PERSONAL_AGENT_SKILL_ROOT` 与已有启用规则。该来源仍供适用 Web、CLI、飞书入口使用。 |

删除 `SkillUserRoot`、`users[].principal/home` 以及工程项的 `principal`。现有 `SkillCatalog` 只接收一组以固定 owner 为边界的 Web 私有来源。用户级目录至多一份，工程级目录按会话索引。确认 owner 和 Web 入口后才加入两种私有来源，CLI 和飞书沿用随包来源。工程级、用户级、随包的优先次序及按规范化路径派生的作用域摘要沿用现有机制。新版本内更换工程或用户根后，恢复请求仍要验证原会话作用域。[目录扫描](../../../src/personal_agent/infra/skill_files.py#L19) · [优先级与摘要](../../../src/personal_agent/application/conversation/skills.py#L123)

模型调用 `tool_load_skill` 时只传技能名。正文来自文件适配器读取的包。脚本按第 4.2 节先发布为 Artifact，由 Bash 根据当前任务已提交的回执取得只读副本。用户主目录和工程根无需直接挂进 Bash。

### 7.2 验收与退出

- 复用 [Skill-Use-Bench 的工程级与用户级样本](../../problems/Skill-Use-Bench/SF03_t1_merge_unordered.md#工程级与用户级技能验证)。在受控后端进程主目录放入原 Skill 包，分别验证绑定工程的会话和未绑定工程的另一会话。比较同名胜出来源、正文、脚本及实际模型请求中的目录。检查从两个已认证客户端访问同一会话时目录一致，其他入口或其他主体无法得到该 Web 私有来源。
- LongDS 等只使用随包 Skill 的评测以没有个人 Skill 的受控进程主目录启动，隔离开发机已安装的包。归档记录实际解析的目录和 Skill 来源；LongDS 的 `longds-bench` 须从评测提供的随包根读取。[LongDS 启动配置](../../../evals/longDS/run_longds.py#L211) · [Marathon Skill 环境](../../../evals/marathon/agents.py#L148)
- 检查新版本中更换实际绑定目录后，旧作用域的恢复按现行规则拒绝。目录解析、来源选择或脚本可见性超出预期即停止该候选。验收通过后更新 [配置说明](../../env.md)和 [Skill 现状](../../context/skill.md)。本节随 Web 身份切换验收，首阶段按第 5 节独立验收。
