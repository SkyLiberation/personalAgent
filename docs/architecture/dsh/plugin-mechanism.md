# DeepSeek Harness 如何用插件组合 Agent 能力

DeepSeek Harness（DSH）把**能力由谁提供、在哪个范围生效、模型怎样使用、何时撤销**分给不同的模块。以技能为例，文件系统插件发现技能，技能服务决定一次查询能得到哪些技能，工具插件把加载操作交给模型，工具服务负责把调用送到执行管道。增加一种技能来源时，模型仍可使用原来的 `skill` 工具。

[上游说明](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/README.zh.md#L7)把这套架构概括为“一切皆插件”。本文根据本地 `evals/agents/deepseek-harness` 的[固定提交 `da0d984253`](https://github.com/deepseek-ai/deepseek-harness/commit/da0d9842537f4ce472691d53ad9467eaa5a0b0a8)还原实现。2026-12-14 核对时该子仓库工作树干净。下文的职责划分和取舍由源码归纳，范围限于这一版的启动、技能、子 Agent、工具和预设。本文没有运行上游程序。personalAgent 的采用决定见 [ADR 0087](../../adr/0087-plugin-runtime.md)。

## 1. 用服务名连接插件

**一个插件可以创建服务，其他插件可以声明自己依赖这个服务。** 在 Cordis 中，插件是加载和释放的单位，服务是插件间共享的接口。一个服务还能接收多个业务提供方。从服务激活到模型调用，需要分别检查三处连接。

| 关系 | DSH 中的实例 | 谁负责处理 |
| --- | --- | --- |
| 插件需要某项服务才能激活 | [`skill-filesystem`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/skill/skill-filesystem/src/index.ts#L51) 声明 `inject = ['skills']` | Cordis 在当前上下文解析服务，跟踪提供服务的实例 |
| 服务需要一组具体实现来处理请求 | 文件系统插件调用 `ctx.skills.registerProvider(...)` | [`SkillRegistry`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/skill/skill/src/index.ts#L383) 发布 `skills` 服务，维护来源、目录和失效规则 |
| 模型需要一个可调用入口 | `tool-skill` 调用 `ctx.tools.register(skillTool)` | `ToolsService` 接收工具，当前作用域的根注册表决定直接入口 |

[启动入口](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/boot/app-boot/src/index.ts#L1378)安装 Cordis Loader，装载根配置和补丁，等待插件树稳定，再审计激活结果。[基础配置](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/bundle/base/cordis.patch.yml#L325)同时声明了技能服务、文件系统来源和工具插件。`tool-skill` 在配置里排在 [`tools` 服务](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/bundle/base/cordis.patch.yml#L539)之前，仍可显式声明对它的依赖。阅读配置时，不能只凭行序判断哪个插件先可用。

以 [`ToolsService`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/index.ts#L113) 为例，类通过 `static inject` 要求 `systemPrompt`，构造时用 `super(ctx, 'tools')` 发布自身。Cordis 的 [`Service` 构造器](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/vendor/cordis/src/service.ts#L38)调用 `ctx.reflect.provide`。消费者通过 `ctx.tools` 使用服务，无需自己构造实例或寻找实现包。这里仍有明确耦合，双方必须对服务名、方法和调用语义达成一致。

Cordis 用 `Fiber` 管理一次插件激活。[依赖刷新](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/vendor/cordis/src/fiber.ts#L639)会检查所需服务及其实现标识。依赖缺失时插件不能激活，依赖实例更换会触发生命周期调整。[启动审计](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/boot/app-boot/src/index.ts#L1305)再区分必需项与其他未激活项。必需项无法激活会导致启动失败。业务服务已存在但其中某个提供方尚未到位，则由业务插件决定怎样等待或拒绝。

## 2. 技能来源、技能服务和工具分别解决什么问题

假设团队要把一个新的内部技能目录接进来。先沿现有文件系统来源走一遍，就能判断新代码应该放在哪里。

```text
skill-filesystem ──注册来源──▶ skills ◀──查询目录、读取正文── tool-skill
                                  │                            │
                                  ▼                            ▼
                          选中的来源执行 get             向 tools 注册 skill
```

1. **提供来源。** [`skill-filesystem`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/skill/skill-filesystem/src/index.ts#L146)把创建来源的函数交给服务。[`registerProvider`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/skill/skill/src/index.ts#L399)提供取消信号与失效回调，把来源放入调用方所在层。撤销时移除该注册并中止其生命周期。旧来源迟到的失效通知不会清除新来源的缓存。
2. **发布目录。** [`tool-skill` 的步前监听](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/skill/tool-skill/src/index.ts#L230)读取当前 Agent 的技能快照，过滤禁止模型调用和配置排除的项，再根据目录摘要判断是否需要更新消息。模型可先看到可选技能的名称和描述。目录中有十项技能，也只需一个按名称加载的工具。
3. **按需读取。** [`skill.execute`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/skill/tool-skill/src/index.ts#L150)检查名称、当前目录和模型可调用条件，随后调用 [`ctx.skills.get`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/skill/skill/src/index.ts#L511)。服务找到选中的候选项，再调用对应提供方的 `get`。工具复核返回的技能，向调用方交回来源、正文及可用的资源基址。

**失败发生的位置决定处理方式。** 一个来源枚举失败时，[目录收集逻辑](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/skill/skill/src/index.ts#L612)会记警告、跳过该来源并放弃缓存这次收集结果，取消请求则继续向上抛出。模型已经点名的技能若在读取时消失，工具返回 `SKILL_NOT_FOUND`。禁止模型调用则返回 `SKILL_NOT_MODEL_INVOCABLE`。枚举故障允许其他来源继续工作。指定技能读取失败时，调用方会收到明确的错误。

由此可以推导改动范围。新目录只要能实现既有来源契约，就可以新增提供方并调整装配。跨来源的选择规则归技能服务。模型可以传什么参数、看到什么结果，归工具插件。详见[技能的业务行为](../../business/skills.md)。

## 3. 同一个插件怎样产生两个委派工具

[基础配置](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/bundle/base/cordis.patch.yml#L392)把同一个包 `@deepseek-ai/dsh-tool-subagent` 挂载两次。两个实例都通过 [`inject`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/tool-subagent/src/index.ts#L39) 声明依赖 `tools`、`subagents` 和 `systemPrompt`，配置分别选择后端与工具名。

| 插件实例 ID | 依赖的委派服务 | 提供方名称 | 模型工具名 |
| --- | --- | --- | --- |
| `tool-subagent` | `subagents` | `spawn` | `subagent` |
| `tool-subagent-fork` | `subagents` | `fork` | `subagent_fork` |

实例 ID 让部署能单独调整两行配置。服务名让两个实例共享委派运行时。提供方名称选择如何创建子 Agent。工具名决定模型可以请求哪项操作。这样，独立启动子任务和继承父会话历史的分叉可以复用委派逻辑，同时保留不同的调用参数和指引。

- **提供方先到。** [进程内启动插件](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/subagent-spawn-in-process/src/index.ts#L57)向 `ctx.subagents` 注册实现。[`SubagentRuntime.registerProvider`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/subagent/src/index.ts#L601)校验启动能力，拒绝重名，写入后发出新增事件。工具插件启动时也会主动查询已存在的提供方。
- **工具插件先到。** [`tool-subagent`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/tool-subagent/src/index.ts#L361)先监听增减事件，再查当前提供方。匹配项到达时挂载工具，移除时调用先前保存的撤销函数。提供方名字拼错时，即使 `subagents` 服务已经注入，也不会得到对应工具。
- **派发期间发生变化。** [工具执行函数](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/tool-subagent/src/index.ts#L340)把父会话、提示、深度限制等交给 [`startActivation`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/subagent/src/index.ts#L276)。运行时在实际启动前复核提供方身份。选中的实现已经被替换时会拒绝派发，避免把已准备的任务交给同名新后端。

工具返回的激活名称说明子任务已经启动。子任务结果如何回到父会话，另见[子 Agent 直接委派](../../business/subagent.md)。

## 4. 为什么同时需要工具服务和工具注册表

[`ToolsService extends Service implements ToolRegistry`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/index.ts#L113) 表明同一个对象可以同时承担两种职责。把接口分开后，项目可以改变模型调用工具的方式，同时复用原有工具定义和执行策略。

| 对象 | 负责的决定 | 具体边界 |
| --- | --- | --- |
| [`ToolRegistry`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/registry.ts#L11) | 当前范围有哪些直接入口 | `register`、`include`、`get`、`getAll`。被包含的目录仍持有自己的定义 |
| [`ToolsService`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/index.ts#L168) | 工具注册到哪一层，采用哪个根注册表，怎样执行一批调用 | 关联工具与提示指引，向系统提示服务提供工具声明，选择根注册表并调用执行管道 |
| [`ToolStep`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/step.ts#L15) | 本步声明了哪一份定义 | 同名还要核对对象身份。新登记的同名实现不能承接本步的旧声明 |
| [`ToolExecutionPipeline`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/pipeline.ts#L314) | 单次调用如何经过策略、执行和结果处理 | 协调调用前决定、执行包装、工具主体与结果检查，具体业务操作仍由工具实现 |

### 换一种调用方式

[`setRoot`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/index.ts#L435)允许每个作用域选择一个根注册表。[基础配置](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/bundle/base/cordis.patch.yml#L539)启用原生注册表，关闭程序化工具调用（PTC）的注册表。两种组合的区别可以用同一个技能工具说明。

- [原生注册表](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tool-registry-native/src/index.ts#L19)把可见工具作为直接入口。模型可以直接调用 `skill`。
- [Web 的 PTC 预设](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/bundle/web-app/presets/ptc.patch.yml#L127)安装[程序注册表](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tool-registry-ptc/src/index.ts#L107)。该根注册表只把 `run_code` 作为直接入口。程序通过绑定调用 `tools.skill` 等可用操作。直接点名一个仅供程序使用的工具会被拒绝。

### 一次调用为什么需要多次核对

1. [Agent 在步前](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent-loop/src/agent.ts#L295)捕获工具定义，交给系统提示装配。[`ToolsService`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/index.ts#L143)从这些定义投影参数 Schema。[请求构造](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent-loop/src/agent.ts#L461)把 `assembly.tools` 交给模型调用。
2. [模型返回工具调用后](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent-loop/src/agent.ts#L568)，主循环把调用、本步定义和会话日志坐标交给 [`ctx.tools.execute`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/index.ts#L556)。服务从所选根注册表解析当前定义，并核对它是否仍是本步声明的对象。
3. 调用前的 `tools/pre-execute` 可以要求确认或拒绝。即便获准，[派发前](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/pipeline.ts#L126)仍会复核准备阶段捕获的定义。若用户确认期间插件被替换，旧调用不能凭同名执行新代码。
4. [`tools/execute`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/pipeline.ts#L425)允许策略包围工具执行。例如[超时插件](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/guard/timeout-policy/src/index.ts#L56)按工具声明派生取消信号，调用 `next()` 后恢复上游信号。[`tools/post-execute`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/pipeline.ts#L622)可以拦截返回结果。此时工具主体可能已经执行，拦截结果并不会撤销已经发生的业务操作。

这条链路区分了**已经注册、本步声明、获准执行、实际执行**。排查“工具存在却不能调用”时，按这个顺序检查就能定位在哪一层发生变化。

## 5. 谁拥有注册，谁负责撤销

Cordis 用 [`ctx.effect`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/vendor/cordis/src/fiber.ts#L431)把注册和清理绑定到插件生命周期。以工具为例，带有 `guidance` 的定义会把工具及其系统提示区块登记在同一个 effect 内。撤销时两者一起移除。卸载服务提供者时，[`Fiber._unload`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/vendor/cordis/src/fiber.ts#L734)先等依赖者完成卸载，再清理自己的资源。这样消费者在退出阶段仍有机会使用依赖的服务。

预设解决另一个问题，即同一进程里的不同 Agent 可以看到哪些注册。以 Web 定时任务为例，[宿主](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/bundle/web-app/cordis.patch.yml#L151)运行调度服务，[`standard`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/bundle/web-app/presets/standard.patch.yml#L35)挂载调度工具，[`minimal`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/bundle/web-app/presets/minimal.patch.yml#L10)没有挂载。排查时要同时查看宿主和预设。

| 变化 | 影响范围 |
| --- | --- |
| 修改某个预设的定义 | [预设注册表](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/preset/agent-preset-registry/src/index.ts#L174)保留仍有使用者的旧代，退役且使用者归零时才销毁。新绑定通过 [`retain`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/preset/agent-preset-registry/src/index.ts#L259)取得当前代，找不到或定义损坏时明确失败 |
| 已挂载插件增减工具 | 注册随作用域变化。正在进行的步骤仍受原声明约束，后续步骤重新捕获工具 |
| 管理员查看部署 | [盘点入口](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/host/plugin-inventory/src/index.ts#L108)读取 [`compositionInventory`](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/preset/agent-preset-registry/src/index.ts#L414)，列出预设、默认项、故障和插件行。盘点无需创建 Agent，无法据此断定某个用户已获准执行 |

作用域限制注册的可见范围并管理资源回收。文件访问、进程权限和外部副作用还需要执行环境与策略约束。运行中的旧代保留也不代表重启后能恢复同一份插件代码。详见[运行时与恢复边界](../../business/runtime.md)。

## 6. 怎样把这些思想用于 personalAgent

两个项目都可以让插件提供服务，也都可以让插件贡献工具。具体分工取决于宿主向插件开放的契约。Cordis 本身提供上下文、服务依赖、事件和生命周期。DSH 在此基础上定义了技能、委派和工具服务。模型能调用工具，还需要请求装配和执行管道接入这些服务。

personalAgent 用 Dishka 解析依赖、管理作用域并收集多个实现，用 Pluggy 分发约定的扩展调用，用 Pydantic 校验配置和数据契约。插件通过 `PluginContribution` 交付工具、指引和会话扩展，[原生注册表](../../../src/personal_agent/governance/native_registry.py)管理预设挂载和限制，`ToolExecutor` 与 `ToolGateway` 负责查找和受治理执行。这里的对应关系是职责上的对照。静态部署没有复刻上游的动态提供方事件、预设多代共存和 PTC 根注册表。[本工程装配入口](../code-map.md#受信任模块装配) · [采用依据和验证边界](../../adr/0087-plugin-runtime.md)

当前可以沿三条路径核对落地情况。

- [技能来源](../../context/skill.md)由提供方交付启动快照，预设内统一处理作用域和同名优先级。新增目录可以复用 `load_skill`。
- [外部委派](../../workflow/gpt-researcher-a2a-workflow.md)在受理时记录提供方绑定，恢复后仍能核对目标。主预设决定可选成员，网关控制实际派发。
- [装配与退出](../code-map.md#受信任模块装配)将来源关联到实际贡献，供部署清单查询。关闭时先停止接收新工具调用，再等待执行退出，最后释放插件。

设计一个新插件时，可以先问三件事。

- **增加的是数据来源还是模型动作？** 例如，新增技能目录可以接入已有的技能服务。只有模型需要做出新的选择时，才需要为它设计新的工具入口。
- **规则由谁维护？** 跨来源选择、成员身份冲突等规则放在相应业务服务。多个工具都要遵循的超时和授权规则放在执行管道。
- **能力何时失效？** 明确注册属于宿主、预设还是某次会话，定义移除时如何处理未执行的调用、正在运行的任务和已有结果。三者的处理条件不同。
