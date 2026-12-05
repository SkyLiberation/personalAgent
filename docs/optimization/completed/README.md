# 已解决问题与固化方案

本目录按具体问题保存已成立的方案、证据范围和失败尝试摘要。完成文档不保存中间流水，也不表示相关产品的全部门禁已经通过。规则由 [optimization 索引](../README.md#已解决问题的固化规则)唯一维护。

| 已解决的问题 | 固化记录 |
| --- | --- |
| 用户在工具运行或模型重试时切换模型，下一步需要采用新选择 | [会话模型选择与步骤绑定](session-model-selection.md) |
| 主模型已派发、并行工具正在处理时，页面直到步骤完成才更新 | [运行中的会话活动](session-activity.md) |
| 任务页漏显示进度，步骤诊断猜测回执归属，旧评分掩盖证据缺失 | [会话观察读模型](observation-read-model.md) |
| 执行目标重复分成三个语义字段，并另存已有材料和成果编号 | [执行目标工具的单一正文契约](conversation-goal-contract.md) |
| 跨用户轮次只保留工具观察，调用关系丢失且逐行引用包装过重 | [跨轮工具历史与单份引用展示](conversation-tool-history.md) |
| 工作清单变化使首条 System Prompt 失去可复用前缀 | [计划工具历史与压缩接续](working-plan-context.md) |
| 完整验收标准被任意长度上限拒绝 | [验收标准的完整字符串承载](intent-criterion-length.md) |
| MiMo 将对象联合的引用参数返回为 JSON 字符串 | [对象参数的有限引用展开](tool-schema-reference-projection.md) |
| 工程提示混用括号分区、Markdown 及硬编码动态标题 | [工程提示的 Markdown 表达](prompt-markdown-presentation.md) |
| 英文模板与元数据覆盖遗漏了动态工具、参数校验及修复反馈 | [英文工程提示与动态反馈](english-owned-feedback.md) |
| Provider 参数集中后仍需修改公共品牌分支，缺少独立扩展入口 | [独立策略、配置工厂与 SDK 注入](model-provider-extensibility.md) |
| 多 Provider 参数规则重复、独立模型绑定错误继承 | [配置驱动的模型 Provider 适配](model-provider-configuration.md) |
| DeepSeek 思考模式拒绝强制工具选择，内部动作义务仍须保持 | [Provider 编码与严格动作解码](deepseek-thinking-action-choice.md) |
| Coverage 引用存在性在结构恢复后才检查，非法坐标触发入口 422 | [同一 typed 校验与有界引用恢复](coverage-reference-recovery.md) |
| 来源模型借用未绑定原文支撑引用，或误判已返回证据缺失 | [统一核验的证据边界与历史取舍](source-proof-boundary-isolation.md#统一核验的局部问题关闭) |
| 来源支持把未排除的相邻关系当必要疑点，或把全部返回资料代替本条引用 | [证据用途与必要澄清](source-evidence-purpose.md) |
| 来源核验混淆引用子集、返回全集与稿件限定范围 | [引用支持与实际返回范围](source-cited-returned-scope.md) |
| 来源反馈扩大性质或字段身份，类别正确却说明失真 | [来源核验的直接分类与反馈忠实性](source-feedback-classification.md) |
| 可读性优先级与 Code Agent 局部阅读边界未明确，模型响应解析与调用装配混装 | [可读性优先与功能模块化](code-readability-modularity.md) |
| Runtime 的装配职责与业务协调边界不清 | [装配边界与工程取舍](runtime-composition-boundary.md) |
| 延迟工作授权、子会话额度与工具可见性规则以闭包写在 `AgentRuntime` 构造过程 | [装配层业务规则归位](runtime-business-rules-ownership.md) |
| 模型请求、动作声明与 Prompt 构造与主循环同处一个类 | [主循环决策请求构造抽取](conversation-decision-request-extraction.md) |
| 无消费者的模型 token 流链路增加维护成本 | [旧模型流退役](model-streaming-retirement.md) |
| 能力解析器及其协作者没有消费者，代码地图仍列为阅读入口 | [无消费者能力解析器清理](capability-resolver-cleanup.md) |
| 固定流程与执行回放管理接口没有消费者，支撑模块只被它们使用 | [Procedure 与执行回放管理接口删除](procedure-replay-admin-removal.md) |
| 无研究稿时选证 Schema 允许无效 `answered` 身份 | [按实际状态呈现选证契约](research-selection-state-contract.md) |
| 目录拒绝抢先绕过反馈、非法 JSON 没有进入已有一次纠正 | [Conversation 动作协议恢复](conversation-action-protocol-recovery.md) |
| 未声明动作拒绝丢失已知具体名称，且补齐名称须保持原停止额度 | [未知动作名称反馈保真](unknown-action-name-feedback.md) |
| 单条参数错误连带阻断已声明且独立的只读工具 | [只读工具逐调用处置](readonly-tool-batch-decoding.md) |
| 工具步骤与派发分离、网关超时重叠，以及 MCP 目录和写恢复 | [工具步骤绑定、调度和 MCP 恢复](tool-binding-and-mcp-runtime.md) |
| 单步工具诊断需要跨记录关联调用、尝试、回执和下一请求 | [按模型步骤查看工具调用](conversation-step-tool-observability.md) |
| 模型无法统一定位重试、迟到费用及工具的逐次执行时间，三个读取入口分别计算用量 | [模型与工具的运行指标](conversation-runtime-metrics.md) |
| 被拒稿只有正文、缺少逐段引用关系 | [完整基稿交接](complete-rejected-draft-handoff.md) |
| 搜索返回结果时丢失实际查询参数，查询与来源证据混用 | [搜索执行参数的保真交接](query-execution-handoff.md) |
| 验收项重抄漏标点或同义改写导致最终回执被拒 | [最终验收项引用恢复](final-criterion-transcription.md) |
| 模型引句转录差异导致整份核验反馈丢失 | [核验意见绑定当前调用](verifier-finding-binding.md) |
| 同一稿件含多个错误，能否通过逐轮核验和修订处理 | [多错误的渐进核验与修订](multi-error-verification-revision.md) |
| 模型重抄旧正文导致修订目标定位失败 | [Runtime 正文片段寻址](claim-fragment-addressing.md) |
| 研究参数范围未进入实际生产 Schema | [当前可见参数范围](claim-argument-scope.md) |
| 修复耗尽后的外层重试漏掉失败响应用量 | [完整重试用量](model-retry-usage.md) |
| 研究编辑拒绝未返回实际未选证据坐标 | [研究引用准入的确定性坐标反馈](research-admission-coordinate-feedback.md) |
| 正文修订与新增引用无法同次提交 | [正文与新增引用的一次修订](claim-atomic-evidence-revision.md) |
| 正文修订要求重新选择全部已有引用 | [局部修订的引用继承](claim-retained-references.md) |
| 来源核验输入未变却随集合版本重复核验 | [按实际输入复用来源报告](claim-source-review-reuse.md) |
| 独立评分扩大必答项、误读范围或缺少实际引用页面与版本 | [评分目标映射、依据归属及参考资格](research-grader-qualification.md) |
| 研究独立评分器在开启思考时耗尽短输出额度 | [评分输出预算](research-grader-output-budget.md) |
| 历史回答缺少当时已通过目标，核验交互整轮打包且通过报告重复展开 | [回答绑定当时目标与核验历史逐条呈现](verification-context-goal-binding.md) |
| Runtime 拒绝反馈使用内部工具名、错误调用身份或过期修复条件 | [拦截反馈按当前声明给出修复](runtime-feedback-repair.md) |
| Windows 上模型响应归档路径过长导致对话失败 | [模型原件归档路径压缩](model-archive-path.md) |

本目录之外的 optimization 文档只保留完成文档的引用，不继续跟踪成功问题。

待验证的方案见[候选索引](../to_verify/README.md)，当前推进入口见[问题总览](../conversation-source-support.md)。
