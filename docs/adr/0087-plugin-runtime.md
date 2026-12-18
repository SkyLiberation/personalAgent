# ADR 0087　用 Dishka、Pluggy 和 Pydantic 装配插件

2026-12-13 至 2026-12-15。承接 [ADR 0085](0085-runtime-modules.md) 和 [ADR 0086](0086-capability-records.md)。本记录说明为何采用受信任插件、如何隔离预设，以及哪些场景做过验证。现行配置见[运行时插件](../env.md#运行时插件)，装配入口见[代码地图](../architecture/code-map.md#受信任模块装配)。

[预设与成员隔离](#2026-12-14-按预设隔离服务与成员) · [企业检索退役](#2026-12-15-退役内置企业知识检索) · [绑定与退出](#2026-12-15-插件来源成员绑定与安全退出) · [步骤上下文](#2026-12-15-按当前步骤装配系统指令和运行上下文) · [轮次与交付](#2026-12-15-将轮次策略控制提交和交付检查交回各自的模块) · [按预设选择能力](#2026-12-15-按预设选择控制工具来源和运行信息)

## 装配决定

原先，宿主需要逐个传入工具工厂的依赖，还要维护多套同步订阅。仅靠工具白名单也无法隔离同名工具背后的服务、配置和连接。采用静态安装、按预设构造服务和按驱动绑定扩展。部署方负责审核进程内运行的 Python 包。配置变化时重建宿主。

| 边界 | 决定与防护 |
| --- | --- |
| 部署 | Pydantic 校验插件声明、预设关系与配置。只从内置声明或唯一的受信任包入口加载。未知名称、重复绑定、缺失依赖在启动时拒绝。插件不能关闭授权、审批、审计和恢复校验。 |
| 依赖 | [Dishka 1.10.1 依赖校验](https://github.com/reagento/dishka/blob/1.10.1/src/dishka/graph_builder/validator.py)在构造前检查依赖图。宿主共享服务通过 `host_services` 提供，`services` 限于本预设。工厂不能指定其他组件或直接取得容器。复用框架的[贡献收集](https://github.com/reagento/dishka/blob/1.10.1/src/dishka/provider/make_union_mode.py#L11)与[作用域释放](https://github.com/reagento/dishka/blob/1.10.1/src/dishka/container.py#L238)。 |
| 会话 | 首次受理固定预设、插件、配置摘要、成员范围和工具权限。续轮、领取和恢复均核对原绑定。摘要检测声明变化，不保证发现同名代码的变化。持久记录不保存凭据或服务实例。 |
| 扩展 | [Pluggy 1.7.0](https://github.com/pytest-dev/pluggy/blob/1.7.0/src/pluggy/_manager.py#L185) 校验并绑定[同步扩展](../architecture/hooks.md#决策准备与终答前检查)。主服务和成员激活各自管理扩展。同步处理器按约定顺序执行，允许短路的阶段取得决定后停止，观察者只能读取获准事实。 |
| 退出 | 停止驱动、任务调度和新派发，等在途调用与审计结束，最后逆序释放提供方。构造失败也要回收已取得的资源。调用方超时不代表工具已经退出。阻塞插件须自行管理截止时间。 |

两项框架依赖替代手工安装和重复订阅。取舍参考 DeepSeek Harness 的[启动及失败释放](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/boot/app-boot/src/index.ts#L1378)、[依赖激活和拆除](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/vendor/cordis/src/fiber.ts#L639)、[预设独立装配与越界检查](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/preset/agent-preset-registry/src/mount.ts#L191)和[请求前阶段](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent-loop/src/agent.ts#L295)。保留静态装配，避免增加热替换和第二套状态存储。旧安装器和旧绑定不再沿用。若发生越权、跨预设误派、重复执行、资源提前释放或无法解释的请求差异，停止相应切换并按改前快照复核。

后续决定分别调整了[预算](0088-budget-plugin.md)、[驱动工厂](0091-agent-loop-plugin.md)、[会话与提示装配](0094-core-runtime-plugins.md)、[模型插件](0096-llm-plugins.md)和[工具注册表](0097-tool-runtime.md)。下列记录按日期排列，插件数量、代码规模、命令和验证结果仅对应各自的工作树。离线回放使用本地响应和隔离存储，真实 Web 结果单列。

## 2026-12-13 首次替换手工安装器

在 `d53aa7d66b3e` 的[改前工作树](../../.tmp/plugins-1213/base/src/personal_agent/)中，`AgentRuntime._compose` 同时管理安装函数和两套资源栈，`AgentEvents` 按扩展类分派。首次替换由容器收集 [PluginContribution](../../src/personal_agent/orchestration/plugin_api.py)。仅按构造顺序倒序释放可能先关闭执行器仍在使用的服务，因此宿主独立控制停止顺序。

2026-12-13 在改前快照与本次工作树执行 [Offline Eval](../../.tmp/plugins-1213/check_results.py)。用临时 PostgreSQL、SQLite、归档响应和受控 HTTP 运行正式装配及会话入口。[结果](../../.tmp/plugins-1213/comparison-final.json)限定于下列边界。

| 边界 | 对照结果 |
| --- | --- |
| 附件、补充与后续轮 | 两轮的 4 份模型请求逐字节相同，答案、用量和执行顺序一致 |
| 工具与持久受理 | 13 组场景的 29 次工具声明一致。5 条受理的请求摘要、作用域、调用及物理绑定一致。6 个恢复窗口和 4 个执行器撤出场景符合预期 |
| 委派、后台与目标 | 核对两组子激活授权、子任务禁止后台执行、后台完成与取消、两组执行器不可用。Goal 开关共 5 次请求，重放与过期调用拒绝通过 |
| 部署与连接 | 两个评测 Web 启动器通过。MCP 构造失败和正常退出均回收进程，混合非法选择未派发，合法调用仅执行一次 |
| 外部包 | [临时插件](../../.tmp/plugins-1213/profiles.py)撤下三组可选工具，挂载仓库工具和四类同步扩展。拒绝后不请求模型，解绑后独立会话恢复正常。验证顺序、范围、可见反馈和清理。重复名、非法名、未知名、依赖缺失、工厂异常、工具冲突六种启动错误均被拒绝，已产出的资源均释放 |
| 检索实验 | 后端不可用时均记录执行失败。重建后受理记录不变。两次独立运行的请求摘要和绑定相同，命令的受理时间、截止时间及相应命令摘要不同 |

[工程对照](../../.tmp/plugins-1213/audit.json)以改前工作树为基准。Runtime 构造段从 205 行降至 82 行，直接安装调用从 10 处降至 0。删除 6 个可变装配方法和 Agent 的两套同步订阅。20 个 Python 文件合计净增 310 行，包含依赖提供方、部署选择和阶段契约。包间依赖保持 28 条。未进行真实模型产品评测，也未评估模型质量、性能或发布资格。

<details>
<summary>首次离线对照命令</summary>

```powershell
wsl -d Ubuntu -- bash .tmp/plugins-1213/run.sh base host scenarios extra child recovery background experiment
wsl -d Ubuntu -- bash .tmp/plugins-1213/run.sh final host scenarios extra local_mcp launch_web child recovery background cancel loss unavailable denied_child experiment
wsl -d Ubuntu -- bash .tmp/plugins-1213/run.sh profile profiles
.\.venv\Scripts\python.exe .tmp/plugins-1213/check_results.py
.\.venv\Scripts\python.exe .tmp/plugins-1213/audit.py
```

</details>

## 2026-12-14 按预设隔离服务与成员

同一实例中的两个负责人需要分别访问东仓和西仓。原[源码快照](../../.tmp/plugin-architecture-1214/before/personal_agent/)中的[双成员请求](../../.tmp/preset-p0/audit-wire.json)允许选择两个仓库。仅过滤工具名无法限制同一个 `start_agent` 的参数。对照[创建时绑定](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/api/session-controller/src/agent.ts#L263)与[按委派工具选择成员](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/tool-subagent/src/preset-selection.ts#L19)，将选择、受理和执行绑定到同一预设。

| 编号 | 决定及验收条件 |
| --- | --- |
| P0.1、P0.2 | `Profile.roots` 指定可选主预设，首项为默认。每个预设拥有独立的服务与执行器。同一预设内的同名定义拒绝装配，不同预设可分别声明。 |
| P0.3、P0.4、R1 | 主预设的 `children` 限制本地成员，取代部署级单一选择。新建、续发与队列恢复均核对原绑定，禁止递归派工和跨组选择。具体授权见 [ADR 0079](0079-agent-tool-presets.md)。 |
| R2 | 服务随预设装配，冲突时拒绝启动。历史准备和恢复共用同一服务。主会话工厂不按插件名判断依赖。 |
| R3 | 每个预设只执行自己的策略。拒绝时不派发，包装器只能委托一次，检查器不能改写回执。后续策略接口见 [ADR 0097](0097-tool-runtime.md)。 |

[原始装配记录](../../.tmp/preset-p0/foreign-before.log)显示，显式指定其他组件会读到另一预设的私有服务。工厂在持锁期间再向容器取依赖也会阻塞。装配层因此在执行工厂前检查解析后的依赖键。该检查只约束受信任工厂的注入方式，无法隔离任意 Python 代码。

### 本次实施与验证

早期 P1 至 P3 对照覆盖包加载、会话范围和模型输入。空工具组合的[失败记录](../../.tmp/plugin-scope-1214/no-actions-before.log)显示，声明已清空，主请求构造仍然失败。改为在原生请求中明确禁止调用，并从出站请求省略工具和选择字段。保留流式响应、路由、恢复和未声明动作的拒绝检查。

[本地验证汇总](../../.tmp/plugin-scope-1214/verification.json)由归档检查脚本 `.tmp/plugin-scope-1214/report.py` 生成。WSL 回放使用临时 PostgreSQL 和本地模型响应，验证所经边界。

| 范围 | 结果 |
| --- | --- |
| P1 装配 | 4 个评测入口均可由安装元数据发现并通过 Dishka 构图。独立服务经类型注入另一插件，服务生成器在成功和失败时都关闭。9 个配置、入口、依赖及构造反例均拒绝。另用工具重名验证 MCP 进程回收，正常按需发现并执行 1 次查询。 |
| P2 会话与恢复 | 2 个子任务的授权结果符合预期。获准时写入 `SEAM_CHILD`，禁止时没有文件。改前改后子请求仅运行生成的附件标识不同。复用 SwarmBench 角色与审计入口，负责人只能使用 4 个协作动作，成员成功调用 1 次付款 MCP，负责人没有业务调用。6 个恢复场景与基线一致，另改预设名恢复已受理写入，在重新派发前拒绝。 |
| P3 模型输入与 Hook | 付款附件 2 轮共 4 次默认请求逐字节相同。独立组合验证静态区块、跟随可见动作的区块、重名拒绝与子会话 Hook。空工具回放可正常交付，未声明调用被拒且无执行。DynaRev 通知入口在两轮回放收到 2 次通知。 |
| 真实 Web | MiniMax-M3.1-Flash 的空工具组合一次交付“600元”，实发请求没有工具或工具选择字段，1 次调用共 852 token，终答通知 1 次返回 HTTP 204。[请求结果](../../.tmp/plugin-scope-1214/prompt-web/result.json) |
| 公开用例 | [DynaRev](../problems/DynaRev/README.md) 的改题输入被接收，浏览器超时后达到执行预算，没有终答。运行结果为环境错误，未评分。单独的真实请求不计作该题通过。 |

### 独立预设验证

在[真实东、西仓三轮请求](../../.tmp/preset-p0/verified/checked.json)和[付款附件回放](../../.tmp/preset-p0/check.json)基础上，按负责人拆分成员范围。[装配入口](../../src/personal_agent/orchestration/providers.py)分别收集服务和策略。主会话工厂参数从 23 个降至 17 个，条件表达式从 7 个降至 0 个。[工作树快照差异](../../.tmp/plugin-architecture-1214/sources.json)涉及 19 个生产文件，增加 241 行、删除 163 行。Bash 后端仍依赖宿主提供的实验部署，实验工具和交付检查由预设选择。

| 验证对象 | 观察结果与证据边界 |
| --- | --- |
| R1 分组、拒绝和恢复 | [同实例分组回放](../../.tmp/plugin-architecture-1214/dispatch-boundary.log)覆盖东、西两个负责人和关闭本地派工的第三个预设。跨组请求在模型动作准入被拒。再把真实西仓派工参数交给东仓的执行入口，同样被拒。队列中的请求在互换名单后变为 `preset_changed`。拒绝八种非法角色配置，允许同一成员被多组引用。 |
| R2 默认行为与可选服务 | [改前](../../.tmp/plugin-architecture-1214/base.json)与[改后](../../.tmp/plugin-architecture-1214/final.json)两轮付款答案、用量及四份请求字节相同。[六个恢复窗口](../../.tmp/plugin-architecture-1214/final-recovery.json)结果相同。[装配反例](../../.tmp/plugin-architecture-1214/contracts-admission.json)覆盖配置、依赖、工具冲突及文件工具范围。未选历史插件可答复，重复历史工厂启动失败。本轮未制造真实超窗。 |
| R3 按预设注入策略 | [诊断插件记录](../../.tmp/plugin-architecture-1214/boundary/probe.log)中东仓策略拒绝，未查询。西仓按顺序进入两层包装，只查询一次。检查器把副本数量改成 999，[回传模型](../../.tmp/plugin-architecture-1214/boundary/west-wire.json)仍为 286。宿主级策略拒绝注册。 |
| 原有组合 | [子授权](../../.tmp/plugin-architecture-1214/final-child.json)有授权取得 `SEAM_CHILD`，无授权没有回执。[付款 MCP](../../.tmp/plugin-architecture-1214/final-swarm-role.json)只由成员执行。[同一负责人选两仓](../../.tmp/plugin-architecture-1214/final-wire.json)仍可用。以上为离线回放，不计入数据集得分。 |

[真实 Web 定向](../../.tmp/plugin-architecture-1214/winweb/checked.json)由两个中文请求进入同一进程，MiniMax-M3.1-Flash 自行选人、调用、等待和作答。负责人分别发出 4 和 5 份请求，成员各 2 份。13 份实发请求的工具与成员范围均符合声明。东仓 A0 返回 731，西仓 A1 返回 286，各查询一次。西仓多等了一次，未重复派工。诊断插件提供库存数据，本轮没有接入真实仓储系统。

WSL 无法解析模型域名，后改用 Windows Web 进程连接同机 WSL 临时数据库。采集脚本误把计算属性 `active_reply` 当作 HTTP 字段，首次答案断言失败。[复核程序](../../.tmp/plugin-architecture-1214/verify_live.py)从同次存档的终答按生产可见消息规则投影，核对工具审计、实发请求和清理顺序，两例均通过。保留[当次源码差异文件](../../.tmp/plugin-architecture-1214/winweb-source/personal_agent/)。随后合并共享任务板装配、补充无模型与冲突校验并移除无调用方的全局成员查询，使用离线回放核对。未在最终版本重跑真实模型或完整公开数据集。

从仓库根运行 `wsl -d Ubuntu -- bash .tmp/plugin-architecture-1214/run.sh final host recovery child swarm multi`，另用独立目录运行 `boundary dispatch` 和 `contracts admit foreign`。脚本和运行材料均为本机诊断记录，重放须使用新输出目录。配置变更和退出边界见[运行时插件](../env.md#运行时插件)。

## 2026-12-14 由服务接收插件提供的能力

[改前工作树](../../.tmp/plugin-services-1214/before/personal_agent/)的[正式 Web 结果](../../.tmp/plugin-services-1214/base/check.json)漏列第二预设的写入工具。[普通会话](../../.tmp/plugin-services-1214/base/trace.json)未得到专用检索工具。[外部插件装配](../../.tmp/plugin-services-1214/compose.json)还暴露出宿主强制装配内置外部成员带来的重名冲突。参考[委派服务拒绝重名](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/subagent/src/index.ts#L601)和[按组合盘点](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/preset/agent-preset-registry/src/index.ts#L414)，将提供方登记与部署清单分开。

- S2　外部成员由部署插件提供，网关校验唯一身份。`gpt-researcher` 独立安装，无委派消费者时不启动相关服务。主预设的外部名单和恢复约束见[成员绑定 B1](#2026-12-15-插件来源成员绑定与安全退出)。
- S3　部署清单从所有预设的实际装配结果派生，只展示声明及状态。配置值、凭据和会话权限不进入清单。默认直调入口仍限于默认主预设。

[验证记录与边界](../optimization/completed/plugin-services.md)保留当时 S1 至 S3 的结果。[改前工作树差异](../../.tmp/plugin-services-1214/changes.json)涉及 16 个生产文件，增加 327 行、删除 332 行。S1 的企业知识聚合随后[退役](#2026-12-15-退役内置企业知识检索)。

## 2026-12-15 退役内置企业知识检索

撤回 12 月 14 日的企业知识聚合方案（S1）。外部成员装配与清单投影（S2、S3）保留。DeepSeek Harness 固定版提供[文件搜索](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/fs/tool-fs-search/src/index.ts#L2)、[钉钉搜索和知识库 Skill](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/connector/dingtalk/skills/dingtalk/SKILL.md#L26)和[可选的第三方 MCP](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/user/guide/mcp-memory.zh.md#L11)，未找到对应的内置企业聚合检索或 Markdown 目录检索工具。

personalAgent 的[直接调用记录](../../.tmp/plugin-services-1214/final/check.json)证明专用入口能查到样例，[普通会话](../../.tmp/plugin-services-1214/final/trace.json)未获得这些工具，正式评测也未找到依赖它们的用例。因此不再为这两项工具维护专属配置和执行分支。

删除 `knowledge`、`raw-wiki` 插件、专属配置、聚合调用路径及预置 MCP 上对应的角色标记。保留文件、Skill、MCP 和独立的插件装配机制。显式配置旧插件名且无同名外部插件时，[装配会失败](../../src/personal_agent/orchestration/plugin_loader.py)。默认预设摘要随清单变化，[绑定旧预设的会话](../../src/personal_agent/orchestration/agent_roles.py)需要新建，不迁移旧数据。

[Web 验收](../../.tmp/knowledge-retire-1215/target/check.json)中，当时的默认部署安装 14 个插件，直接工具清单保留 `web_read` 和 `write_artifact`。两项旧工具均返回“未找到工具”，匿名盘点返回 401。[删除前后离线对照](../../.tmp/knowledge-retire-1215/compared.json)显示，附件付款任务的四份模型请求、两轮结果和成员 MCP 隔离记录分别逐字节一致。未重新运行真实模型评测。

## 2026-12-15 插件来源、成员绑定与安全退出

以 `e48b149a` 加[改前源码](../../.tmp/plugin-boundaries-1215/before/personal_agent/)为基线。[真实双仓请求](../../.tmp/plugin-architecture-1214/winweb/checked.json)只验证了本地成员分组。[排队恢复](../../.tmp/plugin-boundaries-1215/before2.log)与[改前完整对照](../../.tmp/plugin-boundaries-1215/before3.log)显示，换地址后旧任务会发往新端点，已提交任务还会接受新端点的轮询结果。慢调用的[改前记录](../../.tmp/plugin-boundaries-1215/before.log)显示，资源在工具结束前已释放。

参考[派发前复核](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/subagent/subagent/src/index.ts#L276)、[依赖释放](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/vendor/cordis/src/fiber.ts#L734)和[来源登记](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/skill/skill/src/index.ts#L411)。本地还需跨重启核对目标，单靠进程内实例比较不足以保证这一点。

| 编号 | 决定及防护 |
| --- | --- |
| B1 外部委派 | 主预设的 `external_agents` 限制可选外部成员。适配器声明目标摘要，工具定义、受理、持久记录和派发前检查使用同一绑定。地址变化或撤权后禁止改派，已提交且无法确认的结果保持未知。 |
| B2 在途资源 | 网关先封闭全部预设的新派发，再等待同步路径、工作线程和审计结束。不得强杀线程或把超时登记为未执行。 |
| B3 技能来源 | Web 提供身份与目录，插件在本预设收集启动快照。先选胜出项再检查禁用状态，防止低优先级同名技能绕过限制。见 [ADR 0057](0057-conversation-skill-scope.md)。 |
| B4 部署诊断 | 用安装来源关联服务和工具，复用只读映射与执行器快照。清单不得泄露私有配置。 |

### 本轮验收记录

| 对象 | 实际结果与证据 |
| --- | --- |
| B1 | [隔离端点和关停日志](../../.tmp/plugin-boundaries-1215/verified.log)覆盖 7 组委派。排队后换地址被拦截，提交后换地址、撤权、停用或向变更后的目标取消均未访问新地址，结果保持未知。原地址轮询成功。空名单同时拦截工具选择和直接派工。未知、停用、重复身份三种名单均被拒绝。即使无启用成员，部署仍启用 `delegation` 且数据库有待处理项时也会启动恢复。 |
| B2 | 同步、0.15 秒超时、双预设关停均先结束调用再释放提供方。超时回执仍为 `dispatch_settled=false`。关闭期间及关闭后拒绝新派发。工具重名导致构造失败时生成器已释放。 |
| B3、B4 | [Web 装配和技能加载](../../.tmp/plugin-boundaries-1215/skillsVerified.log)覆盖工程优先、用户优先、禁用遮蔽、跨租户只读打包、第三方来源 5 组。核对实际工具调用和下一步请求。未选择来源的第二个预设没有加载工具。清单能区分只提供服务、空贡献和工具贡献。 |
| 旧入口对照 | [改前改后摘要](../../.tmp/plugin-boundaries-1215/comparison.json)中，付款 4 份请求、两轮答复、6 个恢复窗口、MCP 成员隔离和双仓 9 份请求分别一致。子授权仅 3 个运行生成的产物 ID 有差异。[跨组和策略回放](../../.tmp/plugin-architecture-1214/dispatch-isolatedVerified15.log)确认越组拒绝、各预设独立执行策略及排队配置变化拒绝。 |

[真实 Web 双仓结果](../../.tmp/plugin-boundaries-1215/live/checked.json)按预声明的仓库名、数量和分组判据通过 2/2。东仓 A0 为 731，西仓 A1 为 286，各执行一次本组查询。13 份实发请求中主会话分别调用模型 5、4 次，成员各 2 次。主会话各计 11,506、9,006 tokens，未计入子会话。核对了 [4 个预设的 HTTP 清单](../../.tmp/plugin-boundaries-1215/live/inventory.json)、工具审计与[逆序释放](../../.tmp/plugin-boundaries-1215/live/probe.log)。东仓主会话在委派时自行加入现货可售口径，最终答复还解释了在途、锁定和预留。库存工具只返回仓库名和数量，无法证明这段附加解释。结果仅证明本次插件分组与查询，未评定其他语义或发布资格。

受控回放使用 `.tmp/plugin-boundaries-1215` 的 `verified` 和 `skillsVerified skills`，以及 `.tmp/plugin-architecture-1214` 的 `boundaryVerified15 host recovery child swarm multi` 和 `isolatedVerified15 dispatch`。相对改前快照，26 个 Python 文件增加 408 行、删除 314 行。新增成本来自跨重启绑定、退出协调和来源诊断。未验证任意第三方阻塞调用的退出时限。

## 2026-12-15 按当前步骤装配系统指令和运行上下文

[改前工作树](../../.tmp/prompt-assembly-1215/before/src/personal_agent/)的请求构造器同时处理计划审阅、待办恢复和收尾。提供步骤信息的插件必须依附工具组。参考[作用域和排序](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/system-prompt/src/index.ts#L696)与[步前捕获](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L285)，按当前可见动作和必要的环境事实重建区块。双仓 13 份[实发请求](../../.tmp/plugin-boundaries-1215/live/sdk/)中同一角色的首条指令保持稳定，未引入增量日志和跨步缓存。

- S1　[系统提示组装器](../../src/personal_agent/plugins/core/system_prompt/assembly.py)构造首条指令、步骤信息及带来源的恢复消息，工具只交付过滤后的声明。
- S2　当时预设通过 `PluginContribution.hooks` 提供 `PromptExtension`。现行注册方式见 [ADR 0105](0105-system-prompt.md)。区块按显式顺序排列，同序沿用声明顺序。重名在派发前拒绝。
- S3　Goal、协作、技能和 MCP 各自提供可见内容。只有加载器负责合并目录。工具额度耗尽时保留声明，撤下使用指引。具体消息位置见[上下文契约](../context/systemPrompt.md#从预设到模型请求)。

在 WSL 中使用临时 PostgreSQL 和本地模型协议响应，改前、改后各回放一次。[对照脚本](../../.tmp/prompt-assembly-1215/compare.py)对请求、结果和角色记录做字节比较，并记录[摘要和源码计量](../../.tmp/prompt-assembly-1215/comparison.json)。共核对 28 份请求，未发现差异。

| 规格 | 结果 |
| --- | --- |
| S1 | 付款两轮的 4 份原始 HTTP 请求体逐字节相同，两个答复一致。 |
| S2 | 双仓主会话 5 份和两个成员各 2 份请求的归档一致。MCP 角色记录一致，仅成员执行付款读取。[空动作回放](../../.tmp/prompt-assembly-1215/empty-final.log)中，静态和动态内容按指定顺序出现，同序保留声明顺序。重复名称在派发前报错。 |
| S3 | 技能 5 组各 2 份请求归档相同。[MCP 按需加载 3 份和额度耗尽 2 份](../../.tmp/prompt-assembly-1215/final-load.log)请求归档相同。加载成功后可见读取操作，耗尽时保留操作声明并提供收尾反馈。 |

相对改前工作树，19 份生产源码按逐行对比增加 355 行、删除 237 行。新增成本主要是只读输入、输出校验和独立组装器。AST 统计主请求构造由 220 行、20 个 `if` 降至 161 行、8 个 `if`，工具捕获由 22 行、3 个 `if` 降至 9 行、1 个 `if`。本轮仅为 Offline Eval，未单独回放计划审阅、待办压缩恢复与 Goal 收尾，未重新运行真实模型或验证发布效果。

## 2026-12-15 将轮次策略、控制提交和交付检查交回各自的模块

[改前工作树](../../.tmp/loop-plugins-1215/before/src/personal_agent/)中，驱动器和事件总线都解释 Goal 状态，待办同时保存在工作集和持久记录，实验检查分散在入口、交付与恢复路径。参考[主循环](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L295)、[目标续轮](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/goal/goal-round-driver/src/index.ts#L387)和[待办投影](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/todo/tool-todo/src/index.ts#L161)，让业务模块决定检查内容，循环负责执行时机，Journal 负责原子提交。

| 编号 | 责任与防护 |
| --- | --- |
| L1 | 主预设提供[轮次策略](../../src/personal_agent/plugins/core/agent_loop/turn_policy.py)。[Goal](../../src/personal_agent/application/conversation/goal_rounds.py)判断版本、收尾和失效。缺少服务时，普通轮可继续，带目标来源的轮次不能取得执行许可。 |
| L2 | [控制结果](../../src/personal_agent/plugins/core/tools/control_tools.py)只表达拒绝或处置。处置可携带类型化变更，由结算器合入修订。待办只读已提交版本，撤下控制工具不能跳过既有审阅。 |
| L3 | [实验实现](../../src/personal_agent/application/conversation/research_delivery.py)负责材料、部署和验收证据。[交付策略](../../src/personal_agent/application/conversation/delivery_policy.py)在候选提交前处理未决执行与审阅，提交后检查证据，恢复时复核。 |
| L4 | 主服务和子激活按预设取得[服务声明](../../src/personal_agent/application/conversation/contributions.py)。静态检查限制会话模块的直接依赖。 |
| L5 | 文件来源投影和技能重读提醒由工具组提供，只消费已声明的动作和可见回执。 |
| L6 | 委派工具提供同批等待的拒绝规则，不改写原调用。资源策略负责计量，MCP 派发和审批继续绑定原调用。 |

### 对照结果

改前使用 `loopBase15`，最终源码使用 `loopLand15`。在 WSL 以临时 PostgreSQL、隔离目录和本地模型协议响应运行。[比较脚本](../../.tmp/loop-plugins-1215/compare.py)记录[源码摘要、请求与结果](../../.tmp/loop-plugins-1215/comparison.json)。旧回放脚本曾引用已删除的环境入口、缺少预设绑定。临时副本只保留目标场景，并从当前会话入口提交，两侧使用相同脚本。

| 规格 | 核对结果 |
| --- | --- |
| L1 | Goal 关闭 2 步、开启 3 步的工具可见性和指引符合历史记录。收尾只保留状态动作。原操作重放仍为第 2 版，过期操作被拒。 |
| L2 | 写入两条待办后清空，产生两版。审阅和澄清分别停在 `plan_ready` 和 `question_required`。同轮恢复没有新增模型请求。控制和审阅拦截共 9 份请求按解析后的完整内容比较相同。另有 13 组业务回放覆盖检索、网页、技能、附件、工作区和后台作业，工具声明、角色顺序、执行顺序、回执状态和计费相同。 |
| L3 | 缺失执行后端时，重建得到同一失败回执。缺少最终评测证据时产生 `experiment_delivery_incomplete`。本地响应脚本没有再提供修复答案，最终为 `provider_invalid_request`，只验证拒绝和恢复。撤去部署后，恢复在模型调用前被拒。 |
| L4 | 付款 4 份 HTTP 请求体和双仓 9 份请求归档逐字节一致。成员角色隔离保持。草稿恢复、过期授权、缺失回执、已结算、未知状态和截止时间 6 个窗口的结果一致，未知执行仍阻止重发。 |
| L5 | 技能目录 10 份、重复加载 13 份和 MCP 动态目录及额度 5 份请求归档逐字节相同。连续加载在第 3、5、8 次出现提醒，切换技能后重新计数。工作区读取、编辑和复读均成功。 |
| L6 | 正常等待先返回 `waiting_results`，再恢复为答复。同批两个等待均按原调用拒绝，只有一次启动和一次输出读取计入执行。不同临时作业的标识不相同，按各自的启动回执、通知摘要和输出引用检查绑定。MCP 审批等待可恢复，错配摘要均拒绝，批准只派发一次，拒绝未派发。两组 6 份请求归档逐字节相同。 |

共 47 份请求体或请求归档通过字节比较，另有 9 份控制场景按解析后的请求内容比较。MCP 无参数读取的初始脚本未声明可展示参数，两侧均在派发前拒绝。临时配置显式声明空列表后，才进入上述审批路径。没有改变生产配置。复核付款首轮的相邻请求，工具列表固定，第二份在 `system → user` 后接续 `assistant → tool → user → system`，回执仍关联原调用。对有独立作业、临时文件或端口的场景，只按表中列出的业务事实比较。

[依赖检查](../../scripts/check_layers.py)增加会话模块的直接导入限制，覆盖相对、绝对和包成员导入。相同规则作用于改前快照命中 14 条，改后为 0。规则只覆盖列出的直接依赖。相对改前工作树，44 份生产源码新增 832 行、删除 551 行。会话入口从 907 行、98 个 `if` 降至 792 行、79 个 `if`。主循环从 113 行降至 109 行，分支仍为 18 个。净增加的代码用于类型边界、规则归属和约束检查。没有进行真实模型发布验证或历史数据迁移。

## 2026-12-15 按预设选择控制、工具来源和运行信息

原预设只能整组选择控制、技能来源、文件搜索、后台作业和历史裁剪。过滤工具名无法阻止读取来源或移除 Bash 的后台参数。改前快照为 `.tmp/dsh-standard-1215/before.json`。参考[DSH Standard 的声明](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/web-app/presets/standard.patch.yml)、[角色](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/preset/persona/src/index.ts)和[逐步时间](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/context/time-context/src/index.ts)，按同预设依赖分别装配。缺少依赖时拒绝启动。

| 需求 | 责任与约束 | 验收 |
| --- | --- | --- |
| P1 | 将 `controls` 拆成待办、计划审阅、提问、限制四项。命令和模型 Goal 工具分开，复用同一服务和轮次。计划入口缺失时拒绝，不能把规划请求作为普通执行。 | 对照待办、提问、计划和 Goal 真实阶段材料。只选待办时无其他控制动作，越界命令不得落库。 |
| P2 | 技能目录分别提供内置来源和 Web 作用域来源。文件读取和检索分别提供定义与处理器。后台工具依赖同预设 Bash，未选时前台声明不能提交任务。历史摘要和可选的工具回执裁剪共用原件与激活校验。 | 对照工作区、技能、作业等 13 组调用及后台完成通知。核对选择与省略、无来源、错误依赖和不同预设隔离。 |
| P3 | 按需启用角色、部署方固定摘要的指令文件、本步时间。配置绑定覆盖正文或摘要，时间随准备步骤固定。保留主模板及服务端权限，禁止自动信任会话上传或模型指定的路径。 | Web 真实模型分别运行有、无插件两个主预设。检查称谓、项目代号和当天日期，原始请求核对来源及省略，未选时不得出现另一预设的正文。 |

计划模式还须允许 `exit_plan_mode`。成员等待与前台 Bash 同时可用时，只有同一预设启用后台作业才提供后台参数和指引。SwarmBench 主预设显式选择摘要与裁剪，成员仅使用通信、委派和业务 MCP。

### Standard 对照与本轮验证

当时内置声明从 17 项增加到 29 项，默认组合选择 26 项。生产源码涉及 26 个文件，净增 191 行。现行清单见[选择与约束](../env.md#按能力选择内置插件)，与上游的逐项差异见[标准预设对照](../architecture/dsh/standard-preset-comparison.md)。

**本地证据。** 运行目录为 `.tmp/dsh-standard-1215/`。旧回放依赖的付款附件和传输文件已清理，改用 `loopLand15` 留存的调用与用户输入。使用隔离 PostgreSQL、正式 Runtime 和本地响应，结果只覆盖实际经过的边界。

- `stdBase15` 与 `stdLand15` 的 `compare.py` 核对 17 组共 38 份请求。工具定义、消息角色、调用顺序、回执状态、用量和终态一致。3 组控制的 6 份请求逐对象一致。另用 `extra` 对照真实 Goal 开关材料的 5 次调用，复核重复提交与过期拒绝。后台与 Goal 的后续改动复核见 `final15`。
- `matrix-scopeB15.log` 核对 7 个预设的请求。独立读取和检索均得到成功回执，未选来源不发布技能。首次检索样例缺少 `regex` 和 `result_offset`，补齐后通过。无审阅入口的两种预设均拒绝命令和显式标志。4 组缺依赖、3 个旧名和 1 个文件摘要不符均拒绝。另见 `jobs-final15.log`、`recheck-final15.log`，前台与限制名单均保留成员等待，未提供后台参数或指引。
- `pressure-check15.log` 注入同一超窗响应。保留最近一步时首条回执从 19,713 字符减为 5,148，最近一条保持 1,018 字符，替换请求保留原工具声明。仅选摘要且不存在安全前缀时，保留原失败，没有裁剪或替换。
- `isolation15-swarm-role.json` 使用 SwarmBench 角色配置和本地 MCP 回放。主会话 3 次请求均无业务工具，成员 2 次请求仅开放指定的业务工具和通信操作，成员调用成功。没有运行数据集评分。

**P3 用户答复未验证。** `.tmp/dsh-standard-1215/live1` 与 `mimo1` 记录了 MiniMax 和改用 MiMo 凭证后的两次 Web 尝试。首次请求各收到一次 HTTP 401，未取得模型输出，用量未知。请求原件可见称谓、代号和带偏移的时间。[DSH 传输层](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm-deepseek/src/transport.ts#L41)将该错误归为鉴权，[OpenAI Python 2.36.0](https://github.com/openai/openai-python/blob/v2.36.0/src/openai/_client.py#L420)的自动换令牌要求工作负载身份。本部署使用静态密钥，未增加重试或改动产品路由。恢复验证需要有效凭据，沿同一入口核对启用和未启用插件的两例，若同因再现则停止。
