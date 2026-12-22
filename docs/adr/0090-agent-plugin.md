# ADR 0090　由 agent 插件统一管理本地 Agent

2026-12-17 接受设计。实施与验证见末节。后续由 [ADR 0091](0091-agent-loop-plugin.md) 接管工厂装配与子驱动作用域。[ADR 0106](0106-agent-lifecycle.md) 更新工厂发布、驱动与激活的分工。以下保留本次决策记录。

## 问题与边界

主会话和本地成员都要取得已授权预设的驱动，恢复时沿用原绑定。基线为 `e48b149a` 上包含插件化改动的工作树，改前源码保存在 `.tmp/agent-plugin-1217/before/src`。在该快照与目标的 `src/personal_agent` 下比较以下命令。

```powershell
rg -n '(_conversation_service|_conversations|BuildChild|_active: dict\[ExecutionScope)' orchestration application/conversation/agent_events.py
rg -n 'ConversationService\(|AgentRegistry\(|AgentFactory\(' orchestration
```

改前宿主直接按组件取主服务，推进器和宿主都保存服务映射，委派持有独立的子工厂类型。每份事件服务独立登记驱动，Web 观察要遍历所有主预设判断一次事件。只将字典移到新模块仍会保留两条创建链和多份登记。此次内部重构集中这些依赖，另在部署清单列出必装插件。工具、模型决策、凭据、业务写入、恢复协议和原有驱动事件顺序保持。没有旧接口过渡期或数据迁移。

## 采用依据与决定

核对本地 DeepSeek Harness 提交 `5cbf6b8d61` 的下列实现，仅据此对照机制。

| 参考机制 | 本工程决定与防护 |
| --- | --- |
| [注册表及工厂](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent/src/index.ts#L421)接受单个工厂，[驱动插件](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L220)提供实现 | A1。宿主固定安装一次 `agent`，只接受一个已注册的驱动工厂。主预设在启动时构造，服务由应用作用域释放。新会话按所选预设进入，恢复按日志或队首绑定选择。冲突继续拒绝，排队冲突标记 `preset_changed`。 |
| [子 Agent 创建与恢复](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/subagent/subagent/src/manager.ts#L1046)复用注册表，[初始化失败清理](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L409) | A2。委派经同一 `Agents` 服务打开子驱动。按已冻结的预设校验，激活结束或构造失败时释放资源。租约、资源、父任务与成员授权仍由委派检查，[动态角色](0089-dynamic-role.md)随子会话绑定，续发时复用。外部成员走原网关。 |
| [发起方作用域](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent/src/index.ts#L358)与[活跃登记](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent/src/index.ts#L515)按实例撤销 | A3。插件拥有部署内唯一 `AgentRegistry`。用主体、会话和轮次定位活跃句柄，在创建通知前登记，重复驱动拒绝，释放通知后撤销。发起方随执行上下文绑定和复原，迟到的流式回调必须匹配同一激活。Web 只看本主体前台驱动。上下文不授予权限。 |

**整体复审。** 主预设服务可同时驱动多个主体，不能作为会话身份。等待和恢复会结束并重新进入一次驱动，因此沿用现有激活边界。按会话常驻对象会增加逐出、重新授权和关闭协议。注册表只保留驱动期间的技术状态，跨线程委派仍用显式父任务绑定。Journal 拥有轮次事实，收件箱、执行循环和模型选择沿用原实现。删除旧映射、子工厂回调和每服务活跃表后，调用方只需了解插件契约。新增成本为一份部署级索引、一次上下文绑定和工厂契约。

## 验收与环境修正

A1 至 A3 使用[双仓归档](../../.tmp/plugin-boundaries-1215/live/checked.json)核对队列恢复、请求一致性、跨主体隔离和释放顺序。部署关闭后再取主服务必须拒绝，防止容器清空缓存后重建服务。实际运行逐仓检查成员授权、一次查询和答复数量。若出现重复工厂或越权，停止切换并撤回相关改动。

历史库存验证包的 `system_prompts` 已退役，隔离副本用 `PromptExtension` 贡献相同原文。首轮 Web 沿用历史插件名时，东仓得到 731，调用了两次库存查询。西仓被错误的跨仓合计计数中止。保留 [首次记录](../../.tmp/agent-plugin-1217/live-web.log)。核对原始和本次请求，原负责人有四个工具，现有预设缺少由 [成员通信](../../src/personal_agent/plugins/subagent/tool_subagent_control/plugin.py) 提供的等待与列举工具。缺少工具是否导致重复查询仍未证明。

只修正验证配置，负责人显式装配 `agent-communication` 和 `budget`，恢复历史工具集合与预定每例上限。按相同输入和原判据复验一次，主预设最多 12 次调用，每个成员激活最多 4 步。逐仓核对实际调用、每仓仅一次查询、服务退出和结果。保留首次结果，配置不同不作收益对照。

## 实施状态

本次切换将主、子会话接入 [`Agents`](../../src/personal_agent/plugins/core/agent/plugin.py)。[驱动登记](../../src/personal_agent/plugins/core/agent/registry.py)只保留活跃句柄与目录指纹。工厂最初由[组合根](../../src/personal_agent/orchestration/providers.py)提供，后续改为由 `agent-loop` 注册和撤销。

| 验收 | 本次证据与结论 |
| --- | --- |
| A1、A2 装配 | 默认、空清单、显式声明 `agent` 三种配置均解析出唯一的部署服务。旧入口搜索为零。对照改前快照，[代码差异](../../.tmp/agent-plugin-1217/target.patch)含 13 个生产文件和层级检查，增加 265 行、删除 124 行。新增两处主要阅读入口，调用方不再保存主服务映射或接收单独的子工厂。按作用域查找活跃实例替代逐主预设扫描。 |
| A1、A3 恢复和失败 | 用 [改前回放](../../.tmp/agent-plugin-1217/offline.py)与[目标回放](../../.tmp/agent-plugin-1217/verify.py)重开两条已入队输入。两份首发请求各 5,234 字节，分别与改前完全相同。模拟 HTTP 400 后两例均配对释放，无跨主体通知。目标驱动内可查到同一发起方，退出后没有活跃残留，关闭后再次解析服务被拒绝。[回放日志](../../.tmp/agent-plugin-1217/verify-final.log) |
| A1 至 A3 实际调用 | [修正后的双仓配置](../../.tmp/agent-plugin-1217/verified/profile.json)经正式 Web 和真实 MiniMax-M3.1-Flash 运行，[验收 2/2](../../.tmp/agent-plugin-1217/verified/checked.json)。东仓 A0 返回 731，西仓 A1 返回 286。各组主服务 4 次请求、子激活 2 次请求，成员各查询一次。按 [核对脚本](../../.tmp/agent-plugin-1217/audit.py)检查 12 份请求的角色工具与私有配置隔离，并核对[资源释放顺序](../../.tmp/agent-plugin-1217/verified/probe.log)。 |

[本地核验清单](../../.tmp/agent-plugin-1217/manifest.sha256)保留源码、输入、输出和配置校验和。检查命令为 `scripts/check_layers.py`、`python -m ruff check --select F401,F811,F821 src scripts` 和 `scripts/check_dev_spec.py`。双仓库存来自隔离验证插件。未模拟并发高负载、进程异常退出或远程成员恢复。该工作树的定向结果不作为发布证据。
