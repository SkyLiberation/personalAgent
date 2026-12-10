# 工程架构入口

本目录是 personalAgent 现行工程架构的唯一入口。后续设计、开发、重构和评审以此定位职责与正式链路；框架随真实需求和证据演进，维护流程由 [ARC：架构基线与演进](../devSpec/architecture-ownership.md#8-架构基线与持续演进)拥有。

## 按任务阅读

| 任务 | 阅读入口 | 正文责任 |
| --- | --- | --- |
| 只读分析现有代码设计 | [Agent 代码设计分析](../../.agents/skills/analyze-agent-code-design/SKILL.md)、[代码地图](code-map.md) | 从代表性链路核对设计声明、实际职责与物理目录 |
| 定义、设计或维护架构并判断业务适配 | [架构设计与维护 skill](../../.agents/skills/design-project-architecture/SKILL.md)、[ARC](../devSpec/architecture-ownership.md) | skill 提供业务驱动的设计与维护方法，ARC 拥有事实、分层及准入门禁 |
| 理解系统与用户目标的执行链 | [当前核心架构](core-architecture-current-state.md) | 全局职责、决策与执行交接、产品边界 |
| 定位 Session、Turn 与主决策步骤 | [当前生命周期坐标](core-architecture-current-state.md#32-会话运行与主决策的现状)、[Session、Turn 与 Step 替换规格](../optimization/to_verify/conversation-loop-boundaries.md#320-sessionturn-与-step-生命周期)、[ADR 0054](../adr/0054-session-run-step-journal.md) | 架构正文说明已装配的 Session、Turn、Step，规格记录生命周期约束及验证范围 |
| 区分当前主循环与待整理边界 | [现状混合点](core-architecture-current-state.md#31-当前主循环的职责混合)、[主循环边界 Spec](../optimization/to_verify/conversation-loop-boundaries.md) | 现状与候选分开；候选说明交付、核验适用性与上下文治理，不代表已实现 |
| 定位修改位置、Port 和装配点 | [代码地图与依赖](code-map.md) | 实际包职责、功能入口、物理布局与架构约束的差异 |
| 隔离日志、计量、重试等横切关注点 | [横切机制与 AOP](cross-cutting.md)、[编码质量 skill](../../.agents/skills/write-quality-code/SKILL.md#2-隔离切面保持业务主流程清楚)、[COD 横切约束](../devSpec/code-structure.md#51-横切关注点与显式组合) | 架构正文维护现有实现与装配，skill 拥有机制选择方法，COD 拥有强制边界 |
| 定位已接入的 Hook 和生命周期回调 | [Hook 与生命周期回调](hooks.md) | Conversation 事件的订阅、触发和恢复，以及入口和模型传输的具名回调 |
| 切换或扩展模型 Provider | [模型调用组合](cross-cutting.md#2-模型调用的实际组合)、[配置绑定](../env.md#provider-选择与参数绑定) | 独立 provider 策略、显式工厂注入及实际模型绑定 |
| 调整模型失败分类、退避及发送后窗口恢复 | [模型请求恢复 ADR](../adr/0073-model-request-recovery.md)、[验收记录](../optimization/completed/model-request-recovery.md) | 失败解释、派发、会话等待及重建的责任边界 |
| 调整会话沙箱、工作区文件或 Bash 挂载 | [工作区授权 ADR](../adr/0076-session-workspace-sandbox.md)、[代码地图](code-map.md) | 目录授权、执行锁、文件操作和进程执行的职责 |
| 设计 MCP Server 或 Toolathlon 接入 | [MCP 客户端与 Toolathlon 评测接入 Spec](../mcpDesign/README.md) | 工具连接生命周期、映射、接入条件与评测隔离 |
| 设计插件、middleware 与 hook 的扩展位置 | [主循环扩展设计](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/conversation-loop-boundaries.md#L287) | 后续扩展设计及验证记录 |
| 确定某个能力的详细行为 | [权威专题索引](../README.md#按主题找权威文档)、[业务链路](../workflow/README.md) | 专题拥有契约，workflow 解释具体用例；本目录只链接详细正文 |

新增需求的事实归属、依赖方向与框架准入遵守 [ARC](../devSpec/architecture-ownership.md)。本目录说明现行实现，候选方案按表中入口单独阅读。

## 架构、规范与证据的分工

| 内容 | 唯一归属 |
| --- | --- |
| 当前实现、正式入口与代码坐标 | 本目录及其链接的专题正文 |
| 必须遵守的事实归属、依赖与演进规则 | [ARC](../devSpec/architecture-ownership.md)；横切实现的强制边界由 [COD](../devSpec/code-structure.md#51-横切关注点与显式组合)拥有 |
| 设计规格、实现前依据和验证顺序 | [Spec 结构](../chinese-writing-spec.md#62-spec-结构与需求追溯)、[EVD](../devSpec/change-evidence.md#7-强制开发与设计流程)；在对应问题的唯一设计中记录架构影响 |
| 实质架构决定、兼容及实施例外 | [ADR 准入](../devSpec/migration-release.md#2-adr-准入)与对应 ADR |
| 尚未闭环的方案和实际产品结果 | [候选索引](../optimization/to_verify/README.md)、[评测盘点](../evals/02-current-case-inventory.md) |

代码地图标明物理布局与架构约束的差异。架构变更按 [ARC](../devSpec/architecture-ownership.md#8-架构基线与持续演进)同步。

既有取舍与证据分别见 [Runtime 装配整理](../optimization/completed/runtime-composition-boundary.md)、[旧模型流退役](../optimization/completed/model-streaming-retirement.md)和[策略审计隔离](../optimization/to_verify/runtime-policy-audit-isolation.md)。本入口不重复维护这些问题的验收状态。

## 维护验收

沿代码地图核对正式入口、Port、实现和装配，区分约束、当前实现与已验证结果。文档归属和引用按 [DOC](../AGENTS.md#5-提交前检查)检查，本目录包含在规范检查范围内：

从仓库根执行：

```powershell
.\.venv\Scripts\python.exe scripts/check_dev_spec.py
git diff --check
```

代码依赖变化另运行 `scripts/check_layers.py`；其范围见[代码地图](code-map.md#4-依赖检查的权威来源与覆盖)，CI 配置见 [architecture.yml](../../.github/workflows/architecture.yml)。产品变更按 [REL 完成门禁](../devSpec/migration-release.md#3-完成检查表)验收，文档检查不证明用户结果。
