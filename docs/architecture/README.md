# 工程架构入口

personalAgent 由会话主循环推进。Agent 事件组织步骤和请求策略，Capability 事件连接能力执行与观察，Session 事件按轮次投影 Journal 的已提交事实。[三域在架构中的位置](core-architecture-current-state.md#33-会话事件在架构中的位置) · [根据用途选择入口](hooks.md#按用途选择入口)

## 按任务阅读

| 任务 | 阅读入口 | 正文责任 |
| --- | --- | --- |
| 理解产品入口、分层和执行链 | [当前核心架构](core-architecture-current-state.md) | 业务事实、模型决策、执行和交付的分工 |
| 定位会话、轮次、步骤和提交位置 | [会话坐标](core-architecture-current-state.md#32-会话运行与主决策的现状)、[恢复与观测](core-architecture-current-state.md#8-持久化恢复与观测) | 区分轮次修订、会话提交序号、模型调用与物理尝试 |
| 理解生命周期事件和扩展 | [即时通知](hooks.md#agent-与-capability-的即时通知)、[Session 事件](hooks.md#轮次事件的当前归属)、[评测接入](hooks.md#评测-hook-接入) | 事件顺序、观察范围、同步反馈、终答前通知、失败和释放 |
| 定位页面更新、重新连接和执行恢复 | [渠道入口](core-architecture-current-state.md#3-正式入口与对话主链)、[页面观察协议](../api.md#sse-响应) | 区分输入受理、视图续读与原轮接续 |
| 定位代码、Port 和装配点 | [代码地图与依赖](code-map.md) | 实际包职责、功能入口、装配关系和依赖检查范围 |
| 装配工具、委派及宿主资源 | [插件装配](code-map.md#受信任模块装配) · [决定与验证](../adr/0087-plugin-runtime.md) | 构建、会话作用域、关闭与回滚 |
| 区分会话扩展、策略审计和模型追踪 | [横切机制](cross-cutting.md)、[模型请求准备](hooks.md#模型请求准备与历史压缩) | 指定调用边界、实现与装配顺序 |
| 切换或扩展模型 Provider | [模型调用组合](cross-cutting.md#2-模型调用的实际组合)、[配置绑定](../env.md#provider-选择与参数绑定) | 独立 provider 策略、显式工厂注入及实际模型绑定 |
| 调整模型失败分类、退避及发送后窗口恢复 | [模型请求恢复 ADR](../adr/0073-model-request-recovery.md)、[验收记录](../optimization/completed/model-request-recovery.md) | 失败解释、派发、会话等待及重建的责任边界 |
| 调整会话沙箱、工作区文件或 Bash 挂载 | [工作区授权 ADR](../adr/0076-session-workspace-sandbox.md)、[代码地图](code-map.md) | 目录授权、执行锁、文件操作和进程执行的职责 |
| 设计 MCP Server 或 Toolathlon 接入 | [MCP 客户端与 Toolathlon 评测接入 Spec](../mcpDesign/README.md) | 工具连接生命周期、映射、接入条件与评测隔离 |
| 确定能力的详细行为 | [权威专题索引](../README.md#按主题找权威文档)、[业务链路](../workflow/README.md) | 专题维护契约，业务链路解释具体用例 |

## 架构、规范与证据的分工

本目录维护现行架构。只读分析按 [Agent 代码设计分析](../../.agents/skills/analyze-agent-code-design/SKILL.md)核对真实调用方。调整架构按[架构设计与维护](../../.agents/skills/design-project-architecture/SKILL.md)核对事实归属、依赖方向及装配。[ARC](../devSpec/architecture-ownership.md#8-架构基线与持续演进)规定基线维护要求。

| 内容 | 唯一归属 |
| --- | --- |
| 职责、依赖与横切约束 | [架构与事实归属](../devSpec/architecture-ownership.md)、[横切约束](../devSpec/code-structure.md#51-横切关注点与显式组合) |
| 设计准入和验证依据 | [Spec 结构](../chinese-writing-spec.md#62-spec-结构与需求追溯)、[变更证据](../devSpec/change-evidence.md) |
| 跨模块取舍及例外 | [架构决定](../adr/README.md)、[ADR 准入](../devSpec/migration-release.md#2-adr-准入) |
| 待验证方案与已解决问题 | [候选索引](../optimization/to_verify/README.md)、[完成记录](../optimization/completed/README.md) |
| 产品结果与发布限制 | [评测体系](../evals/README.md) |

## 维护验收

按[文档规范](../AGENTS.md#5-提交前检查)核对正文归属、源码坐标、链接、表格及图示。仓库根目录的检查命令如下。

```powershell
.\.venv\Scripts\python.exe scripts/check_dev_spec.py
git diff --check
```

代码依赖变化另运行 `scripts/check_layers.py`。覆盖范围见[依赖检查](code-map.md#4-依赖检查的权威来源与覆盖)，CI 配置见 [architecture.yml](../../.github/workflows/architecture.yml)。产品变更另按 [REL 完成门禁](../devSpec/migration-release.md#3-完成检查表)验收。
