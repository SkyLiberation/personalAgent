# ADR 0116　工具预设、按名解析和派发绑定

2026-12-18。补充 [ADR 0108](0108-tool-steps.md) 的执行边界。直接替换内部端口，外部入口、权限策略、历史绑定、模型声明和持久化格式不变。

## 问题和判据

以 1701b38d 加[改前工作树](../../.tmp/tools-core-1218/before/personal_agent/)为基线。在源码包目录执行以下检索。

```powershell
rg -n '\.executor\.|_registries' orchestration/runtime.py orchestration/deferred_tool_access.py orchestration/capability_inventory.py
rg -n 'interaction_result_contract|expected_binding: ToolBindingIdentity \| None|validate_workflow_call|invoke_workflow' application/conversation governance/registry.py
```

宿主重复维护注册表映射，角色预览先构造完整模型投影，再逐名解析。执行时先取结果契约，再查一次实现。两个读取之间动态来源可能刷新。原有网关还会复核当前绑定，没有观察到越权执行。本次收拢责任，不主张已发生错误派发。目标是消除上述匹配，同时保留独立的准入、派发和实际尝试检查。

## 参考与决定

核对 DeepSeek Harness 提交 `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。[基础装配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L534)分别安装服务和根注册表。[循环](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L295)捕获本步声明，向[批次入口](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L572)交回原步骤。

| 参考机制 | 本工程的职责与约束 |
| --- | --- |
| [作用域选根](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/tools/src/index.ts#L481)和[原生根](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/tools/src/native-registry.ts#L28) | `tools` 插件统一处理预设选择、清单、直接调用和停止接单。预览使用已通过入口策略的定义，委派服务保留父级限制、激活和工作区授权。会话执行继续复查。每个预设仍由容器选择一个根。部署组件收集各预设的 `Tools` 并由插件注册 `ToolHost`。它按角色顺序发布只读映射，供循环、委派、清单和默认直接调用选择同一个根。预设不导入跨预设集合。 |
| [按名查找和有序列举](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/tools/src/entries.ts#L228) | 原生根按主名、别名和操作标识索引挂载。注册与撤挂在同一锁内同步索引，有序枚举仍按挂载顺序。索引只定位来源，动态定义在锁外现读，限制和重挂身份仍参与解析。代价是每个已占名称多一个索引项。 |
| [声明身份](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/tools/src/step.ts#L30)、[派发复查](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/tools/src/index.ts#L556)和[捕获结果处理函数](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/tools/src/pipeline.ts#L198) | 从步骤调用取得已绑定的工具请求，强制携带原绑定，调用标识取自执行作用域。准入和派发各自读取当前定义。派发把实际定义的结果契约与输出一起交还。缺失或不匹配时返回未执行反馈，不借用替代实现的渲染规则。跨进程沿用 `accepts_recorded` 的稳定契约判断。 |
| [批次执行](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/tools/src/batch.ts#L108) | 保留独立的有序结算、审批、恢复与执行前复查。会话端口只服务模型工具。移除没有生产消费者的工作流方法及专用反馈，直接调用仍按暴露级别受控。 |

跨步骤缓存定义会延长已撤销的授权。用进程内对象身份替代记录的绑定则无法恢复原请求。只共享当前一次派发的定义和结果契约，网关仍检查调用时的权限及在册身份。

## 验收

对照改前和改后的规划、双仓委派、限流重启、历史续轮和计划审阅，要求请求原件一致，审阅正文与调用标识一致。用已有工具请求检查双根与缺根拒绝、限制、撤挂、重挂、执行策略和原文保存。用真实 Web 中文双仓任务检查 A0 东仓 731 和 A1 西仓 286、各一次查询、角色隔离、回执及关闭顺序。授权扩大、旧挂载接管、请求漂移或重复执行均应阻断交付并撤回相应机制。

## 验证结果

以下链接指向本地开发证据。相对本轮开始时的工作树，[生产差异](../../.tmp/tools-core-1218/production.patch)覆盖 16 个文件，新增 246 行、删除 299 行。两组检索的匹配行分别从 7、14 降至 0。部署侧新增一份只读的预设索引，删除 Runtime 的注册表副本。角色预览省去模型结构转换，保留按名确认当前绑定，避免把过期的策略快照直接交给委派服务。

- [请求对照](../../.tmp/tools-core-1218/compare.py)覆盖主子隔离、规划与注入、重试、历史和方案审阅。13 对请求逐字节相同，23 条请求记录版本分布一致。方案审阅复现原调用标识和 4,829 个字符的正文。主动截断的模型调用只验证请求边界。
- 首次回放缺少本地验证插件的入口元数据。补齐后，[改前基线](../../.tmp/tools-core-1218/scopes-before.log)与[最终配置对照](../../.tmp/tools-core-1218/stale-final.log)都拒绝缺根和双根。两种策略配置下注册、限制、恢复、卸载和重挂的八次通知顺序一致。限流、超时和原文保存行为一致。1,853,056 字节的实际归档结果均限制在 51,200 字节以内。
- [旧绑定回放](../../.tmp/tools-core-1218/stale.py)使用同一个归档库存调用，对照原记录的绑定和已撤销的动态挂载，在两种配置下共检查四次。准入均返回 `capability_missing`，派发均返回 `not_executed`，没有调用新实现。
- [最终 Web 运行](../../.tmp/tools-core-1218/web-final/receipt-audit.json)使用 MiniMax-M3.1-Flash 和本地库存验证插件。2 个中文任务均满足目标答案与调用判据，东仓 A0 为 731，西仓 A1 为 286，各查询一次。4 个角色共 12 次请求，系统消息和工具声明与改前相符。主会话没有获得查询工具。预设清单、原始调用、回执和[关闭顺序](../../.tmp/tools-core-1218/web-final/probe.log)通过检查。

[依赖检查](../../scripts/check_layers.py)限制宿主、清单和委派直接导入执行器，并限制 Runtime 重新收集预设。中英文提示目录均可构造。本轮未开展真实远端 MCP 写审批、并发热更新压力验证或公开数据集发布评测。
