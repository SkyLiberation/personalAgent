# personalAgent 文档索引

personalAgent 是个人知识智能体 Runtime。用户表达目标，系统协调模型、知识、工具和执行，并按结果契约交付答案。

理解现行系统从[工程架构](architecture/README.md)开始；开发规则从[根规范](../AGENTS.md)进入。查找待验证方案看[候选索引](optimization/to_verify/README.md)，查找实际结果与证据限制看[评测盘点](evals/02-current-case-inventory.md)。

## 目录分工

| 目录 | 定位 |
| --- | --- |
| [`AGENTS.md`](AGENTS.md) | `docs/**` 的目录级文档治理入口；继承根主规范并链接中文写作与权威索引 |
| [`chinese-writing-spec.md`](chinese-writing-spec.md) | 所有工程文档和对用户回答的表达规范；拥有设计 Spec 结构、需求追溯、证据措辞和存量迁移门禁 |
| [`devSpec/`](devSpec/README.md) | 开发、设计、评测、文档和发布门禁；规范与项目 skill 统一从[根任务路由](../AGENTS.md#3-任务路由按识别信号读取细则)进入 |
| [`vsDSH/`](vsDSH/README.md) | 按日期归档 DeepSeek Harness 与本工程的模块源码对照、能力差距与验证线索 |
| [`interviewExercise/cases/`](interviewExercise/cases/README.md) | 已复验解决的面试案例和按证据范围归档的工程排查记录 |
| [`problems/longDS.md`](problems/longDS.md) | LongDS Task 2 的问题归因与原始证据入口 |
| [`problems/longds/lite-24-summary.md`](problems/longds/lite-24-summary.md) | LongDS Lite 24 题整体对比、逐题评分与运行用量 |
| [`problems/longds/nyc-restaurants.md`](problems/longds/nyc-restaurants.md) | LongDS 同题对照、最新复跑与逐轮证据 |
| [`problems/toolathlon/agent-comparison.md`](problems/toolathlon/agent-comparison.md) | 最新 Toolathlon 无 Goal、无核验配对成绩、逐题状态与阻塞 |
| [DelegationBench 审批请求问题与验证结果](problems/DelegationBench/approval-comparison.md) | personalAgent 与 DeepSeek Harness 在业务操作前请求授权的表现、逐题回执与复跑记录 |
| [`context/`](context/README.md) | 按模型任务维护上下文模式、输入顺序、反馈修复与源码检索入口；预期要求、实现及验证状态分开记录 |
| [`budge/`](budge/README.md) | 对话、模型请求与专项任务的预算速查，链接对应配置和执行契约 |
| [`architecture/`](architecture/README.md) | 现行全局架构、代码地图与横切机制的权威正文；作为后续设计和开发的框架基线 |
| [`mcpDesign/`](mcpDesign/README.md) | MCP 客户端、Server 接入及 Toolathlon 评测隔离的候选设计与验收规格 |
| `topics/` | 入口、运行系统、工具、记忆、上下文、检索与验收的详细契约，入口见下方主题表 |
| [`workflow/`](workflow/README.md) | 具体业务用例的信息流与固定执行流程 |
| [`interview/`](interview/INDEX.md) | 基于已有事实和证据的面试材料，见[材料维护规范](interview/00-material-maintenance.md) |
| `mermaid/` | 工具与记忆的依赖图；正文契约由对应专题拥有 |
| [`optimization/`](optimization/README.md) | 按问题维护过程与取舍；[待验证方案](optimization/to_verify/README.md)和[已解决问题](optimization/completed/README.md)各有索引 |
| `adr/` | 已接受决策、迁移与退出条件，以及有保留价值的候选取舍记录 |
| `evals/` | 执行结果、测量报告、评测证据与发布限制；入口见 [评测体系](evals/README.md) |
| 顶层文档 | API、部署、环境变量、提示词和主动知识能力等独立主题 |

## 文档书写原则

文档治理见[文档模块规范](AGENTS.md)，表达与设计写法见[中文写作规范](chinese-writing-spec.md)。同一事实只维护一份正文，索引提供入口；现行说明、候选方案与历史证据按各自身份阅读。

## 按主题找权威文档

| 主题 | 权威文档 |
| --- | --- |
| 当前核心架构、代码地图与横切机制 | [工程架构入口](architecture/README.md) |
| 待验证方案及剩余验收 | [候选索引](optimization/to_verify/README.md) |
| 优化推进过程与经验 | [优化索引](optimization/README.md) |
| 公开数据集评测入口与发布要求 | [评测体系](evals/README.md) |
| 模型 Provider 参数与结构化输出 | [参数配置](env.md#provider-选择与参数绑定)、[模型调用组合](architecture/cross-cutting.md#2-模型调用的实际组合) |
| 入口/传输层（Web / CLI / Feishu） | [topics/entry.md](topics/entry.md) |
| 工具声明、曝光与执行结果 | [topics/tools.md](topics/tools.md) |
| 策略观测、审计与横切机制 | [观测与治理](topics/observability-governance.md)、[横切装配](architecture/cross-cutting.md) |
| Context 收集、过滤与物化 | [topics/context-engineering.md](topics/context-engineering.md) |
| Retrieval 与证据推理 | [topics/retrieval-reasoning.md](topics/retrieval-reasoning.md) |
| Verification 与 Completion | [核验与交付](topics/verification-and-completion.md) |
| Conversation 动作、Final 与运行时重试 | [运行系统](topics/runtime.md) |
| Observation 卸载、原文重读与引用 | [工具](topics/tools.md)、[Context](topics/context-engineering.md) |

各专题链接相关 ADR，历史决定从正文追溯；能力结果与发布资格由评测文档拥有。

## 业务与委派链路

| 阅读目标 | 文档 |
| --- | --- |
| 按业务场景理解工具可见性、批次执行、计划审阅与恢复 | [Agent 工具场景与处理](business/tool.md) |
| 从页面进度追到模型请求、工具结果、用量和远端遥测 | [DeepSeek Harness 观测场景与处理](business/observation.md) |
| 理解一次模型请求如何选路由、携带历史与附件，以及何时重试或压缩 | [DeepSeek Harness 模型调用场景与处理](business/llm.md) |
| 判断中途补充、后续任务和后台通知分别在哪个步骤生效 | [DeepSeek Harness 循环推进与停止](business/agent-loop.md) |
| 区分页面重连、只读回放、崩溃续做与历史分叉 | [DeepSeek Harness 会话与恢复](business/session.md) |
| 判断长任务中哪些原文仍对模型可见，何时剪枝、摘要或省略图片 | [DeepSeek Harness 上下文与压缩](business/context.md) |
| 定位长任务为什么漏了交付项，判断目标续行、计划审阅和待办提醒各管哪一段 | [DeepSeek Harness 目标、计划与待办](business/goal-plan-todo.md) |
| 委派调查、追问同一个子 Agent，并核对结论何时到达父会话 | [DeepSeek Harness 子 Agent 协作](business/subagent.md) |
| 启动后台测试、查看未读输出，分清等待超时、请求停止和作业结算 | [DeepSeek Harness 后台作业](business/jobs.md) |
| 判断何时必须等用户，怎样接回迟到的回答，哪次决定能授权具体操作 | [DeepSeek Harness 用户交互](business/interaction.md) |
| 解释 LongDS 为什么能写临时文件、改不了题目，核对一次批准的生效范围 | [DeepSeek Harness 沙箱](business/sandbox.md) |
| 查明同名技能选了哪份、模型何时读到正文、目录变化何时生效 | [DeepSeek Harness 技能](business/skills.md) |
| 从宿主配置和会话 preset 定位工具差异，判断命令在哪个环境执行 | [DeepSeek Harness 运行时](business/runtime.md) |
| 选择定时任务的目标会话，核对停机补发、投递回执和实际执行结果 | [DeepSeek Harness 定时任务](business/schedule.md) |
| 区分交付文件与本轮改动，判断重开会话后还能查看哪些内容 | [DeepSeek Harness 文件交付与改动审阅](business/deliverables.md) |
| 应用内知识管理退役 | [ADR 0061](adr/0061-remove-local-knowledge-management.md) |
| 应用内 Research 退役 | [ADR 0062](adr/0062-remove-research-tools.md) |
| 按模型步骤查看工具调用 | [ADR 0063](adr/0063-conversation-step-tool-observability.md) |
| 可继续的子会话与后台结果 | [ADR 0064](adr/0064-continuable-agents-and-background-results.md) |
| 模型尝试、工具重试与可回放运行指标 | [ADR 0065](adr/0065-conversation-runtime-metrics.md) |
| 会话补充、后续任务排队与被动上下文 | [ADR 0067](adr/0067-web-session-input-inbox.md) |
| 会话观察、断线续读与步骤修订 | [ADR 0068](adr/0068-web-session-observation.md) |
| 按原任务查看交付与按调用追溯历史替换 | [ADR 0069](adr/0069-task-outcome-evidence.md) |
| 共享会话消息、冻结调用来源与指标审计样本 | [ADR 0070](adr/0070-observation-read-model.md) |
| 会话运行活动、批准边界和并行回执交接 | [ADR 0071](adr/0071-session-activity.md) |
| 会话选模、步骤绑定及重试再准备 | [ADR 0072](adr/0072-session-model-selection.md) |
| 会话沙箱、工作区文件与进程隔离 | [ADR 0076](adr/0076-session-workspace-sandbox.md) |
| Conversation 委派外部 GPT Researcher | [workflow/gpt-researcher-a2a-workflow.md](workflow/gpt-researcher-a2a-workflow.md) |

## 运维与参考

| 主题 | 文档 |
| --- | --- |
| HTTP API | [api.md](api.md) |
| 部署 | [deploy.md](deploy.md) |
| 环境变量 | [env.md](env.md) |
| LLM 提示词职责与源码入口 | [llm-prompts.md](llm-prompts.md) |
| 评测分层、E2E 与发布证据 | [evals/README.md](evals/README.md) |
| 公开数据集适配、评分与归档 | [评测模块规范](devSpec/evaluation.md) |
| 外部机制参考规则 | [外部机制参考细则](devSpec/external-reference.md) |
