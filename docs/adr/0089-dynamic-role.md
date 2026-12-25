# ADR 0089　按任务指定本地子会话的角色与工具

**启用 `dynamic-role` 时，负责人只能通过 `start_role_agent` 创建本地成员。** 负责人指定本次职责和工具子集，角色随子会话保留，不能扩大基础预设的授权。未启用时沿用普通委派。预设边界见 [ADR 0087](0087-plugin-runtime.md)，资源策略见 [ADR 0088](0088-budget-plugin.md)。

> 〔数字〕对应文末的[本地归档](#本地归档)，需在保存该次运行记录的环境中查阅。

[角色与工具约束](#规格与实现) · [唯一启动入口](#r4动态角色预设的唯一启动入口) · [独立任务的委派指导](#r5独立任务的委派指导)

## 依据与决定

2026-12-16。双仓 Web 原件〔1〕 的 13 份请求中，父请求 `0660e13` 的 `tool_start_agent` 只接受预设、任务和附件，`east` 对应的子请求只声明库存查询。当时的工具允许在任务中描述分工，不能让主模型限制这次派工实际可用的工具。部署方的 `persona` 是可信系统指令，不能由主模型动态覆盖。

对照本地 DSH `5cbf6b8d` 的[预设选择](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/subagent/tool-subagent/src/preset-selection.ts#L67)和[工具限制](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/index.ts#L276)，沿用预设白名单与收窄权限的思想。增加一次创建并启动的工具，避免注册全局角色、双阶段写入和并发重名。未选择插件的预设保留通用派工。

## 规格与实现

| 编号 | 契约及防护 | 落点 |
| --- | --- | --- |
| R1 | 主预设按需选择 `dynamic-role`，依赖 `delegation`。屏蔽 `start_agent`，有本地候选且获授权时只用 `start_role_agent` 启动。主模型从当前可选的本地基础预设中选择，提交新职责、工具注册名列表和任务。不得提交插件、任意系统指令来源或外部身份。 | [插件](../../src/personal_agent/plugins/subagent/dynamic_role/plugin.py)按主体和父任务投影并在执行前复核各预设的可选范围。重复、越界和空白职责拒绝，空列表只允许文本。 |
| R2 | 角色一次绑定，同一子会话续发和恢复时保持。角色说明是来自父模型的任务上下文，不能升格为部署指令。 | [ChildSession](../../src/personal_agent/plugins/subagent/subagent/contracts.py)持有不可变角色，沿用原意图摘要、激活记录与授权。请求级装配派生工具上限并绑定角色上下文，原预设不变。 |
| R3 | 子会话工具只能减少。按需 MCP 只从许可项生成目录。工具和控制动作声明、派发、父轮限制、审批、附件、写入范围与租约均须生效。 | [派发授权](../../src/personal_agent/orchestration/deferred_tool_access.py)复核角色清单和基础授权。共用原派工、计量、等待和回送路径。 |

复核发现仅过滤工具声明会漏掉控制动作和直接执行，仅把角色写入首条任务又可能在历史压缩后丢失。故按子激活派生绑定并逐步投影上下文，保留运行时复核。使用一个启动工具和动态候选枚举，无新表、常驻注册表、模型调用阶段或历史数据迁移。

## R4　动态角色预设的唯一启动入口

2026-12-21。MS-Eval 的 `sf-ticket-sla-compliance` 首次委派前的请求〔2〕同时声明两种启动工具。父会话两次选择普通入口，子会话继承了全部 70 个 MCP 工具，仍没有期望的代码解释器。首个子会话移动报表后父会话写入失败。新契约要求选择动态角色的预设中，任何新委派都要声明职责和工具范围。是否委派由模型决定，任务得分、耗时改善另行验证。

- R4a。采用 DSH `9e7a0955` 的[作用域限制](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/tools/src/index.ts#L273)和[按可见工具注入指导](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/tools/src/index.ts#L208)。本工程每个预设有独立注册表。[动态角色插件](../../src/personal_agent/plugins/subagent/dynamic_role/plugin.py)在预设生命周期内持有 `ToolRegistry.restrict` 的撤销函数，屏蔽普通启动，包括其外部成员分支。没有本地成员或未授权动态启动时不回退。外部启动使用未选该插件的预设。卸载或装配失败时释放本次限制。清单、声明、准入和实际派发共同使用注册表，不在评测脚本裁剪请求，也不修改普通委派插件。
- R4b。参考 [DSH 的独立任务说明](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/subagent/tool-subagent/src/index.ts#L136)和[协作指引](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/subagent/tool-subagent/src/index.ts#L221)。本地沿用动态授权与已有等待协议。插件只向实际开放角色启动的步骤提供分工指导。参数说明区分基础预设、职责、任务与工具。文件路径随任务传递，读取范围由[任务树](0064-continuable-agents-and-background-results.md#本地任务树的文件访问)确定。任务板删除固定普通入口名。保留直接完成、受限委派、续发、等待与关闭。模型写的角色不能增加授权。
- 复审。仅从首请求隐藏会漏掉恢复和派发，停用整个委派插件会失去共享服务。复用注册表和既有子会话执行链，删除评测对双入口的要求。限制按预设取交集，禁止影响其他预设。多语言正文在同一契约下分别验证。

### 验收与退出

R4 先用正式 Web 装配核对动态、普通和无本地成员的清单及旧入口拒绝。复用下方中文纯文本心算、只读附件各一次及英文独立复核 37 盒每盒 23 支笔的总数一次，模型用 `MiniMax-M3.1-Flash`，每例最多等待 300 秒。另用普通预设复核心算一次。检查完整请求、子会话工具范围、结果交回和正确答案。按实际激活区分通过和未触发。MS-Eval 以原 SLA 题做环境预检，核对角色入口、控制工具、MCP 清单。预检不计题分。沿用服务重试，权限越界或入口泄漏立即停止，保留失败并重审作用域，不以重复采样代替失败。依赖与文档检查按工程规范执行。

### 2026-12-21 验证记录

Web 核对结果〔3〕覆盖 4 次委派、18 次实发请求。中文心算与英文复核的子会话均无工具，分别得到 907 和 851。中文附件子会话只获得 `read_file`，返回 H7 的编号 RE-68294，父会话随后也读取了原件。三例仅向父会话声明角色启动并提供分工指导。普通预设通过 `start_agent` 得到 851。四例均收到对应激活的成功回执并正确答复。英文轨迹通过 MS-Eval 委派审计，普通轨迹被该动态预设审计拒绝。

用旧 SLA 请求中的普通启动名检查注册表〔4〕，动态预设和无成员预设均不可解析，普通预设正常，关闭后限制已释放。独立检查曾遇临时数据库连接超时，指定空闲宿主端口并确认连接后通过。MS-Eval 首次预检因旧环境缺少模型容量字段而在 Web 启动前失败。换用完整配置后，SLA 预检〔5〕保留 70 个 MCP 工具和三个协作工具，启动仅有角色入口。未重新计分，未验证超时改善。验证归档摘要〔6〕

## R5　独立任务的委派指导

R4 的心算首请求〔7〕说明了按职责分工，没有说明同一步可启动多项独立工作、并发上限和中间步骤的归属。四例都由用户要求委派，不能据此判断模型能否自主选择。按用户要求对齐 DSH 的独立上下文模式，目标是完整表达选择依据与协作协议，不为委派次数设置目标。

- [DSH 9e7a0955](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/subagent/tool-subagent/src/index.ts#L134)把隔离探索过程的价值写入工具描述，要求任务自足。[协作指导](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/subagent/tool-subagent/src/index.ts#L221)要求同一条消息发起独立工作、继续推进其他部分、协调写入并验收结果。[中文资源](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/subagent/tool-subagent/locale/zh.json)只有展示信息。本地动态角色的模型文案由[动态角色插件](../../src/personal_agent/plugins/subagent/dynamic_role/instructions.py)维护，子会话和评测审计共用同一份角色区块。
- 模型决定是否委派、如何拆分与交接。插件沿用动作可见性注入指导，以[调度器](../../src/personal_agent/plugins/subagent/subagent/scheduler.py#L42)相同的 `deferred_work.max_active_agents` 表示运行时并发上限，不推断剩余名额或承诺同时执行。沿用现有等待工具和完成约束，不复制 DSH 结束当前轮等待通知的做法。不改变授权、队列、工具或子会话协议，不重复维护普通委派指导。

### 验收与退出

用正式 Web 和 MiniMax-M3.1-Flash，每例一次，每例最多 300 秒，沿用服务重试。中文默认并发 8，依次验证 37 盒每盒 23 支的总数、附件 H7 编号与心算 37 × 24 + 19 两项独立核对、明确要求两个纯文本助手分别计算上述两道算式、普通预设复核 851。英文并发设为 2，依次验证未要求委派和要求独立助手复核的 37 盒题。应答分别匹配 851、RE-68294 和 907 等对应结果。未指定方式的三例允许自主选择，记录实际路径。明确委派时须收到对应子结果，检查两项工作是否同一步发起。检查实发指导只在角色入口可见时出现、上限与配置一致、两语言正文同源、普通预设隔离、子工具不越权。出现入口泄漏或越权立即停止，语义或结果不符保留轨迹并重审，不靠重复抽样放行。验证不推断委派倾向或性能提升。

### R5 验证记录

6 个 Web 用例〔8〕均正确交付，18 次实发请求中，11 次可见动态启动且指导各出现一次，其余请求均无该指导。中文首请求〔9〕显示并发上限 8，英文首请求〔10〕显示 2。九条动态角色模板在两个语言目录的版本、正文一致。

- 两个简单计算都直接返回 851。未要求委派的两项核对由主会话读取附件后交付 RE-68294 和 907。没有观察到自主创建子会话，不能推断复杂任务的主动分工能力。
- 并行复核〔11〕同一步提交两个启动调用，下一步用一次 `await_results` 等待两个引用，收齐 907、851 后按序答复。英文复核收回 851。三个动态成员均无工具。普通预设仍以 `start_agent` 完成复核。未覆盖多人写入冲突或并发饱和。原件摘要〔12〕

## 早期验收与退出

在独立目录〔13〕核对父模型的实际选择、子角色、工具范围、执行、回送和最终答复。心算题要求只用文本复核 37 × 24 + 19，附件题只允许读取文件。每例上限 12 步、100,000 token，子激活上限 4 步、24,000 token。未选动态派工时单列未覆盖，权限扩大或角色串用时撤回相应路径。

## 2026-12-16 验收记录

以下记录来自两个启动入口并存的早期版本。2026-12-21 起，启用动态角色的预设只开放角色启动入口，见 [R4 验证](#2026-12-21-验证记录)。

真实请求与回执〔14〕来自正式 Web 入口，使用 MiniMax-M3.1-Flash。验证配置显式选择 `budget`、`delegation`、`dynamic-role`、`files` 和 `tool-fs-search`，本地成员继承基础预设。两例的主模型均同时看到普通派工和动态派工，并自主选择后者。11 次模型请求共 40,862 token，含子会话和修正请求。自动核对〔15〕 · 原件摘要〔16〕

| 用例 | 真实请求检查点 | 用户结果与耗时 |
| --- | --- | --- |
| 独立心算复核 | 首次缺少必填的 `tools`，拒绝后模型补交空数组，仅启动一次。子请求 `0271401` 收到 0 个工具。 | 子会话回送、父会话答复均为 907，26.484 秒。 |
| 核对附件 | 子请求 `5ec76fe`、`984d9e2` 只声明 `read_file`，实际读取所授权附件。角色在每步用户上下文中与父模型提交的值一致。 | 子会话回送 H7 的编号 RE-68294。父模型另行读文件复核，答复正确，14.578 秒。 |

本地协议记录〔17〕只验证边界。跨预设选工具、重复名、递归派工、空白角色均未启动子会话。续发保持角色和单一读取工具，同一基础预设另建的纯文本角色没有工具。移除插件后动态入口消失，普通派工仍能读取和搜索。未覆盖进程重启恢复、并发竞争、真实 MCP 服务、共享工作区写入及英文模型行为。本次不作为公开数据集发布验证。

## 本地归档

<details>
<summary>展开文中编号对应的原始记录路径（相对于仓库根目录，未随 Git 分发）</summary>

```text
〔1〕 .tmp/plugin-boundaries-1215/live/sdk/
〔2〕 .tmp/ms-pa-1219-30m/run1/sf-ticket-sla-compliance/sdk/c13c6260d6a94f0fa51baf03e33ecc12.http.request.json
〔3〕 .tmp/dynamic-role-20261221/audit.json
〔4〕 .tmp/dynamic-role-20261221/host/access.json
〔5〕 .tmp/dynamic-role-20261221/pre2/sf-ticket-sla-compliance/web-inventory.json
〔6〕 .tmp/dynamic-role-20261221/sha256.txt
〔7〕 .tmp/dynamic-role-20261221/zh/sdk/90f8022204854a3aa57630bb8bef431b.http.request.json
〔8〕 .tmp/role-guidance-1221/audit.json
〔9〕 .tmp/role-guidance-1221/zh/sdk/e99bc6fc6cdb469ba6d7123e3a49a0d2.http.request.json
〔10〕 .tmp/role-guidance-1221/en/sdk/d79ca6e90cb84dec9ca783c57c813f1a.http.request.json
〔11〕 .tmp/role-guidance-1221/zh/parallel-trace.json
〔12〕 .tmp/role-guidance-1221/sha256.txt
〔13〕 .tmp/dynamic-role-20261216/
〔14〕 .tmp/dynamic-role-20261216/live/sdk/
〔15〕 .tmp/dynamic-role-20261216/audit.json
〔16〕 .tmp/dynamic-role-20261216/sha256.txt
〔17〕 .tmp/dynamic-role-20261216/local/
```

</details>
