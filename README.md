# personalAgent

personalAgent 提供自然对话、文件和网页处理、MCP 工具调用和获准的子智能体委派。运行时负责权限、执行恢复和最终结果核验。

项目最关心的不是模型能否生成一个看起来合理的 JSON，而是五个工程问题：模型可以决定什么，谁拥有业务事实，动作是否真实发生，结果是否满足目标，以及什么时候才能向用户宣布完成。

```text
用户目标 + 当前可见 Context + 已提交 Observation
  -> 模型提出 typed Proposal
  -> Admission / Policy 校验结构、权限、风险和预算
  -> Application / Tool / Agent 产生执行事实
  -> Verification 判断语义结果
  -> Completion Gate 检查用户结果是否齐全
```

**Proposal 不是权限，工具成功不是目标完成，检索命中不是长期事实，Trace 也不是业务状态。** 这四条分离构成整个工程的设计主线。

## 项目解决什么问题

跨多步骤的任务需要沿用用户约束，确认有副作用的操作，并根据实际结果判断是否完成。

personalAgent 当前围绕以下用户旅程组织能力：

- 从 Web、CLI 或飞书表达自然目标，由同一 Conversation Use Case 处理；
- 读取用户上传的文件和外部网页，依据已读原文回答并标明来源；
- 经用户确认后执行已提议的工作区变更；
- 在配置了外部 GPT Researcher 时，按当前对话的目标委托有界子任务；
- 对明确要求响应结束后继续运行、稍后查询或调整的请求返回能力限制，不伪造后台成功。

## 核心能力与工程优势

README 只给出面试级摘要；每项能力的完整“问题—机制—收益—证据—边界”见[面试材料](docs/interview/INDEX.md)。

| 能力 | 当前机制 | 工程价值 |
| --- | --- | --- |
| 受治理的智能体循环 | 模型只提出回答、工作清单或动作；Application、Policy 和 Gateway 决定是否执行 | 保留模型开放语义能力，同时把权限、预算和副作用约束放在模型之外 |
| 按需工作清单 | 复杂对话才保存可验收工作项；用户调整生成新版本，已完成事实不能被覆盖 | 支持审阅、纠偏、跨轮恢复和 Completion，避免简单请求被通用 Planner 过度设计 |
| Context Engineering | 依次执行 Visibility、Requirement Retrieval、Semantic Selection 和 Budget Materialization | 权限过滤早于召回；大型结果保留真源，只将有界片段和引用交给模型 |
| 会话与原件 | Journal 保存会话和交付记录，Artifact 保存来源与工具产生的文件 | 支持按主体和会话接续任务，并回到确切的原始材料 |
| Tool、MCP 与子智能体 | 本轮能力投影、Proposal、Admission、执行网关、Observation、父级 Verification 分阶段处理 | 工具可见、当前获准和服务健康不再混为一谈；子智能体只完成有界子目标 |
| Durable Execution | 从已提交事实恢复对话、获准的工作区操作和 Agent 运行 | 已提交事实直接复用，结果不明的外部动作先对账，避免恢复时重复副作用 |
| Verification 与 Completion | 执行事实、语义满足和结果齐全分别判断 | 防止“工具返回成功”“子智能体结束”或“数据库新增记录”被误判为用户目标完成 |
| 可观测与评测 | Trace 解释 Proposal、拒绝、执行、验证和完成阶段；产品 E2E、机制测试和发布门禁分开 | 能定位失败发生在哪一层，也避免把局部测试通过外推为完整产品能力 |

## 能力如何协作

```mermaid
flowchart TB
    U["用户目标"] --> C["物化本轮 Context 与能力"]
    C --> M{"模型提出回答、Plan 或 Action"}
    M --> A{"Admission / Policy"}
    A -->|"拒绝或需修订"| F["DecisionFeedback"]
    F --> C
    A -->|"业务动作"| B["Application 唯一写入口"]
    A -->|"外部读取"| T["Tool / MCP Gateway"]
    A -->|"有界委托"| S["Agent Gateway"]
    B --> O["Observation / canonical facts"]
    T --> O
    S --> O
    O --> C
    A -->|"准备结束"| V["Verification"]
    V --> G{"Completion Gate"}
    G -->|"结果缺失"| F
    G -->|"结果齐全"| R["用户可见结果"]
```

运行外壳只统一交互协议，不吞并具体业务事实。当前对话和固定事务使用不同的协调方式：

| 协调方式 | 适用边界 | 事实责任主体 |
| --- | --- | --- |
| `ConversationWorkingPlan` | 当前复杂对话的审阅、纠偏和跨轮继续 | Conversation |
| Application Workflow | 工作区变更确认等固定事务 | 对应 Application / Domain |

两者可以共享执行网关、Artifact 和观测机制，但不共享可写 Plan 或业务状态。没有失败 baseline 证明必须存在的第二套调查循环已经移除；GPT Researcher 只作为 Conversation 可委托的执行资源。

## 评测与历史证据

项目坚持先证明用户错误，再评价机制收益。单元测试、对象存在、Tool 被调用或状态为 success 只证明局部事实；用户能力必须由正式入口、真实模型与持久化路径的产品 E2E 证明。

当前运行入口见[公开数据集评测](docs/evals/README.md#公开数据集评测)。代表性历史证据如下。

- 对话工作清单的当前目标组为 `15/15 delivered`，证明指定任务分布中的审阅、纠偏和完整交付，不外推所有模型或成本收益；
- 真实跨轮工作记忆目标组为 `5/5`，关闭既有事实消费后为 `0/5`；
- Tool Discovery 的 10、30、100 工具组均为 `20/20`，因此该次实验未使用按需加载。当前 MCP 支持按服务按需加载；
- 历史安全目标组从 `15/20` 提升为 `20/20`，覆盖当时的作用域和外发用例；
- 显式子智能体委托只有 `10/20 delivered`，不能声称多智能体已经稳定提升效果；
- 已撤回的后台调查正式组为 `20/20` 选择旧路径、`0/20 delivered`；当前普通 Conversation 重跑同样为 `0/20 delivered`。前者证明旧能力不应保留，后者作为独立研究质量缺口，不能被架构删除掩盖。

完整口径见[证据、指标与发布资格](docs/interview/06-evidence-and-release.md)和[历史端到端用例盘点](docs/evals/02-current-case-inventory.md)。当前版本不能仅凭局部回归宣称具备完整发布资格。

## 关键设计取舍

1. **模型负责开放语义，确定性代码负责不变量。** Policy 不猜用户目标，模型也不能授予自己权限。
2. **会话状态按需恢复。** 运行时根据当前任务和预算复用已提交的事实与文件引用。
3. **业务能力与执行资源分开。** Application Capability 拥有用户结果；Tool、MCP、Agent 和 Provider 只提供执行机制。
4. **原件与预览分开。** 预览受预算限制，需核对时按工具返回的引用读取原文。
5. **治理成本只放在真实边界。** 普通只读调用不机械创建 Command；审批、Receipt 和 durable journal 只服务真实副作用或恢复需求。
6. **外部优秀 Agent 帮助选择机制，不替本工程创造需求。** 新抽象仍需本地失败 baseline、单变量消融和真实 target。

## 当前产品与工程边界

| 领域 | 当前判断 |
| --- | --- |
| Conversation、Plan 与 Tool | 已有各自限定范围的正式证据，可以介绍机制与对应收益 |
| 应用内 Research | 一次性简报、订阅、调度和后台队列已退役。[ADR 0062](docs/adr/0062-remove-research-tools.md) |
| 子智能体委托 | 路径可达，但稳定交付和增量价值没有得到证明 |
| 后台持续调查 | 当前不提供；明确请求返回 limitation，不创建第二套业务 Aggregate 或循环 |
| 发布资格 | 需要目标代码版本、完整矩阵、真实环境归档和工作树状态一致，不能由单项测试替代 |

当前未解决问题和准入状态统一记录在[设计优化队列](docs/future/design-optimization-backlog.md)。

## 技术栈与代码结构

- 后端：Python 3.11+、FastAPI、Pydantic、PostgreSQL；
- 智能体与模型：结构化模型 Adapter、LangGraph checkpoint 依赖、MCP、A2A；
- 来源获取：网页搜索、网页正文、附件和外部 MCP；
- 前端与入口：React 19、Vite 8、TypeScript 6、CLI、飞书；
- 工程化：Docker Compose、Ruff、E2E trace archive。

主要代码入口：

| 责任 | 路径 |
| --- | --- |
| 对话运行闭环 | [`src/personal_agent/application/conversation/`](src/personal_agent/application/conversation/) |
| 组合根 | [`src/personal_agent/orchestration/`](src/personal_agent/orchestration/) |
| 业务能力 | [`src/personal_agent/application/`](src/personal_agent/application/) |
| 领域事实 | [`src/personal_agent/domain/`](src/personal_agent/domain/) |
| Tool 与治理执行 | [`src/personal_agent/tools/`](src/personal_agent/tools/)、[`src/personal_agent/governance/`](src/personal_agent/governance/) |
| Agent 委托 | [`src/personal_agent/agents/`](src/personal_agent/agents/) |
| Provider 与持久化 Adapter | [`src/personal_agent/infra/`](src/personal_agent/infra/) |
| 公开数据集评测 | [`evals/`](evals/) |

## 快速开始

完整环境变量、数据库、前端、飞书和 Docker Compose 配置分别见[环境变量](docs/env.md)与[本地开发和部署](docs/deploy.md)。最短开发路径：

```bash
uv sync
docker compose up -d postgres
# 构建前端并配置 PERSONAL_AGENT_WEB_OWNER_KEY 后
uv run personal-agent web
```

默认地址为 `http://127.0.0.1:8000/`。应用工厂为仅需 API 的客户端提供独立启动方式。Web 调用契约见[后端接口](docs/api.md#web-鉴权与登录)。

常用 CLI：

```bash
uv run personal-agent entry "什么是服务降级？请给一个例子"
```

基础检查：

```bash
uv run python scripts/check_dev_spec.py
uv run python scripts/check_layers.py
uv run ruff check --select F401,F811,F821 src scripts
```

## 文档导航

- [面试材料与能力地图](docs/interview/INDEX.md)
- [项目故事与两分钟讲稿](docs/interview/01-project-story.md)
- [请求路径走查](docs/interview/02-request-walkthroughs.md)
- [运行外壳与关键能力](docs/interview/03-capability-axes.md)
- [Memory 架构](docs/interview/04-memory-architecture.md)
- [知识与领域流程](docs/interview/05-knowledge-and-domain-workflows.md)
- [证据、指标与发布资格](docs/interview/06-evidence-and-release.md)
- [工程架构与开发入口](docs/architecture/README.md)
- [接口说明](docs/api.md)
- [文档总索引](docs/README.md)
