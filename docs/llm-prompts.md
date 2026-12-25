# LLM Prompt 与决策边界

单个工具的描述、字段和反馈由工具所属模块维护。多个工具的协作规则由插件按可见操作贡献区块。业务服务直接定义自己的反馈，跨消费者复用业务方导出的常量或函数。只有需要版本追踪的模型内容使用[具名版本值](../src/personal_agent/kernel/contracts/prompt.py)。[系统提示插件](../src/personal_agent/plugins/core/system_prompt/assembly.py)负责组装，业务代码无需注入提示目录。

## 当前模板与消费者

| 用途 | 模板与调用位置 |
| --- | --- |
| 主模型选择工具或直接回答 | [主指令](../src/personal_agent/plugins/core/system_prompt/instructions.py)经系统插件组装后由[步骤请求构造器](../src/personal_agent/plugins/core/agent_loop/decision_request.py)读取。当步可见的工具、历史及任务材料进入同一请求。 |
| 计划审阅与任务清单 | [Plan Mode](../src/personal_agent/application/conversation/plan_mode_tools.py) 提供送审指引，[Todo](../src/personal_agent/application/conversation/todo_tools.py) 提供清单工具说明和进度回执。 |
| 历史压缩 | [HistoryCompactor](../src/personal_agent/application/conversation/history_compaction.py) 使用本模块的压缩指令生成工作摘要。哪些交互进入摘要由[上下文管理](context/context-management.md)说明。 |
| 工具声明 | [搜索](../src/personal_agent/tools/web_search.py)和[网页读取](../src/personal_agent/tools/web_read.py)分别说明搜索和正文读取，[Bash](../src/personal_agent/plugins/execution/bash.py)说明命令、工作区和执行结果。 |
| 共享反馈 | [历史摘要和拒绝摘录](../src/personal_agent/application/conversation/history_text.py)、[执行限制](../src/personal_agent/application/conversation/execution_profile.py)、[MCP 写入结果未知](../src/personal_agent/application/conversation/mcp_records.py)由对应业务模块提供。 |
| 结构化输出修复 | [协议适配器](../src/personal_agent/plugins/llm/llm/infra/chat_protocol.py)按输出方式选择[修复指令](../src/personal_agent/plugins/llm/llm/infra/instructions.py)。 |

系统消息的区块和来源见 [System Prompt 组成](context/systemPrompt.md)，实发请求的材料与顺序见[模型上下文索引](context/README.md)。

## 答复提交与领域交付

普通答复直接提交 Markdown。限制或失败由模型单独调用 `control_report_turn_status` 报告。需要用户补充时，具备应答通道的会话登记问题并在收到回答后接续原轮。获授权的检索实验另按其执行与冻结记录检查交付。[答复契约](adr/0055-unified-conversation-answer.md) · [会话用户交互](adr/0077-conversation-user-interactions.md) · [检索实验完成](adr/0037-experiment-submission-first-delivery.md)

## 修改与验收

Prompt 的版本、typed 输出、实际消费者和变更门禁由 [COD](devSpec/code-structure.md#6-生产-prompt-是版本化代码契约)拥有。模板、结构解析与静态检查只证明相应边界；语义效果按 [EVD](devSpec/change-evidence.md)选择真实失败输入的 Offline Eval 与受影响 E2E，历史 `tests/` 只读保留。
