# 本地工具的描述、Schema 与可见性

本文汇总当前源码可注册的本地工具，包括按配置目录发现的企业 Markdown 检索工具。下文的用途是工具描述的中文摘要，参数表记录输入 Schema 的字段、默认值和关键约束。实际部署的注册结果可从 `GET /api/capabilities/inventory` 查看，其中 `local_tools` 保留 `description` 和完整 `input_schema`。Conversation 直接声明的本地动作见第 5 节，远端发现的 MCP 工具见独立契约。[工具注册](../../src/personal_agent/orchestration/runtime.py) · [能力清单](../../src/personal_agent/orchestration/capability_inventory.py) · [MCP 契约](../mcpDesign/README.md)

## 1. 工具在什么场景可见

| 场景 | 可见范围 |
| --- | --- |
| 普通对话 | 注册表从 `public_agent` 工具中按认证主体和入口平台筛选，排除策略拒绝或需要升级授权的工具。Conversation 再按任务阶段、资源、部署绑定及已发生的结果收窄工具声明。需要确认的动作仍受对应执行门禁约束。 |
| Web 工具清单和直接执行 | `GET /api/tools` 列出默认暴露的 `public_agent`、`scoped_agent` 和 `admin` 工具的名称、描述和曝光级别。直接执行走自己的身份、作用域与网关策略。 |
| 专用入口 | `scoped_agent` 工具供有明确授权的专用入口使用，`admin` 工具由管理入口治理。本页盘点的注册工具中没有 `admin` 条目。 |
| 内部工作流 | 具体业务用例装配固定工作流活动。普通回答使用模型提交的正文。 |

本地注册名通常投影为模型的 `tool_...` 调用名，文稿写入按操作拆成两个声明。服务方适配器将描述和参数约束分别放入 `tools[].function.description` 和 `tools[].function.parameters`。核对具体一轮时，使用该轮实际请求中的工具名、字段和枚举值。[曝光与策略筛选](../../src/personal_agent/governance/registry.py) · [出站声明](../../src/personal_agent/infra/structured_model.py) · [直接执行 API](../api.md#post-apitoolsnameexecute)

| 对话条件 | 对工具声明的影响 |
| --- | --- |
| 当前有获准读取的原件 | 文件读取与搜索接收材料或回执提供的 `file_path`。历史恢复快照继续受自身读取边界约束。 |
| 已绑定工作区 | `tool_read_file` 和 `tool_edit` 按当前授权投影读写根，通过直接文件端口读写。任务盘支持 `/tmp`，共享目录的精确编辑要求部署具备单写者条件。编辑前需读取目标以取得观察版本。 |
| 已获准执行 Bash 或检索实验 | 两者分别依赖已装配服务和当前运行的授权绑定。`bash` 检查执行预算，声明说明当前读写目录。附件和任务资料按授权只读挂载，Bash 的运行原件随回执路径读取。 |
| 启用 Goal 的顶层 Web 会话 | 宿主为跨轮工作提供三个原生 Goal 工具。首个模型请求可直接选择已授权业务工具。[部署配置](../env.md) |
| 提交回答 | 模型以完整 Markdown 交付答复。绑定检索实验时，业务用例核对报告与必要执行证据。 |

网页读取依赖网页抓取服务，搜索依赖可用搜索配置。各入口只投影其已装配的能力。[Conversation 投影](../../src/personal_agent/application/conversation/session_tools.py)

### Conversation 工具组配置

`PERSONAL_AGENT_CONVERSATION_TOOLS` 接受 JSON，例如 `{"enabled_groups":["bash","files_and_artifacts","conversation_control"]}`。未配置时沿用已装配的默认能力。显式配置必须包含 `conversation_control`，该组提供计划、澄清和状态控制。其余组独立选择。部署配置在 Web 进程启动时固定。[会话工具](../../src/personal_agent/application/conversation/session_tools.py)逐步核对分组、精确名称、当前阶段及实时授权，用最终声明选择工具指引。普通调用额度耗尽时保留声明，停止提供调用指引并在派发前拒绝。轮次注册时绑定工具组和名称清单，恢复时核对该绑定，防止部署收窄后继续沿用旧工具声明的未决请求。[DeepSeek Harness 标准预设](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/bundle/web-app/presets/standard.patch.yml#L20-L54)

| 配置组 | Conversation 能力 |
| --- | --- |
| `bash` | 已获准的隔离 Bash |
| `files_and_artifacts` | 文件读取、搜索、创建和编辑，实际读写范围由原件权限及工作区授权决定 |
| `conversation_control` | 方案送审、任务进度、执行限制、澄清和受限状态。Goal 工具还要求宿主已启用 Goal。 |
| `network`、`workspace_changes`、`retrieval_experiment` | 网页、受确认的工作区变更及授权检索实验 |
| `skills` | 已安装技能的发现和加载 |
| `extensions`、`delegation` | MCP 等额外注册工具、子 Agent |

LongDS Task 3 第 34 轮第 6 步的原始请求声明了仍使用 `resource_id` 的附件检查工具。文本访问统一走 `tool_read_file` 和 `tool_grep_file` 的 `file_path` 契约。退役附件检查工具时同步清理其注册、预览处理和模型提示。其专用图片问答和音频转写入口随工具退役。独立的文件上传仍通过 Artifact 入口。复用该步已封存的 Journal 回放正式请求，LongDS 的工具声明由 10 项变为 9 项，保留声明完全一致。正式 Web 的工具清单已移除该项，直接调用返回工具不存在。[原工具组回放](../../.tmp/longds-tool-profile-20261120/report.json) · [退役验证](../../.tmp/inspect-artifact-retirement-20261121/report.json)

### 本地子会话工具预设

主会话和本地子会话可以各自配置 `enabled_groups` 与 `allow`。两项同时存在时取交集。`allow` 使用注册名或控制动作的目标名，省略表示不按名称缩减，空数组表示不开放操作。普通文本答复不依赖工具。MCP 按需加载目录只从当前获准的工具生成。部署选定具名预设时必须明确列出子会话允许的名称。

例如，主会话只负责派工、收发消息和等待，本地子会话可调用已登记的库存查询工具。先为 `PERSONAL_AGENT_CONVERSATION_TOOLS` 设置以下配置。

```json
{"enabled_groups":["conversation_control","delegation","agent_teams"],"allow":["start_agent","send_to_agent","list_agents","wait_agent"]}
```

再为 `PERSONAL_AGENT_DEFERRED_WORK` 选择本地预设。

```json
{
  "local_agents": true,
  "agent_preset": "inventory-reader",
  "agent_presets": [{
    "id": "inventory-reader",
    "tools": {"allow":["send_to_agent","list_agents","wait_agent","mcp__inventory__lookup"]}
  }]
}
```

负责人通过 `start_agent` 的说明了解本地子会话的工具上限。成员查询与通信独立于任务板操作。预设不能授予工作区、审批或资源访问权，也不能绕过父任务限制。首次派工固定选择和授权范围，续发与恢复都核对原绑定。改名、换选、移除或修改原预设后，应重新派工。[权限与恢复决定](../adr/0079-agent-tool-presets.md)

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

## 4. 业务交付检查

检索实验从实际提交和执行记录核对报告绑定，资料不足时向主循环反馈具体缺口。[检索实验交付](../../src/personal_agent/application/conversation/research_delivery.py)

## 5. Conversation 直接声明的本地动作

这些名称出现在适用的模型请求中。它们由 Conversation 组装或从内部写入能力投影。以下字段按模型实际填写的形状记录。

| 模型调用名 | 用途与可见性 | 参数 Schema 摘要 |
| --- | --- | --- |
| `tool_create_artifact` | 普通文稿写入阶段创建新草稿。 | 必填 `filename`（文件名）、`content_type`（三种类型见第 2.1 节）、`content`（正文），均为字符串。 |
| `tool_edit` | 精确替换可编辑草稿或已授权任务容器的 `/tmp` 中的现有文件。任务文件须先用 `tool_read_file` 读取。 | 必填 `file_path`、`old_string`、`new_string`。可选 `replace_all`，默认 `false` 并要求原文恰好匹配一次。匹配时统一换行，写回恢复文件的换行风格。 |
| `tool_read_file` | 按已提供的路径读取文本文件，也可读取获准的 `/tmp` 文件并记录供编辑使用的版本。 | 必填 `file_path`。可选 `start_line`（起始行，默认 1）、`start_column`（长行续读起始列，默认 1）和 `limit`（最大行数，整数 1–2,000，默认 200）。 |
| `tool_grep_file` | 已装配搜索时，按路径在当前可用文本文件中定位命中。 | 必填 `file_path`（材料或回执中的完整路径）与 `keyword`（1–400 字符的关键词或正则）。可选 `regex`（布尔，默认 `false`）和 `result_offset`（从回执取得的分页偏移，非负整数，默认 0）。 |
| `tool_prepare_workspace_changes` | 当前 Web 会话绑定获准工作区时，提交有序变更清单供一次确认。 | 必填 `changes`（1–64 项）。每项用 `kind` 区分 `create_directory`（含 `path`）和 `move_file`（含 `source`、`destination`）。路径为授权工作区内的规范 POSIX 绝对路径。 |
| `get_goal` | 查询常驻 Web 顶层会话的目标。 | 空对象 `{}`。无目标时返回 `{"goal":null}`。 |
| `create_goal` | 根据直接用户委托创建需要跨轮继续的目标。 | 必填 `objective`。可选正整数 `max_goal_rounds`，默认 256。 |
| `update_goal` | 按 ID 和修订更新目标。 | 必填 `goal_id`、`revision`、`action`。动作为 `edit`、`pause`、`resume`、`complete` 或 `blocked`。编辑传 `objective` 或 `max_goal_rounds`，报告阻塞传 `blocked_reason`。 |
| `control_restrict_execution` | 提交本轮的只读或暂停限制，或在用户明确要求时进入事前规划。 | 必填 `mode`，取 `read_only`、`plan_review` 或 `paused`。单独提交限制，派发按生效状态复核。 |
| `exit_plan_mode` | 活动规划的 Web 主轮提交方案给用户审阅。 | `plan` 传完整 Markdown，或传当前版本的 `plan_id` 与 `revision` 引用。批次结算后公开待审卡。 |
| `todo_write` | 在可实施的任务中报告进度。 | `todos` 全量替换，最多 12 项及一个 `in_progress`。新项传 `content` 和 `status`，现有项用完整 `ref` 与 `status`。空列表清空，状态为 `pending`、`in_progress`、`completed`。 |
| `control_request_clarification` | 单独提交一个后续所需的澄清问题，原轮通过 `user-questions/request` 等待具名答复。 | 必填 `question`（1–2,000 字符，含非空白字符）。 |
| `control_report_turn_status` | 单独报告本轮无法继续的明确限制或失败。 | 必填 `message`（原因及影响的非空正文）和 `disposition`（`limitation` 或 `failed`）。 |

[读搜参数](../../src/personal_agent/application/conversation/file_reading.py) · [搜索参数](../../src/personal_agent/application/conversation/file_search.py) · [对话参数](../../src/personal_agent/application/conversation/models.py) · [工作区参数](../../src/personal_agent/application/conversation/workspace_changes.py) · [目标参数](../../src/personal_agent/application/conversation/session_goal.py) · [动作定义](../../src/personal_agent/application/conversation/model_actions.py) · [答复提交](../../src/personal_agent/application/conversation/answer_results.py)

模型工具与用户 `/goal` 命令共用同一状态写入口。自动轮仅能在自己的确切轮次报告完成或阻塞。恢复已暂停目标和清除目标由用户控制。[会话 Goal 决定](../adr/0066-session-goal.md)
