# Conversation 主循环的 System Prompt

Conversation 主模型的首条 `system` 消息由主决策模板、当前任务的工作规则和按配置启用的提示组成。工具名称和参数定义位于请求的 `tools`，用户消息、系统续轮指令和执行回执沿各自的消息路径进入请求。本文说明主决策请求 `agent_interaction_turn` 的组成。其他模型任务见[上下文索引](README.md)。

[动态角色](local-tools.md#按需创建本地角色)只在该子会话每步的 `user` 上下文中标明来源和职责。父模型给出的角色文字按 JSON 字符串传入，不参与首条系统指令拼装。受信任的 `persona` 插件仍独立提供系统指令。工具列表由运行时逐步过滤，工具声明与实际授权不依赖角色文字。

## 从预设到模型请求

[插件装配](../architecture/code-map.md#受信任模块装配)在每个预设内用 Dishka 构造贡献工厂。主服务和每次成员激活分别绑定自己的 Pluggy 扩展。工具服务捕获可派发的声明。宿主通过 `system-prompt` 插件共享模板目录，各驱动通过 `PromptSources` 提供本次激活的入口、收尾规则和区块来源。[系统提示组装器](../../src/personal_agent/application/conversation/system_prompt.py)按这份声明和当前环境选取指引。[请求构造器](../../src/personal_agent/application/conversation/decision_request.py)负责把结果放到历史前后、记录来源并计量。[设计与验证](../adr/0087-plugin-runtime.md#2026-12-15-按当前步骤装配系统指令和运行上下文)

1. **选择指引。** [`PromptContext`](../../src/personal_agent/application/conversation/prompt_sections.py)只提供预设标识、是否为成员、规划与收尾状态、限制、测试模式、额度状态和可供指导的动作。动作使用应用名称。每条工具说明按声明分支的目标名和处理器共同筛选。扩展可用 `notes_for()` 取本步说明，无法通过该输入修改工具 Schema、读取完整日志或取得调度绑定。
2. **贡献内容。** [`PromptExtension`](../../src/personal_agent/application/conversation/agent_events.py)接受固定 `PromptParts` 或以本步上下文为参数的函数。`system` 是使用规则，`context` 是本步运行信息。两者均为 `PromptSpec` 元组，正文须已渲染。Pydantic 检查名称、版本和正文非空。返回空区块用 `PromptParts()`。同一步内插件区块不能重名，也不能复用已选中的主模板、任务规则、研究指引或测试提示名称。冲突或异常中止组装。
3. **排序与重建。** 两类内容分别按 `order` 从小到大排列，同值保持绑定顺序。插件只能在对应分区内排序。容量测算与历史压缩可能重复构造请求，提供方须只读且可重复执行。每次只使用新结果，解绑或失去动作后不沿用旧区块。已登记请求沿原记录恢复。插件退出随[绑定](../architecture/hooks.md#决策准备与终答前检查)释放。
4. **恢复和反馈。** 历史读取完成后，`step_messages()` 只补充已不可见的待办与最近计划审阅，保留原始位置。待办、插件环境和额度反馈依次进入末尾 `user`。目标收尾、执行限制、规划模式和审阅恢复依次进入之后的 `system`。没有内容的分区省略，原生工具回执仍和调用配对。

**预设指令与时间。** 可选的 `persona` 与 `agent-instructions` 按装配顺序把部署方的角色正文和指定文件快照加入系统区，保留原文中的花括号。文件由部署方固定路径和字节摘要。每个预设各自绑定，具名子预设不从父预设复制，继承模式沿用父绑定。可选的 `time-context` 把本步预留时记录的 UTC 时间按配置偏移显示在末尾的运行信息区，测量、重建和恢复共用事实。它不推断浏览器时区。三项均不改变工具授权。见[组合设计](../adr/0087-plugin-runtime.md#2026-12-15-按预设选择控制工具来源和运行信息)。

## 首条系统消息的组成

每个主会话在创建时选用部署允许的预设，成员依据受理时的选择或父绑定装配。系统区块与动作使用同一预设实例。显式成员角色通过 `start_agent.profile` 枚举选择，未指定成员清单时保留继承父绑定的 `local`。

下表的第 3 至 5 项来自默认插件组合。其他预设可以贡献独立的指令，即使该步没有可用工具。版本随请求登记，技能加载后的回执模板版本通过 `related_versions` 记录。

| 顺序 | 区块 | 内容与出现条件 |
| --- | --- | --- |
| 1 | 主决策模板 `conversation.action` | 始终使用。说明交付、原生工具调用、输入边界、工具执行、证据和当前能力。展开顺序见下一节。 |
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
| 原生动作协议 | 要求按本次声明的名称和参数调用工具。 |
| 输入边界与验收 | 模型依据原话、计划、回执和拒绝反馈推进。研究入口的确定性交付要求随绑定部署提供。 |
| 工具执行边界 | 说明使用可见能力、根据拒绝反馈修复，以及如何区分计划、权限和执行事实。 |
| 取证与读取 | 说明如何获得和使用实际证据，如何理解预览、截断和续读。 |
| 运行数据 | 插入当前能力的选择约束，例如计划审阅前允许使用的工具、可能写入的动作和委派允许的范围。 |

运行数据从本步最终动作声明和有效能力构造。部署装配、权限、工具组、本轮限制和自动轮收尾状态改变声明时，这段文字可能随之变化。普通工具次数耗尽时保留普通工具声明，收尾指令由末尾的 Step Context 承载。工具参数类型、必填项及具体调用方式由各自的工具声明提供。[能力规则投影](../../src/personal_agent/application/conversation/model_actions.py) · [普通工具额度反馈](agent-loop.md#11-普通工具额度耗尽后的收尾反馈)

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

首条系统消息中的能力约束可以随可用动作变化。目标正文和步骤接续信息由后续消息承载。配置和可用能力相同的相邻步骤可以接续原有前缀。缓存实际命中率由服务方用量单独记录。[主循环接续顺序](agent-loop.md) · [Provider 序列化](../../src/personal_agent/infra/structured_model.py) · [反馈位置](runtime-feedback.md#1-反馈进入-context-的位置)

## 旧版 LongDS 请求示例

Task 3 首步使用英文模板和无人值守模式。回放生成的 `messages[0]` 以这段实际正文开头，其余系统指令省略。

```text
## Goal and output

Advance the necessary work for the user's current goal and ultimately deliver a complete result.
……
```

该历史样本的 `messages[1]` 是原题。后续 `user` 消息提供当前目标、任务选择和本步预算。首步的 `tools` 只有目标补丁和状态报告。第 34 轮第 5、6 步使用同一工具集，离线回放核对了两步预算不同、首条系统消息及工具定义逐字一致。首步系统消息的历史路径为 `.tmp/longds-system-prompt-audit-20261121/turn01-step1.system.txt`，三步构造回放的历史路径为 `.tmp/longds-system-prompt-audit-20261121/report.json`。本次工作区缺少这两份归档。
