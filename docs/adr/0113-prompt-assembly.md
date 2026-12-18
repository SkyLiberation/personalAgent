# ADR 0113　具名提示区块与步骤恢复

2026-12-18。更新 [ADR 0105](0105-system-prompt.md) 的提供方协议和窗口恢复。直接替换内部 API，不迁移旧数据。职责和模型可见顺序见 [System Prompt](../context/systemPrompt.md)。

## 问题和验收目标

1701b38d 加[改前工作树](../../.tmp/prompts-1218/before/personal_agent/)中，`rg -n 'PromptParts|build_decision_request' src/personal_agent` 可见多个提供方自行插值、决定分区并返回整组正文。组装前无法根据区块名称选择作用域，容量测算和历史压缩每次构造候选都重新读取注册表。窗口拒绝后，`LoopRequests.replace_overflow` 重新求值再套用原请求版本。此时步骤已登记，`preparing_model_step` 已清除。

[窗口回放](../../.tmp/prompts-1218/overflow-base.log)对真实双仓任务使用可控的窗口拒绝响应。两次首发的末尾用户消息均有“当前仓库记录”，两次候选重建都再次调用同一提供方且预留时间为空。按预留时间生成区块的提供方依赖的事实已不存在。这里证明了重算和输入缺失，未证明真实服务方发生窗口故障。

## 取舍与采用

核对本地 DeepSeek Harness `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。[基础装配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L546)加载服务，[主循环](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L286)捕获当前模型和工具后组装提示。

| DSH 机制 | 本工程决定 |
| --- | --- |
| [具名定义](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/index.ts#L549)、[作用域与变量](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/index.ts#L695) | 提供方声明带版本的指令或步骤上下文、可见条件和变量。按主体、会话和轮次过滤，严格更窄的作用域可以覆盖同分区定义。拒绝同级和不可比较的冲突，禁止覆盖核心区块或更改角色。仅对选中的模板显式插值，变量属于区块，避免技能和 MCP 目录的同名变量混用。 |
| [刷新上下文](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/index.ts#L663) | 每次准备主模型步骤捕获一次提供方集合。相同可见事实复用渲染结果，工具可见性等变化时重算。主、子驱动分别绑定。工具与权限仍由已有工具服务提供。历史选择后依可见性补回待办、规划和执行限制。 |
| [已接纳区块投影](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/projection.ts)与[压缩后重建](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/admission.ts#L87) | 本工程每步提交完整原请求。将系统版本、步骤区块位置与可见事实摘要随该请求的历史绑定保存，原件是唯一正文。窗口替换从原件恢复固定部分，只重建本次选择的历史和必要恢复信息。原位置或可见性不符时拒绝替换。普通重试沿用原请求。下一步重新组装，卸载即失效，无需追加退役消息或复制会话提示日志。 |

直接缓存整个请求会阻止历史压缩。仅保留当前时间无法恢复已卸载的提供方。每步局部快照和原件位置分别覆盖登记前后，避免跨会话缓存。新增成本是声明校验、作用域消歧和每次主请求的少量位置元数据。

## 验收

同一工作树前后对照双仓续轮、重启、规划与注入、补充输入、作用域、重试和窗口拒绝的实际请求与版本。规划初次使用不支持审阅的预设，改用原有 [combined 入口](../../.tmp/prompts-1218/combined.py)启用计划工具，独立记录。检查过滤、解绑、覆盖、同级及不可比较的冲突、跨分区覆盖、原文与变量隔离。关联版本跟随提供方在声明中的位置，不能统一挪到所有上下文之后。窗口拒绝时提供方只求值一次且无有效缩减时不重发，另用内置时间插件核对恢复原文。用本次 Web 双仓完整历史副本续轮，首发模拟窗口拒绝，摘要请求送同一真实模型。在压缩有效时应产生唯一替换请求，保留原系统消息、末尾动态信息和工具，重新标记历史位置。截获替换请求后停止，不计为整例交付。真实 Web 入口使用 MiniMax-M3.1-Flash 和验证库存插件，要求东仓 731、西仓 286，按原始调用和回执核对角色、工具、预设与资源释放。若改动导致串读、越权、正文或工具漂移、重复派发，停止接入，定位最早偏差并撤回不能保持的机制。

## 验证结果

- [改动对照](../../.tmp/prompts-1218/production.patch)以本轮开始的工作树为准。生产代码 17 个文件增加 370 行、删除 162 行，净增 208 行。新增代码集中在声明校验、覆盖选择、步骤快照和原件位置校验。`rg -l 'PromptParts' src/personal_agent` 从 8 个文件降至 0 个。
- [离线对照](../../.tmp/prompts-1218/compare.py)的七组输入使用真实 Web 阶段产物，截获出站后返回受控失败。16 份 HTTP 请求逐字节一致，按轮次比对的 26 份持久化请求版本均一致，其中 12 份来自复用历史。主、子驱动隔离另以[原始工具调用回放](../../.tmp/prompts-1218/isolation-final.log)核对，临时提供方只影响主驱动。
- [作用域回放](../../.tmp/prompts-1218/scope-final.log)核对解绑、过滤、静态花括号和覆盖时跳过未选变量。[冲突回放](../../.tmp/prompts-1218/conflicts-final.log)的同级、不可比较、跨分区和被更窄声明遮挡的同级冲突均在请求前拒绝。两份模板中的同名变量独立求值，值内花括号保真，关联版本顺序保持。
- [窗口拒绝](../../.tmp/prompts-1218/overflow-final.log)两例提供方均从两次求值降到一次，恢复区块与首发一致，无可压缩历史时没有重复发送。[时间插件](../../.tmp/prompts-1218/clock-corrected.log)两例均保留原时间与 UTC+08:00 偏移。初次验证误把预设配置写入插件名列表，改正验证配置后重跑。
- [真实 Web 回执](../../.tmp/prompts-1218/web/receipt-audit.json)两例均通过。东仓 A0 为 731，西仓 A1 为 286，各由对应成员查询一次。12 份实发请求的首条系统消息和工具均与改前对应预设一致，四个预设清单、调用来源、隔离与释放通过核对。验证后细化了同名冲突和关联版本处理，最终代码重跑了全部七组离线对照及隔离回放。
- [压缩与替换回放](../../.tmp/prompts-1218/inspect_recovery-measured.log)使用上述真实会话的副本。初次直接改预设被会话绑定拒绝，遂保留原预设，经宿主临时绑定同一个时间提供方。东仓首次收到[真实摘要](../../.tmp/prompts-1218/compress-host/0.result)后未重发。诊断时核对摘要请求除快照标识外一致，回放该响应，输入估算从 2478 增至 2504，容量检查拒绝替换。西仓真实摘要使估算从 2444 降至 2262。替换请求仅一次，消息从 11 条减至 5 条，首条系统消息、末尾步骤信息与工具逐项一致，变量求值一次，历史激活摘要已更新。窗口拒绝和截获后的 HTTP 400 为受控响应。
- 工程检查使用本地虚拟环境的 `scripts/check_layers.py`、`ruff check --select F401,F811,F821 src scripts`、`scripts/check_dev_spec.py` 和 `git diff --check`。上述本地归档均位于忽略目录。验证范围限开发工作树、中文请求和所选插件，未执行公开数据集发布验收。
