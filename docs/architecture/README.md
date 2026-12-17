# 工程架构入口

从[会话主循环](core-architecture-current-state.md#31-会话主循环的职责)了解一次请求怎样变成答复。从[代码地图](code-map.md#2-从功能进入代码)查找实现和直接调用方。这里记录 personalAgent 的现行装配，产品结果见[评测归档](../evals/README.md)。

## 按任务阅读

[Agent 插件](../adr/0090-agent-plugin.md)说明主、子会话如何取得驱动、登记活跃实例并在退出时释放。[循环插件](../adr/0091-agent-loop-plugin.md)说明工厂注册、收件箱推进和模型步骤的装配。[工具插件](../adr/0093-tools-plugin.md)说明步骤目录和会话绑定。[工具扩展](../adr/0097-tool-runtime.md)说明注册表、执行策略与批次调度。[提示与会话插件](../adr/0094-core-runtime-plugins.md)说明提示组装、会话日志、读取和恢复的边界。[模型插件](../adr/0095-llm-runtime.md)说明模型目录、调用准备和流式派发。[模型扩展](../adr/0096-llm-plugins.md)说明重试决策及提供方的独立装配。

| 要解决的问题 | 阅读入口 |
| --- | --- |
| 如何对照不同业务，解释架构边界和演进方向？ | [personalAgent 整体架构介绍](architecture-overview.md) |
| 插件和角色预设怎样影响模型决策？负责人如何利用成员带回的证据？ | [从能力组合到模型决策](agent-decisions.md) |
| Web、CLI 和飞书何时启动或恢复一轮对话？ | [渠道与主链](core-architecture-current-state.md#3-正式入口与对话主链) · [后台推进](core-architecture-current-state.md#4-后台持续运行边界) |
| 如何关联会话、步骤、调用与提交？ | [会话坐标](core-architecture-current-state.md#32-会话运行与主决策的现状) · [持久化与恢复](core-architecture-current-state.md#8-持久化恢复与观测) |
| 修改某项功能要看哪些包和接口？ | [代码地图](code-map.md) · [依赖检查](code-map.md#4-依赖检查的权威来源与覆盖) |
| 哪些插件、工具和成员对一个预设生效？ | [受信任模块装配](code-map.md#受信任模块装配) · [部署配置](../env.md#运行时插件) · [ADR 0087](../adr/0087-plugin-runtime.md) |
| DeepSeek Harness 的 Agent 主循环由谁装配？标准预设与 personalAgent 有哪些差异？ | [宿主核心插件](dsh/standard-preset-comparison.md#web-宿主怎样装配核心插件) · [标准预设逐项对照](dsh/standard-preset-comparison.md#标准预设逐项对照) |
| 新增或调整插件时，怎样发现隐式依赖、服务膨胀和恢复风险？ | [插件化维护与风险排查](plugin-maintenance.md) |
| 怎样限制主、子会话和后台任务的用量？ | [预算插件](../adr/0088-budget-plugin.md) · [额度规则](../budge/README.md) |
| 如何订阅事件或在决策前提供反馈？ | [事件与同步扩展](hooks.md#按用途选择入口) · [评测接入](hooks.md#评测-hook-接入) |
| 页面重连能读到什么？ | [观察读取与恢复](hooks.md#观察读取与恢复) · [SSE 协议](../api.md#sse-响应) |
| 模型请求由谁准备、授权、重试和记录？ | [请求准备与历史压缩](hooks.md#模型请求准备与历史压缩) · [模型调用组合](cross-cutting.md#2-模型调用的实际组合) · [失败恢复](../adr/0073-model-request-recovery.md) |
| 工具执行如何受控？ | [工具执行策略](hooks.md#工具执行策略) · [策略审计](cross-cutting.md#4-横切实现的强制边界) · [工作区授权](../adr/0076-session-workspace-sandbox.md) · [MCP 接入](../mcpDesign/README.md) |

**外部参考**可按用途查阅 [DeepSeek Harness 插件数量与能力清单](dsh/plugin-catalog.md)，或通过[插件机制](dsh/plugin-mechanism.md)了解 Cordis 如何组合这些能力。两篇文档分别注明所用的源码版本。本工程的插件边界见 [Standard 能力对照与验证](../adr/0087-plugin-runtime.md#standard-对照与本轮验证)和上表的装配代码。

## 架构、规范与证据的分工

- [专题索引](../README.md#按主题找权威文档)维护详细行为契约，[业务链路](../workflow/README.md)说明具体用例。
- [架构规范](../devSpec/architecture-ownership.md#8-架构基线与持续演进)规定责任与依赖约束。[架构决定](../adr/README.md)记录跨模块取舍，[优化索引](../optimization/README.md)区分候选和完成记录。
- 走读代码使用 [Agent 代码设计分析](../../.agents/skills/analyze-agent-code-design/SKILL.md)，调整架构使用[架构设计与维护](../../.agents/skills/design-project-architecture/SKILL.md)。

## 维护验收

按[文档规范](../AGENTS.md#5-提交前检查)核对正文归属、源码坐标、链接、表格及图示。从仓库根目录运行以下检查。

```powershell
.\.venv\Scripts\python.exe scripts/check_dev_spec.py
git diff --check -- docs/architecture
```
