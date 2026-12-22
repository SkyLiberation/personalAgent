# Conversation 主循环的 System Prompt

Conversation 主模型的首条 `system` 消息由主决策模板、当前任务的工作规则和按配置启用的提示组成。工具名称和参数定义位于请求的 `tools`，用户消息、系统续轮指令和执行回执沿各自的消息路径进入请求。本文说明主决策请求 `agent_interaction_turn` 的组成。其他模型任务见[上下文索引](README.md)。

[动态角色](local-tools.md#按需创建本地角色)在父会话本步可调用 `start_role_agent` 时提供同一步委派、并发上限、等待与写入协调指导。上限来自 `deferred_work.max_active_agents`，不代表空闲名额。动态角色的模型文案在中英文部署共用[同一份英文正文](../../src/personal_agent/kernel/prompt_templates/supplemental.py)，配置变化会改变首条系统消息。子会话不继承这段指导。运行时只在该子会话每步的 `user` 上下文中标明来源和职责。父模型给出的角色文字按 JSON 字符串传入，不参与首条系统指令拼装。受信任的 `persona` 插件仍独立提供系统指令。工具列表由运行时逐步过滤，工具声明与实际授权不依赖角色文字。

## 从预设到模型请求

[插件装配](../architecture/code-map.md#受信任模块装配)按预设收集 `PluginContribution.prompt_providers`。[系统提示服务](../../src/personal_agent/plugins/core/system_prompt/assembly.py)为每个主驱动和每次成员激活分别绑定预设、提供方、入口和收尾规则。工具服务捕获本步可派发的动作，提示服务使用同一份声明组装指令。[请求构造器](../../src/personal_agent/plugins/core/agent_loop/decision_request.py)负责放置消息、记录来源并计量。[设计与验证](../adr/0105-system-prompt.md)

受信任宿主通过 `with runtime.system_prompt.bind(provider)` 为主驱动临时注册提供方。成员只使用本次激活的提供方。每次准备新步骤取一次注册快照，退出后后续步骤不再选中该注册。[组装和恢复决定](../adr/0113-prompt-assembly.md)

1. **选择指引。** [PromptContext](../../src/personal_agent/plugins/core/system_prompt/sections.py)提供步骤预留时间、当前模型选择、预设、成员身份、规划、执行限制、测试、收尾与工具额度状态。工具说明按已捕获动作的目标名和处理器共同筛选。提供方看不到完整日志、密钥和可写工具绑定。
2. **声明与作用域。** `PromptProvider` 按主体、会话和轮次筛选，包含具名 `PromptSection`。区块选择 `system` 指令或 `context` 步骤信息。相同名称只允许同分区、更具体的限定覆盖外层，不能覆盖核心模板。按 `order` 升序排列，同值按声明顺序。仅选中的区块解析显式 `PromptVariable`，未声明变量时逐字保留正文，变量值只插入一次。
3. **候选与恢复。** 同一步容量测量和历史压缩复用相同可见输入下的区块。窗口替换使用已登记请求的首条系统消息和原步骤区块，校验可见性及原件位置，普通重试直接恢复已登记请求。新步骤按当前注册重新组装。
4. **恢复和反馈。** 历史读取完成后，只补充已不可见的待办与最近计划审阅，保留原始位置。待办、插件环境和额度反馈依次进入末尾 `user`。目标收尾、执行限制、规划模式和审阅恢复依次进入之后的 `system`。没有内容的分区省略，原生工具回执仍和调用配对。

**预设指令与时间。** 可选的 `persona` 与 `agent-instructions` 按装配顺序把部署方的角色正文和指定文件快照加入系统区，保留原文中的花括号。文件由部署方固定路径和字节摘要。每个预设各自绑定，具名子预设不从父预设复制，继承模式沿用父绑定。可选的 `time-context` 把本步预留时记录的 UTC 时间按配置偏移显示在末尾的运行信息区，测量、重建和恢复共用事实。它不推断浏览器时区。三项均不改变工具授权。见[组合设计](../adr/0087-plugin-runtime.md#2026-12-15-按预设选择控制工具来源和运行信息)。

## 首条系统消息的组成

每个主会话在创建时选用部署允许的预设，成员依据受理时的选择或父绑定装配。系统区块与动作使用同一预设实例。显式成员角色通过当前启动工具的 `profile` 枚举选择，未指定成员清单时保留继承父绑定的 `local`。

下表的第 3 至 5 项来自默认插件组合。其他预设可以贡献独立的指令，即使该步没有可用工具。版本随请求登记，技能加载后的回执模板版本通过 `related_versions` 记录。

| 顺序 | 区块 | 内容与出现条件 |
| --- | --- | --- |
| 1 | 主决策模板 `conversation.action` | 始终使用。说明交付、原生工具调用、输入边界、工具执行和取证规则。展开顺序见下一节。 |
| 2 | 当前任务的工作规则 | `conversation.analysis.direct_task` 说明如何从用户原话、历史和可见材料判断交付及约束。 |
| 3 | 会话 Goal 的使用条件 | 本步可调用至少一个会话 Goal 工具时，追加 `conversation.goal.tool_guidance`，说明何时创建、继续工作或报告终态。 |
| 4 | 后台工作说明 | 本步可用 `await_results` 时提供等待与交接指引。只有本预设具备后台提交能力且本步开放 Bash 时才提示后台命令。 |
| 5 | 本地团队协作 | 本步开放 `list_agents` 时提供通信指引。任务板和两种等待操作都可用时采用完整协作指引。 |
| 6 | 无人值守提示 | 测试模式追加 `conversation.test_mode`，说明何时继续取证，以及如何在普通答复正文交付结果和局限。 |

中英文共享区块名称和构造顺序。Runtime 按部署语言从 Prompt Catalog 选取正文，各模板独立版本化。[中文 Conversation 模板](../../src/personal_agent/kernel/prompt_templates/conversation.py) · [英文 Conversation 模板](../../src/personal_agent/kernel/prompt_templates/en/conversation.py) · [测试模式模板](../../src/personal_agent/kernel/prompt_templates/result_feedback.py)

### 主决策模板内部顺序

| 区块 | 职责 |
| --- | --- |
| 目标与输出 | 说明何时调用工具、何时交付完整 Markdown，以及如何用状态工具报告限制或失败。 |
| 研究交付要求 | 运行绑定检索实验部署时插入 `conversation.research_entry.explicit`，说明实验、材料冻结和报告交付的协作方式。 |
| 原生动作协议 | 按当前声明的名称、字段和大小写调用工具，每次独立提交全部必填项，参数不从历史调用继承。 |
| 输入边界与验收 | 模型依据原话、计划、回执和拒绝反馈推进。研究入口的确定性交付要求随绑定部署提供。 |
| 工具执行边界 | 说明使用可见能力、根据拒绝反馈修复，以及如何区分计划、权限和执行事实。 |
| 取证与读取 | 说明如何获得和使用实际证据，如何理解预览、截断和续读。 |

首条系统消息统一说明提交参数、可能写入与重试前核对的规则，不逐项列出已声明的工具。每个动作的具体约束由[工具插件](../adr/0120-tool-declarations.md)随原生声明提供。工具变化可影响指引区块选择。未加载能力的发现目录仍由对应插件提供。普通工具次数耗尽时保留声明，收尾指令由[步骤上下文](agent-loop.md#11-普通工具额度耗尽后的收尾反馈)承载。

委派调用说明随该工具的声明进入请求。应用内知识退役前，曾用 LongDS Task 3 同一步的请求核对知识和委派说明。该历史回放中，关闭两个工具组后，首条系统消息由 12,008 字节缩至 9,771 字节，9 项业务与控制工具声明逐项一致。清理前的实发请求的历史路径为 `.tmp/nyc3u-1120/c/sdk/2efc03d42dd442e5bfe5b4026af033b0.http.request.json`，三组请求回放的历史路径为 `.tmp/longds-tool-guidance-20261121/report.json`。本次工作区缺少这两份归档。

顶层 Web 会话通过 `tools` 声明三个原生 Goal 工具。系统规则从本次实际可用的原生工具声明生成，目标正文和结果沿工具调用与回执传递。[Goal 工具](local-tools.md#5-conversation-直接声明的本地动作)

## 其他输入的位置

| 内容 | 所在位置 |
| --- | --- |
| 用户原话与附件 | 上传轮的 `user` 消息保留原话，并附上当前可见附件的名称、大小和获准访问的路径。详见[会话附件](tool.md#会话附件)。 |
| 系统续轮与目标状态 | 自动轮的任务输入使用 `system` 角色，带目标正文、ID、修订、轮号和上限。空会话由 Web 命令创建目标时，首次自动轮还接续已留存的原始 `user` 命令。更新结果沿原工具回执接续。收尾另以 `system` 提供终态。 |
| 已有决策与回执 | Provider Adapter 按历史位置接续 `assistant` 调用和配对的 `tool` 回执。工具定义单独序列化到请求的 `tools`。 |
| Step Context | 待办恢复、技能与 MCP 目录以及普通工具额度耗尽后的收尾指令，按需进入 `user` 消息。计划恢复位于后续 `system` 消息。 |
| 压缩恢复与运行反馈 | 需要定位压缩覆盖的原件时，Runtime 可追加独立的 `system` 消息。未随原生交换接续的拒绝原件，以及 Adapter 投影的部分运行反馈，也可占用独立的 `system` 消息。 |

首条系统消息中的插件指引可以随可用动作变化。目标正文和步骤接续信息由后续消息承载。配置和可用能力相同的相邻步骤可以接续原有前缀。缓存实际命中率由服务方用量单独记录。[主循环接续顺序](agent-loop.md) · [Provider 序列化](../../src/personal_agent/plugins/llm/llm/infra/sdk.py) · [反馈位置](runtime-feedback.md#1-反馈进入-context-的位置)

## 旧版 LongDS 请求示例

Task 3 首步使用英文模板和无人值守模式。回放生成的 `messages[0]` 以这段实际正文开头，其余系统指令省略。

```text
## Goal and output

Advance the necessary work for the user's current goal and ultimately deliver a complete result.
……
```

该历史样本的 `messages[1]` 是原题。后续 `user` 消息提供当前目标、任务选择和本步预算。首步的 `tools` 只有目标补丁和状态报告。第 34 轮第 5、6 步使用同一工具集，离线回放核对了两步预算不同、首条系统消息及工具定义逐字一致。首步系统消息的历史路径为 `.tmp/longds-system-prompt-audit-20261121/turn01-step1.system.txt`，三步构造回放的历史路径为 `.tmp/longds-system-prompt-audit-20261121/report.json`。本次工作区缺少这两份归档。
