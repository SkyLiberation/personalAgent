# LLM Prompt 与决策边界

Prompt Registry 拥有可复用的版本化模板；业务事实、权限、执行结果和完成结论由各自责任主体拥有。模板与版本的唯一源码是 [kernel/prompt_templates/](../src/personal_agent/kernel/prompt_templates)，调用方通过 [kernel/prompts.py](../src/personal_agent/kernel/prompts.py)读取 `PromptSpec`。本文按职责提供阅读入口，不复制版本清单或模板正文。

## 当前模板与消费者

| 用途 | 模板与调用位置 |
| --- | --- |
| 主模型选择工具或直接回答 | `conversation.action` 由[步骤请求构造器](../src/personal_agent/plugins/core/agent_loop/decision_request.py)读取。当步可见的工具、历史及任务材料进入同一请求。 |
| 计划审阅与任务清单 | [Plan Mode](../src/personal_agent/kernel/prompt_templates/plan_mode.py) 提供送审指引，[Todo](../src/personal_agent/kernel/prompt_templates/todo.py) 提供清单工具说明和进度回执。 |
| 历史压缩 | [HistoryCompactor](../src/personal_agent/application/conversation/history_compaction.py) 使用 `conversation.history_compaction.direct` 生成工作摘要。哪些交互进入摘要由[上下文管理](context/context-management.md)说明。 |
| 工具声明 | [网页工具](../src/personal_agent/kernel/prompt_templates/web_search.py)分别说明搜索和正文读取，[Bash](../src/personal_agent/kernel/prompt_templates/bash_execution.py)说明命令、工作区和执行结果。 |
| 结构化输出修复 | [结构化模型适配器](../src/personal_agent/plugins/llm/llm/infra/sdk.py)根据请求承载选择 JSON 修复或原生工具参数修复提示。 |

系统消息的区块和来源见 [System Prompt 组成](context/systemPrompt.md)，实发请求的材料与顺序见[模型上下文索引](context/README.md)。

## 答复提交与领域交付

普通答复直接提交 Markdown。限制或失败由模型单独调用 `control_report_turn_status` 报告。需要用户补充时，具备应答通道的会话登记问题并在收到回答后接续原轮。获授权的检索实验另按其执行与冻结记录检查交付。[答复契约](adr/0055-unified-conversation-answer.md) · [会话用户交互](adr/0077-conversation-user-interactions.md) · [检索实验完成](adr/0037-experiment-submission-first-delivery.md)

## 修改与验收

Prompt 的版本、typed 输出、实际消费者和变更门禁由 [Prompt 模块规范](../src/personal_agent/kernel/prompt_templates/AGENTS.md)与 [COD](devSpec/code-structure.md#6-生产-prompt-是版本化代码契约)拥有。模板、结构解析与静态检查只证明相应边界；语义效果按 [EVD](devSpec/change-evidence.md)选择真实失败输入的 Offline Eval 与受影响 E2E，历史 `tests/` 只读保留。
