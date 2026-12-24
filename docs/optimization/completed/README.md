# 已解决问题与固化方案

本目录按具体问题保存已成立的方案、证据范围和失败尝试摘要。完成文档不保存中间流水，也不表示相关产品的全部门禁已经通过。规则由 [optimization 索引](../README.md#已解决问题的固化规则)唯一维护。

| 已解决的问题 | 固化记录 |
| --- | --- |
| 委派提供方重复选择和非默认预设漏报 | [按插件服务装配与盘点](plugin-services.md) |
| 如何让运行策略独立组合并按作用域重建会话 | [运行事件协作](event-runtime.md) |
| 如何区分运行阶段、能力返回和会话结算 | [三个事件域](event-domains.md) |
| 评测如何按序读取工具与轮次事件，如何组合和释放扩展 | [会话事件读取与扩展组合](session-events.md) |
| 提问、审阅计划、批准单次操作各自如何接回原调用 | [会话用户交互](conversation-user-interactions.md) |
| 文件、进程与审批清单需要统一目录授权，父子会话的独立操作争用同一把锁 | [会话沙箱、文件访问与 Bash 执行](session-sandbox-policy.md) |
| 技能目录、加载正文与资源解析的职责重叠 | [技能加载重构](skill-loading-refactor.md) |
| 同一份工作清单同时承担用户审阅、进度展示和交付结算 | [规划审阅与任务进度分离](plan-mode-and-todo.md) |
| 六处会话写入口分别处理事务内追加与提交后通知 | [会话事件追加事务](session-append.md) |
| 套餐耗尽被当作临时限流，模型等待与窗口恢复缺少明确交接 | [模型请求失败后的重试、结束与上下文恢复](model-request-recovery.md) |
| 模型持续输出仍因累计时长被中断 | [流式模型等待超时](model-stream-idle.md) |
| 用户在工具运行或模型重试时切换模型，下一步需要采用新选择 | [会话模型选择与步骤绑定](session-model-selection.md) |
| 主模型已派发、并行工具正在处理时，页面直到步骤完成才更新 | [运行中的会话活动](session-activity.md) |
| 任务页漏显示进度，步骤诊断猜测回执归属，旧评分掩盖证据缺失 | [会话观察读模型](observation-read-model.md) |
| 跨用户轮次只保留工具观察，调用关系丢失且逐行引用包装过重 | [跨轮工具历史与单份引用展示](conversation-tool-history.md) |
| MiMo 将对象联合的引用参数返回为 JSON 字符串 | [对象参数的有限引用展开](tool-schema-reference-projection.md) |
| 工程提示混用括号分区、Markdown 及硬编码动态标题 | [工程提示的 Markdown 表达](prompt-markdown-presentation.md) |
| 英文模板与元数据覆盖遗漏了动态工具、参数校验及修复反馈 | [英文工程提示与动态反馈](english-owned-feedback.md) |
| Provider 参数集中后仍需修改公共品牌分支，缺少独立扩展入口 | [独立策略、配置工厂与 SDK 注入](model-provider-extensibility.md) |
| DeepSeek 思考模式拒绝强制工具选择，内部动作义务仍须保持 | [Provider 编码与严格动作解码](deepseek-thinking-action-choice.md) |
| 可读性优先级与 Code Agent 局部阅读边界未明确，模型响应解析与调用装配混装 | [可读性优先与功能模块化](code-readability-modularity.md) |
| Runtime 的装配职责与业务协调边界不清 | [装配边界与工程取舍](runtime-composition-boundary.md) |
| 延迟工作授权、子会话额度与工具可见性规则以闭包写在 `AgentRuntime` 构造过程 | [装配层业务规则归位](runtime-business-rules-ownership.md) |
| 观察者与决策准备分别推导步骤，主循环混合执行和交付 | [会话事件与执行边界](conversation-lifecycle.md) |
| 模型请求、动作声明与 Prompt 构造与主循环同处一个类 | [主循环决策请求构造抽取](conversation-decision-request-extraction.md) |
| 无消费者的模型 token 流链路增加维护成本 | [旧模型流退役](model-streaming-retirement.md) |
| 能力解析器及其协作者没有消费者，代码地图仍列为阅读入口 | [无消费者能力解析器清理](capability-resolver-cleanup.md) |
| 固定流程与执行回放管理接口没有消费者，支撑模块只被它们使用 | [Procedure 与执行回放管理接口删除](procedure-replay-admin-removal.md) |
| 目录拒绝抢先绕过反馈、非法 JSON 没有进入已有一次纠正 | [Conversation 动作协议恢复](conversation-action-protocol-recovery.md) |
| 未声明动作拒绝丢失已知具体名称，且补齐名称须保持原停止额度 | [未知动作名称反馈保真](unknown-action-name-feedback.md) |
| 单条参数错误连带阻断已声明且独立的只读工具 | [只读工具逐调用处置](readonly-tool-batch-decoding.md) |
| 工具步骤与派发分离、网关超时重叠，以及 MCP 目录和写恢复 | [工具步骤绑定、调度和 MCP 恢复](tool-binding-and-mcp-runtime.md) |
| 单步工具诊断需要跨记录关联调用、尝试、回执和下一请求 | [按模型步骤查看工具调用](conversation-step-tool-observability.md) |
| 模型无法统一定位重试、迟到费用及工具的逐次执行时间，三个读取入口分别计算用量 | [模型与工具的运行指标](conversation-runtime-metrics.md) |
| 搜索返回结果时丢失实际查询参数，查询与来源证据混用 | [搜索执行参数的保真交接](query-execution-handoff.md) |
| 修复耗尽后的外层重试漏掉失败响应用量 | [完整重试用量](model-retry-usage.md) |
| Windows 上模型响应归档路径过长导致对话失败 | [模型原件归档路径压缩](model-archive-path.md) |

本目录之外的 optimization 文档只保留完成文档的引用，不继续跟踪成功问题。

待验证的问题见[候选索引](../to_verify/README.md)。
