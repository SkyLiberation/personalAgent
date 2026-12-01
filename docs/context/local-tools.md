# 本地工具的描述、Schema 与可见性

本文汇总当前源码可注册的本地工具，包括按配置目录发现的企业 Markdown 检索工具。下文的用途是工具描述的中文摘要，参数表记录输入 Schema 的字段、默认值和关键约束。实际部署的注册结果可从 `GET /api/capabilities/inventory` 查看，其中 `local_tools` 保留 `description` 和完整 `input_schema`。Conversation 直接声明的本地动作见第 5 节，远端发现的 MCP 工具见独立契约。[工具注册](../../src/personal_agent/orchestration/runtime.py) · [能力清单](../../src/personal_agent/orchestration/capability_inventory.py) · [MCP 契约](../mcpDesign/README.md)

## 1. 工具在什么场景可见

| 场景 | 可见范围 |
| --- | --- |
| 普通对话 | 注册表从 `public_agent` 工具中按认证主体和入口平台筛选，排除策略拒绝或需要升级授权的工具。Conversation 再按任务阶段、资源、部署绑定及已发生的结果收窄工具声明。需要确认的动作仍受对应执行门禁约束。 |
| Web 工具清单和直接执行 | `GET /api/tools` 列出默认暴露的 `public_agent`、`scoped_agent` 和 `admin` 工具的名称、描述和曝光级别。直接执行走自己的身份、作用域与网关策略。 |
| 专用入口 | `scoped_agent` 工具供有明确授权的专用入口使用，`admin` 工具由管理入口治理。本页盘点的注册工具中没有 `admin` 条目。 |
| 内部工作流 | `workflow_activity` 工具由 Runtime 的固定流程调用，例如稿件核验。能力清单可以列出这些定义。 |

本地注册名通常投影为模型的 `tool_...` 调用名，文稿写入按操作拆成两个声明。服务方适配器将描述和参数约束分别放入 `tools[].function.description` 和 `tools[].function.parameters`。核对具体一轮时，使用该轮实际请求中的工具名、字段和枚举值。[曝光与策略筛选](../../src/personal_agent/governance/registry.py) · [出站声明](../../src/personal_agent/infra/structured_model.py) · [直接执行 API](../api.md#post-apitoolsnameexecute)

| 对话条件 | 对工具声明的影响 |
| --- | --- |
| 当前有获准读取的原件 | 文件读取与搜索接收材料或回执提供的 `file_path`。历史恢复快照继续受自身读取边界约束。 |
| 已获准执行 Bash 或检索实验 | 两者分别依赖已装配服务和当前运行的授权绑定。`bash` 检查执行预算。绑定了 MCP 工作区的部署在工具说明给出可写目录和只读输入根。独立分析任务在 `/tmp` 保存工作文件，附件和任务资料按授权只读挂载，Bash 的运行原件随回执路径读取。 |
| 启用内联任务理解且本轮目标待维护 | 主请求保留增量维护、已有目标的只读查询、澄清及受限结束动作。目标提交后按执行控制开放业务工具。 |
| 提交回答 | 当前 Goal、Plan 和执行状态允许交付时，模型直接输出完整 Markdown 正文。成功读取网页后仍用相同入口。 |

部署还决定网络和核验工具是否注册。网页读取依赖网页抓取服务，网页搜索依赖可用搜索配置，内部核验工具依赖结构化模型客户端。[Conversation 投影](../../src/personal_agent/application/conversation/service.py) · [目标动作声明](../../src/personal_agent/application/conversation/model_actions.py)

### Conversation 工具组配置

`PERSONAL_AGENT_CONVERSATION_TOOLS` 接受 JSON，例如 `{"enabled_groups":["bash","files_and_artifacts","conversation_control"]}`。未配置时沿用已装配的默认能力。显式配置必须包含 `conversation_control`，因为首次业务动作之前需要维护目标。其余组独立选择。配置随 Web 进程启动固定，主循环从按权限筛选的能力中取选定组，再按当前阶段和预算生成声明。轮次注册时绑定工具组，恢复时核对该绑定，防止部署收窄后继续沿用旧工具声明的未决请求。历史记录按当时的默认组解释。[DeepSeek Harness 标准预设](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/bundle/web-app/presets/standard.patch.yml#L20-L54)

| 配置组 | Conversation 能力 |
| --- | --- |
| `bash` | 已获准的隔离 Bash |
| `files_and_artifacts` | 文件读取、搜索、创建和编辑，实际读写范围由原件权限及工作区授权决定 |
| `conversation_control` | 目标读写、工作清单、澄清及受限状态 |
| `network`、`workspace_changes`、`retrieval_experiment` | 网页、受确认的工作区变更及授权检索实验 |
| `skills` | 已安装技能的发现和加载 |
| `extensions`、`delegation` | MCP 等额外注册工具、子 Agent |

LongDS Task 3 第 34 轮第 6 步的原始请求声明了仍使用 `resource_id` 的附件检查工具。文本访问统一走 `tool_read_file` 和 `tool_grep_file` 的 `file_path` 契约。退役附件检查工具时同步清理其注册、预览处理和模型提示。其专用图片问答和音频转写入口随工具退役。独立的文件上传仍通过 Artifact 入口。复用该步已封存的 Journal 回放正式请求，LongDS 的工具声明由 10 项变为 9 项，保留声明完全一致。正式 Web 的工具清单已移除该项，直接调用返回工具不存在。[原工具组回放](../../.tmp/longds-tool-profile-20261120/report.json) · [退役验证](../../.tmp/inspect-artifact-retirement-20261121/report.json)

## 2. 对话可用的注册工具

本节工具声明为 `public_agent`。参数表中的数字范围包含两端。资源引用对象 `ResourceRef` 包含必填的 `resource_id`（资源 ID）、`resource_type`（资源类型）和 `owner`（含 `tenant_id`、`user_id` 的所有者），可选 `revision` 表示版本，默认 1。涉及用户归属的操作仍由执行入口校验身份和权限。[资源引用类型](../../src/personal_agent/kernel/contracts/resource.py)

### 2.1 网络、文件与执行

| 工具 | 用途 | 必填参数 | 可选参数 |
| --- | --- | --- | --- |
| `web_search` | 按问题发现公网来源，返回标题、URL 和发现摘要。 | `query`（字符串，1–400 字符），搜索问题或关键词。 | `limit`（整数，1–10，默认 5），最大结果数。 |
| `web_read` | 读取指定网页的提取正文，供当前任务取证。 | `url`（字符串，至少 8 字符），单个 HTTP 或 HTTPS URL。 | — |
| `write_artifact` | 创建或编辑本任务文稿，返回新快照。 | `request`（对象），以 `operation` 区分创建和编辑，字段见下文。 | — |
| `bash` | 在 Linux 本机沙箱中逐次执行命令，返回 stdout、stderr 和退出状态。默认在只读 `/workspace`，用 `ls` 或 `find` 查看 `attachments/` 及会话文件。 | `command`（字符串，最多 128 KiB），`description`（用途说明）。 | `workdir`（相对工作区目录，默认 `.`）。任务工作区许可保留 `/tmp` 中的任务文件，普通调用使用独立临时目录。 |
| `retrieval_experiment` | 在获准部署中运行开发实验、冻结结果或执行最终评测。 | `action`（对象），以 `operation` 区分操作，字段见下文。 | — |

`write_artifact.request` 的 `operation=create` 分支要求 `filename`、`content_type`（`text/x-python`、`application/json` 或 `text/markdown`）、`content`。 `operation=edit` 使用 `tool_edit` 的四个字段，路径限当前可写草稿。Artifact 校验 UTF-8 字节上限并返回新引用。[写入参数](../../src/personal_agent/application/conversation/tool_requests.py) · [文稿校验](../../src/personal_agent/application/artifacts/models.py)

| `retrieval_experiment.action.operation` | 对应字段 |
| --- | --- |
| `run_development` | `request` 对象必填。其 `method` 为 `bm25`、`dense`、`rrf` 或 `candidate`，`retrieve_k` 为整数 100–1,000。后两种方法要求 `input_result_refs`（至少两条实际结果引用）。`candidate` 还要求 `program_ref`（本任务已保存的程序），可带 `config_ref`（配置引用，默认 `null`）。 |
| `freeze` | `selected_result_ref` 必填，指向要冻结的实际实验结果。 |
| `evaluate_final` | `frozen_ref` 必填，指向已冻结的方案。 |

[网页搜索](../../src/personal_agent/tools/web_search.py) · [网页读取](../../src/personal_agent/tools/web_read.py) · [Bash 参数](../../src/personal_agent/application/bash_execution/models.py) · [检索实验参数](../../src/personal_agent/application/retrieval_experiment/models.py)

## 3. 专用入口工具

本节工具声明为 `scoped_agent`。表中的 `user_id` 是归属参数，认证主体与作用域仍来自调用入口。

| 工具 | 用途 | 必填参数 | 可选参数 |
| --- | --- | --- | --- |
| `enterprise_knowledge_search` | 汇总经批准的企业知识来源，返回统一证据。 | `query`（非空字符串），检索问题。 | `limit`（整数，1–20，默认 5），最大条数。 `user_id`（字符串，默认 `"default"`），兼容归属字段，执行取认证主体。 `run_id`（字符串或 `null`，默认 `null`），传给来源的运行标识。 |
| `enterprise.raw_wiki_<目录名>` | 搜索已配置且存在的目录中的 Markdown。每个目录派生一个工具名。 | `query`（非空字符串），检索问题。 | `limit`（整数，1–20，默认 5），最大条数。 `user_id`（字符串，默认 `"default"`）和 `run_id`（字符串或 `null`，默认 `null`）保留在参数契约中，文件检索不消费二者。 |

[企业知识](../../src/personal_agent/tools/enterprise_knowledge.py) · [本地 Markdown 检索](../../src/personal_agent/tools/raw_wiki.py)

## 4. 内部工作流工具

| 工具 | 用途 | 必填参数 | 可选参数 |
| --- | --- | --- | --- |
| `verify_interaction_draft` | 用 Runtime 提供的成功标准与证据核验稿件，返回语义核验回执。 | `draft`（非空字符串），待验稿。 `success_criteria`（至少一项的字符串数组），成功标准。 | `cited_units`（对象数组，默认空）关联稿件片段和证据。 `source_reading_state`（对象数组，默认空）记录来源和已读范围。 `task_context`（对象或 `null`，默认 `null`）绑定目标定义或回答核验输入。 |

`cited_units` 的每项包含 `draft`（该片段的文本），可带 `execution_evidence`（证据 ID、文本和来源）。`source_reading_state` 的每项包含资源引用、来源 URL、已返回段数、总段数和全文已读状态。完整核验结构及不同职责的输入见源码和核验文档。[核验参数](../../src/personal_agent/tools/interaction_verifier.py) · [目标核验](goal-verifier.md) · [目标遵循核验](goal-compliance-verifier.md)

## 5. Conversation 直接声明的本地动作

这些名称出现在适用的模型请求中。它们由 Conversation 组装或从内部写入能力投影。以下字段按模型实际填写的形状记录。

| 模型调用名 | 用途与可见性 | 参数 Schema 摘要 |
| --- | --- | --- |
| `tool_create_artifact` | 普通文稿写入阶段创建新草稿。 | 必填 `filename`（文件名）、`content_type`（三种类型见第 2.1 节）、`content`（正文），均为字符串。 |
| `tool_edit` | 精确替换可编辑草稿或已授权任务容器的 `/tmp` 中的现有文件。任务文件须先用 `tool_read_file` 读取。 | 必填 `file_path`、`old_string`、`new_string`。可选 `replace_all`，默认 `false` 并要求原文恰好匹配一次。匹配时统一换行，写回恢复文件的换行风格。 |
| `tool_read_file` | 按已提供的路径读取文本文件，也可读取获准的 `/tmp` 文件并记录供编辑使用的版本。 | 必填 `file_path`。可选 `start_line`（起始行，默认 1）、`start_column`（长行续读起始列，默认 1）和 `limit`（最大行数，整数 1–2,000，默认 200）。 |
| `tool_grep_file` | 已装配搜索时，按路径在当前可用文本文件中定位命中。 | 必填 `file_path`（材料或回执中的完整路径）与 `keyword`（1–400 字符的关键词或正则）。可选 `regex`（布尔，默认 `false`）和 `result_offset`（从回执取得的分页偏移，非负整数，默认 0）。 |
| `tool_prepare_workspace_changes` | 当前 Web 会话绑定获准工作区时，提交有序变更清单供一次确认。 | 必填 `changes`（1–64 项）。每项用 `kind` 区分 `create_directory`（含 `path`）和 `move_file`（含 `source`、`destination`）。路径为授权工作区内的规范 POSIX 绝对路径。 |
| `submit_goal_patch` | 每个用户轮次开始、目标尚待维护时单独提交。收到接受回执后执行业务动作或交付普通答复。执行中发现目标理解错误时可修订。 | 必填 `base_version` 和 `changes`。首个补丁可用 `task` 选择 `continue`、`start`、`side_question`、`resume`，显式选择提交逐字用户引文，恢复附候选任务 ID。`continue` 和 `resume` 可引用所选任务的历史，其余任务关系引用本轮。省略时沿用当前任务，无当前任务时新开。版本取选中的任务，空目标填 0。条目操作与执行控制见[目标维护契约](../optimization/to_verify/analysis-goal-maintenance.md#当前改造版本化目标条目和增量提交)。 |
| `read_current_goal` | 已有目标时查询版本及本轮有效条目，可与其他非独占动作同批。 | 空对象 `{}`。读取保持目标状态和本轮维护前提，回执正文为紧凑 JSON。 |
| `control_working_plan` | 读取或维护工作清单。用于复杂、跨阶段、跨轮任务，或用户要求展示计划时。 | 空参数读取。首次创建传 `goal`（目标）和非空 `steps`（最多 12 项）。更新传 `steps`，默认替换，`merge: true` 按已有 `step_id` 合并并追加新项。每项传 `description`（结果与完成条件），可选 `step_id` 和 `status`（`pending`、`in_progress`、`completed`、`cancelled`）。新项默认 `pending`。可选 `grounding` 记录事实依据。先审阅时单独提交并设 `wait_for_user: true`。 |
| `control_request_clarification` | 向用户提出继续所需的澄清问题。 | 必填 `question`（1–2,000 字符，含非空白字符）。 |
| `control_report_turn_status` | 单独报告本轮无法继续的明确限制或失败。 | 必填 `message`（原因及影响的非空正文）和 `disposition`（`limitation` 或 `failed`）。 |

[读搜参数](../../src/personal_agent/application/conversation/file_reading.py) · [搜索参数](../../src/personal_agent/application/conversation/file_search.py) · [对话参数](../../src/personal_agent/application/conversation/models.py) · [工作区参数](../../src/personal_agent/application/conversation/workspace_changes.py) · [目标参数](../../src/personal_agent/application/conversation/goal_models.py) · [动作定义](../../src/personal_agent/application/conversation/model_actions.py) · [答复提交](../../src/personal_agent/application/conversation/answer_results.py)

`changes` 为一层操作列表。每项的 `evidence` 提交一段连续用户原话。Runtime 先匹配本轮，随后从近到远查找所选任务的历史用户消息。模型在 `add` 或 `replace` 中通过 `criterion` 提交验收条件，多项时在同一字符串内逐行填写。空字符串表示无单列条件，替换时省略该字段表示保留已有条件。Runtime 将合法文本转换为快照中的 `acceptance_criteria` 列表。收到已交付问题的答复或撤回后，用 `resolve_clarification` 提交显示的 `clarification_id` 与当前用户原话 `evidence`。新问题通过已声明的独立澄清工具提交。[目标上下文](agent-loop.md#goal-快照与待澄清事项)
