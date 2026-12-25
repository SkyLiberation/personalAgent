# 本地工具与输出续读

模型请求携带本步可用的动作定义。Runtime 保存每个调用名对应的操作身份、契约摘要、分支及并发声明，解码和执行消费同一绑定。文件调用只进入本步允许的 Artifact 或 Bash 分支。按需 MCP 的加载结果由 Journal 提交并按任务复用。[工具专题](../topics/tools.md) · [绑定决定](../adr/0060-tool-binding-and-mcp-source.md)

## 当前本地工具列表

本地子会话从与父级相同的 MCP 注册表投影工具。普通委托继承的执行限制、共享工作区的路径授权和显式只读名单先于按需目录投影生效。子会话自行选择待加载的工具，加载回执记入本轮 Journal。[委托授权契约](../adr/0064-continuable-agents-and-background-results.md)

组合根为已启用能力注册本地工具。实际部署查看 `GET /api/capabilities/inventory` 的 `presets[].local_tools`，其中包含注册名、曝光级别、描述和完整输入 Schema。各预设的 MCP 名称见 `mcp_tools`，远端映射和外部成员在[部署清单](../api.md#get-apicapabilitiesinventory)中单列。[组合根注册](../../src/personal_agent/orchestration/runtime.py) · [能力清单投影](../../src/personal_agent/orchestration/capability_inventory.py) · [工具参数明细](local-tools.md)

### 文件和 Bash 的选择

单项操作的说明和参数放在[文件声明](../../src/personal_agent/plugins/workspace/file_actions.py)和 [Bash 插件](../../src/personal_agent/plugins/execution/bash.py)。在本步同时开放 Bash 与对应文件工具时，已知路径内的文本查看用 `tool_read_file`，单文件正文定位用 `tool_grep_file`。需要上下文且同一路径可读时，以命中行号作为读取起点。路径发现、执行程序和管道由 Bash 处理。文件范围取决于实际分支，工作区编辑须有当前版本，草稿编辑只生成新快照。

完整文件优先用 `tool_write`，受新建或替换权限约束。已开放工作区编辑时，局部修改优先用 `tool_edit`。命令结束后检查状态和可用退出码，后台受理只表示任务已提交。沙箱或审批拒绝后不可换工具绕过。上述选择规则由模型消费，执行权限仍由准入、授权和沙箱校验。原生声明与 PTC 的 SDK 使用同一份操作说明，PTC 仍须通过 `run_code` 调用。

### Conversation 的本地工具

下表使用模型请求中的调用名。普通注册工具通常由注册名加 `tool_` 得到调用名。`write_artifact` 由 Conversation 投影为 `tool_create_artifact` 和可用的 `tool_edit`。普通工具声明由部署装配、主体权限、工具组、本轮执行限制和收尾状态决定。普通工具次数额度在派发前检查，耗尽时保留这些声明。[工具组配置](local-tools.md#conversation-工具组配置) · [模型动作声明](../../src/personal_agent/plugins/core/tools/requests.py) · [额度收尾反馈](agent-loop.md#11-普通工具额度耗尽后的收尾反馈)

| 工具组 | 模型调用名 | 用途及可见条件 |
| --- | --- | --- |
| `files_and_artifacts` | `tool_read_file`、`tool_grep_file` | 按 `file_path` 读取和搜索当前有权访问的文本。搜索依赖已装配的搜索适配器。两项操作均可用于已授权的共享目录或任务盘文件。模型可在任务正文写明路径，Runtime 按[任务树](../adr/0064-continuable-agents-and-background-results.md#本地任务树的文件访问)授予读取权。 |
| `files_and_artifacts` | `tool_write` | [原生写入](../adr/0076-session-workspace-sandbox.md#原生工作区写入)用于在已授权目录保存完整文件，自动创建父目录。局部修改优先使用可用的精确编辑操作。 |
| `files_and_artifacts` | `tool_create_artifact`、`tool_edit` | 创建草稿，或精确替换既有草稿中的文本。工作区开放精确编辑时，`tool_edit` 也可直接编辑其中已读取的文件。 |
| `bash` | `tool_bash` | 在 Linux 进程沙箱中执行命令。本轮须绑定执行许可且有可用的执行预算。 |
| `skills` | `tool_load_skill` | 按当前会话可见的技能名称读取说明。[Skill 处理流程](skill.md) |
| `network` | `tool_web_search`、`tool_web_read` | 发现网页来源，或读取指定 URL 的正文。搜索依赖可用搜索配置，读取依赖网页抓取服务。 |
| `workspace_changes` | `tool_prepare_workspace_changes` | 在绑定了获准工作区的入口，提交建目录和移动文件的清单供确认。 |
| `retrieval_experiment` | `tool_retrieval_experiment` | 运行开发实验、冻结结果或执行最终评测。本轮须绑定实验部署。 |
| `delegation` | `tool_start_agent` | 未选择动态角色插件且有获准成员时，用预设启动委派。 |
| `delegation` | `tool_start_role_agent` | [动态角色插件](local-tools.md#按需创建本地角色)隐藏普通启动。有本地候选且获得授权时，按任务指定角色与工具列表并启动子会话。 |
| `conversation_control` | `get_goal`、`create_goal`、`update_goal`、`control_restrict_execution`、`exit_plan_mode`、`todo_write`、`control_request_clarification`、`control_report_turn_status` | 三个 Goal 工具只对常驻 Web 顶层会话可用。方案送审受规划状态和渠道约束，Todo 用于报告当前任务的进度。[本地控制的可见性](local-tools.md) |

### 会话附件

Runtime 将可见附件的文件名与大小附在原上传轮的 `user` 消息中。当前会话读搜工具可访问文本时，同时提供 `file_path`。同一版本在请求中只有一份附件说明。宿主启动自动轮时，附件由原用户消息接续。历史压缩仍保留这条消息及附件定位。Bash 按执行授权只读挂载输入，模型可通过 Bash 工具说明中的目录查找文件。[消息投影](../../src/personal_agent/application/conversation/interaction_projection.py) · [文件门面](../../src/personal_agent/application/conversation/file_tools.py) · [工作区输入与授权](../adr/0076-session-workspace-sandbox.md)

以下是更换会话 Goal 前的历史样本。LongDS Task 3 第 34 轮第 6 步的同源回放验证了附件检查工具退役后的请求投影。该请求保留 9 项声明，分别为 `tool_read_file`、`tool_grep_file`、`tool_create_artifact`、`tool_bash`、`tool_edit`、`control_working_plan`、`control_report_turn_status`、`submit_goal_patch` 和 `read_current_goal`。[LongDS 工具声明回放](../../.tmp/inspect-artifact-retirement-20261121/report.json)

### 专用入口和内部工作流工具

这里使用注册名。专用入口按自身授权调用 `scoped_agent` 工具，固定工作流调用 `workflow_activity` 工具。[注册与曝光](../topics/tools.md#注册与曝光)

## 会话文件替换决定

状态：主链路已接入。`filter-low-selling-products` 的第 17 至 18 次请求保留了已有消息，但新增商品原件同时改写四份工具 Schema 的资源 ID 枚举，MiniMax 报告的命中比例从 97.94% 降至 5.13%。同一真实轨迹把早先外置的商品页作为 Python 输入，文件续读和 Python 输入都需要保留。[实发差异](../../.tmp/step-budget-20261116/remaining-prefix-cohort.json)

| 需求 | 决定 | 验收 |
| --- | --- | --- |
| F1 回执提供可执行的续读入口 | 采用 [DeepSeek Harness 固定实现](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/spill/spill-policy/src/index.ts#L92-L150)。超限后将原始正文一次写入应用数据目录下的会话子目录，原调用回执提供文件路径。路径相对会话文件系统根。继续复用 Artifact 的不可变文件、摘要和内部来源身份，支持引用、跨轮恢复和 Bash 命令恢复。删除 `action_output` 通用成品写入口。 | 回放真实商品结果，校验原始字节、文件提交、回执配对、限长预览、只读分页、搜索命中及续页。 |
| F2 稳定工具契约与权限 | 替换旧三种结果读取能力为 `read_file` 和 `grep_file`。已经授权的普通 Artifact 通过 `artifacts/<ID>` 路径读取。Runtime 依据当前任务已提交事实匹配精确路径，文件存储继续校验归属和内容摘要。工具 Schema 保持参数形状，观察到的新文件只加在工具回执中。Bash 的读取范围由[会话沙箱](../adr/0076-session-workspace-sandbox.md)决定。 | 同轨迹对照新增文件前后，Schema 字节一致，旧工具名消失，指定路径可读，跨会话、未发布路径和路径穿越请求被拒绝。核对 Bash 挂载和读搜的原件路径。 |
| F3 保留跨轮依据 | 原调用回执携带路径，压缩后通过已有原件定位区继续提供路径。成功续读及搜索仍按内部来源和正文范围归因。失败保存只返回限长预览和原因。按已保存结果约束重复抓取。 | 回放归档中的真实回执及其有效后续读取。验证文件重启可读，压缩定位能指回同一文件，保存失败不产生可执行路径。使用同端点可比的 MiniMax replay 核对缓存用量；正式用例结果独立记录。 |
| F4 按需补读 | 外置结果是否还需查阅由模型依据当前用户目标决定。Conversation 按原交付契约处理最终答复，移除逐份检查外置结果读取回执的规则和对应拒绝提示。 | 从 GDP 正式轨迹第 26 轮交付判定前的已提交状态，通过正式 HTTP 入口回放。相同输入下旧运行时拒绝，新运行时提交原答复，零新增模型请求和外部写入。原整题评分和历史运行保留独立身份。 |

文件路径是会话内的模型接口。目录采用 DeepSeek Harness 的 `session-<hash>` 分组，存储位置为 `<应用数据根>/tool-output/session-<hash>/<调用摘要>.txt`。当前配置的应用数据根为 `data/`。模型收到从应用数据根起算的路径，Runtime 按路径和权限定位文件。Artifact 管理不可变字节和元数据，Conversation 从 Journal 投影当前任务可读范围并生成回执。评测产物写入 `data/e2e_traces/toolathlon/`。已有归档可通过统一的文件工具读取原有 Artifact 字节。验证不通过时撤回本次替换版本。[DeepSeek 本地目录实现](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/spill/spill-local/src/store.ts#L72-L80)

主循环的 System Prompt 说明读取范围和证据使用规则。读搜工具的参数名称、类型和续读坐标由各自的 Schema 与工具说明声明，具体路径和续读位置来自材料和回执。Runtime 负责路径解析、权限和身份校验。LongDS NYC Task 2 首轮第 17 步的实发请求同时带有 `resource_id` 的旧全局指令与要求 `file_path` 的工具 Schema。删除中英文主提示中的读搜参数说明，将调用契约交给已有的工具声明。[实发请求](../../.tmp/nyc2-hist-20261119/t2/capture/sdk/ef6a41896e244f12ad3fd38f6820658b.http.request.json)

验收使用上述真实阶段输入。重新渲染中英文主提示，核对正文仅变更读搜说明，工具声明、消息顺序和原续读回执保持。用完整英文阶段输入和同一模型做一次请求回放，记录读搜选择、实际参数及停止原因。该回放以复现合法文件参数为目标，评分和整题表现独立计算。

同一契约也用于搜索分页、阅读反馈和摘要恢复。搜索分页沿用原 `file_path`。续读指向本步可执行的 `tool_read_file`。工具额度耗尽时，已发生的读搜调用和回执仍按原身份接续，续读由执行预算拦截。

首次回放核对中英文的主提示与读搜 Schema。该次英文拟发请求仅改动 System Prompt 的读搜说明，原工具声明和续读位置均保留。MiniMax 用 `tool_read_file` 对 `/tmp/out/report.md` 发出合法的 `file_path` 参数，从第 34 行读取。该次回放止于模型提议。[请求核对](../../.tmp/file-schema-prompt-20261119/audit.json) · [模型回放](../../.tmp/file-schema-prompt-20261119/replay-report.json)

后续复核用第 16、17 步实发请求重建当前中英文契约。工具集相同且余额变动时，System Prompt 和工具定义逐字一致。用第 17 步的更新请求实发一次，MiniMax 再次返回带合法 `file_path` 的 `tool_read_file`。[当前上下文核对](../../.tmp/dsh-budget-20261119/context-audit.json) · [当前模型回放](../../.tmp/dsh-budget-20261119/file-model-replay.json)

## 1. 触发条件

普通工具回执按 JSON 序列化后的 UTF-8 体积检查 **50 KiB（51,200 字节）**上限，正文、预览和元数据共用。续读与搜索窗口沿用独立的 20,000 字符限制，完整模型请求继续独立检查容量。[体积检查](../../src/personal_agent/application/conversation/observation_bounds.py) · [原始契约](../adr/0013-bounded-observation-and-offloaded-read.md)

Bash 由执行服务对已捕获的 stdout、stderr 分别提供至多 **64,000 字节**的有效 UTF-8 尾部预览，短流完整显示。原生回执保留截断标记、退出状态和模型当前可读的 Artifact 定位。Conversation 直接投影已限长的 Bash 回执，完整模型请求仍参与容量计量。历史已保存回执按原记录显示。[Bash 执行服务](../../src/personal_agent/application/bash_execution/service.py)

## 2. 外置原件并返回限长回执

- **原件保存成功。** Runtime 将工具实际取得的内容保存为可读资源。主模型收到与原调用配对的限长回执，内含状态、省略信息、完整文件路径和一份文本预览。续读指引只列出当轮已声明且允许访问该原件的工具。没有可用预览时，沿用回执中的元数据。
- **原件保存失败。** 回执保留可提供的限长正文，并说明原件不可用的原因。工具本身在抓取或执行时已截断、失败的内容，按实际取得的范围记录。

Runtime 从执行时的完整文本生成 `observation_excerpt`。优先使用工具提供的正文，缺少正文时使用准备外置的序列化文本。预览按原顺序从开头连续保留，在实际序列化后的剩余空间内尽量多放原文。单行过长时允许显示行首。新回执用 `retrieval.original_bytes` 记录原始回执的字节数，用 `observation_excerpt_omitted_chars` 记录预览省略的正文字符数。已有归档回执继续使用其中可用的预览和原件引用。

会话记录保存已提交的回执及内部来源引用，完整正文由 Artifact 写入应用数据目录的 tool-output 会话子目录。主请求在已有预览上装配当轮读搜指引，并再次计量整个回执。[回执生成](../../src/personal_agent/plugins/core/tools/execution.py) · [模型请求投影](../../src/personal_agent/application/conversation/context_materialization.py)

### 原生工具消息的展示

主模型在与原调用配对的工具消息里依次收到工具状态、适用的原件定位和续读说明、原文预览。状态、文件路径、原件总行数和预览省略量优先用文字说明。需要精确传递的工具数据与来源引用单独列出。预览正文在独立标题下逐字显示，保留换行、引号和反斜杠。原件保存失败时，预览前说明不可续读的原因。来源证据继续由实际读取的行及其引用身份提供。

预览展示由 `render_interaction_input` 在原生工具消息路径生成。会话记录和未配对的结构化执行输入沿用各自契约。单条预算继续约束回执载荷，最终模型请求由现有容量检查计量。[回执渲染](../../src/personal_agent/application/conversation/interaction_projection.py) · [调用配对](../../src/personal_agent/application/conversation/model_history.py)

### 普通 MCP 回执正文去重

`k8s-redis-helm-upgrade` 的第 31 个模型请求包含 45 条原生工具消息，每条都同时展示 `data.content`、`data.raw.content` 和从同一内容块拼接的 `data.text`。一次 7,568 字符的文件读取形成 24,136 字符的工具消息，随后随历史重复进入模型请求。实发请求归档（`.tmp/ta27-1113-k8s/final-redis-helm-upgrade/k8s-redis-helm-upgrade/product-data/interaction_runs/irun_e4434c8b063b4519/ed48ae1b648a41e887e782f395735a45/request.json`）

[ADR 0119](../adr/0119-mcp-client.md) 将 MS-Eval 中出现的字符串重复纳入这一问题。模型使用 [MCP 客户端投影](../../src/personal_agent/plugins/mcp/client/results.py)。工具声明、系统提示和已有历史顺序不随回执改变，新结果紧随原调用进入历史。

- **TOOL-CTX-01 正文只展示一次。** 普通成功回执按 `content` 的顺序用换行连接文本块，保留原文。资源链接和嵌入文本提供定位，二进制只提示类型。没有可见正文时使用 `structuredContent` 的 JSON，二者均空时明确说明。结构化值和服务端元数据留给执行侧，正文不重复序列化协议包装。
- **TOOL-CTX-02 保留结果来源和原件位置。** 原生消息以调用 ID 配对，未配对消息补充动作和状态。超限时同一份正文用于外置与预览，历史、压缩和重读沿用会话权限。失败和未知结果仍显示真实状态与错误。验证与边界见 [ADR 0119](../adr/0119-mcp-client.md#验收与退出)。

以下为先前按字段比较的历史记录。

2026-11-26，BrowseComp-Plus `773` 的离线回放通过。41 条内联回执在 46 份请求中共出现 966 次，各次均只删除了等价的结构化副本。48 条外置回执和 1 条失败回执的渲染逐字一致。按紧凑 JSON 重编码，请求体总量从 34,405,983 字节降至 25,970,711 字节，减少 24.5%。第 18 次请求里的目标工具消息从 6,622 字符降至 3,511 字符。整题评分和模型 token 未复测。[回放报告](../../.tmp/mcp-context-20261126/verify-report.json)

离线回放通过。Redis 31 轮请求体累计从 7,008,709 字节降至 4,301,925 字节，减少 38.6%。末轮从 422,699 字节降至 239,745 字节，减少 43.3%。45 条 Redis 回执、8 条结构化回执和 1 条超限 PDF 回执均通过对应检查。请求体字节用于同输入对照，实际 token 用量由模型服务统计。回放报告（`.tmp/mcp-model-dedup-1113/report.json`）

原预算下的真实复跑使用 32 个决策轮和 47 次工具调用，计 1,280,897 token。第 28 轮将 Chart 升至 `22.0.0`。官方评分确认版本和自定义配置符合要求，Pod 运行检查未通过，整例评分为 0.8。对话耗尽决策轮数后结束。复跑报告（`.tmp/mcp-model-dedup-1113/live/k8s-redis-helm-upgrade/report.json`） · 官方评分（`.tmp/mcp-model-dedup-1113/live/k8s-redis-helm-upgrade/grader.log`）

## 3. 续读与跨轮保留

- **需要细节时读取同一原件。** 已知位置时直接读取相应窗口，未知位置时先搜索再读取。长行按返回的续读位置继续。只有实际读取的范围计入已读和引用证据。已有外置结果时，相同抓取请求会被拦截。[Runtime 拦截反馈](runtime-feedback.md#4-工具与委托准入)
- **历史压缩后的续读。** 近期预览随原工具交换保留。压缩覆盖该交换后，主模型按定位区块中的文件路径和工具名读取原件。[压缩后的字段、消息顺序和快照恢复](agent-loop.md#31-压缩后如何定位工具原件)

GDP 的第 26 轮提交了已写入正确表格的答复。旧检查要求单独获取的 `Country` 原件留下读搜回执，随后模型补读失败。DeepSeek Harness 的外置策略在工具结果中提供恢复入口，主循环在模型返回无工具调用的正文后结束本轮。本工程据此退役额外的交付条件，沿用已装配的答复校验与文件读取权限。[GDP 原始轨迹](../../.tmp/bash-execution-20261117/gdp-fixed/gdp-cr5-analysis/personal/product-data/interaction_runs/irun_e15642cc405443a9/0237.json) · [DeepSeek 主循环](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/core/agent-loop/src/agent.ts#L573-L602) · [ADR 0013](../adr/0013-bounded-observation-and-offloaded-read.md)

同一份已提交状态的 HTTP 回放中，修改前记录 `offloaded_output_unread` 并返回 `limitation`，修改后返回原始 `answer`，两次均无新增模型请求或工具调用。该回放覆盖交付阶段。[修改前](../../.tmp/unread-gate-1117/b/report.json) · [修改后](../../.tmp/unread-gate-1117/c/report.json) · [Toolathlon 最新整例结果](../problems/toolathlon/agent-comparison.md#逐题结果)

## 4. 已有验证

会话文件替换使用 `filter-low-selling-products` 第 18 次请求对应的 57,109 字节原文进行中英文回放。写盘字节完全一致，回执为 51,200 字节，重启后可按行读取和搜索。首次生成文件前后的工具定义一致。跨会话直接使用路径、路径穿越及无授权路径均被拒绝。该历史回放也验证了当时 Python 工具的文件身份。保存失败时，回执不会生成文件路径。实际线上用量以同用例的独立正式运行记录为准。[回放报告](../../data/e2e_traces/toolathlon/spill-1116/replay-report.json)


真实历史压缩回放使用覆盖 51 项旧历史的快照，校验摘要和文件内容，生成 11 行路径定位提示。[压缩回放](../../data/e2e_traces/toolathlon/spill-1116/compaction-replay.json)

用第 17、18 次真实请求的同一消息，在 MiniMax-M3.1-Flash 端点重做工具 Schema 对照。两组各发 2 次请求并采用独立缓存身份。保留工具选择策略，原件枚举变化组第 18 次命中 128 / 121,177 token（0.11%）；移除枚举组第 18 次命中 112,339 / 118,255 token（95.00%）。该对照验证枚举变化对缓存的影响。[MiniMax 用量](../../data/e2e_traces/toolathlon/spill-1116/minimax-cache-usage.json)

正式复跑中，17 条超限回执在 Windows 深目录写入时返回文件找不到。复现定位到不可变文件提交的临时文件名，它在目标文件名上叠加了随机后缀，使绝对路径超过 Windows 限制。临时文件改用独立短随机名，同目录原子提交和内容校验沿用原契约。最终目录在更深的数据根通过写入和续读。正式复跑止于工作计划参数类型校验，上游评分未通过。[最终正式复跑](../../data/e2e_traces/toolathlon/spill-1116/target-fixed-report.json) · [故障报告](../../data/e2e_traces/toolathlon/spill-1116/target-retry-report.json)

在第 18 次模型阶段回放中，用新回执替换同一商品查询调用的旧回执。模型从回执取得新目录中的正确路径，提交 `tool_read_file`，Runtime 返回原文件前 5 行。[模型回放](../../data/e2e_traces/toolathlon/spill-1116/model-path-replay.json)

2026-11-10 调整单条上限与预览。Toolathlon 已封存的九份超限 PDF 回执中，同一正文在 MCP 回执的多个字段重复出现。旧算法按所有长字段分配空间，九条展示均只有 2,483 字符。新方案采用 [OpenCode 固定版本的 UTF-8 字节上限及开头预览](https://github.com/anomalyco/opencode/blob/3104c1428ec91f809e5ab86631300de41eb6952e/packages/opencode/src/tool/truncate.ts#L76-L139)，保留本工程既有 Artifact 引用、原生调用配对和授权读搜。统一字节上限处理长单行，继续使用已有分页工具。

九份原始回执经现行回执构造和主请求投影回放，均完整展示一份正文文本字段。正文为 3,828 至 11,754 字符，`case1.pdf` 第 1–4 页从 2,483 增至 4,842 字符。以同一真实回执放大正文验证长行截断，回执为 51,199 字节，下一字符即超限。原件保存失败仍给出原文前缀和不可续读原因。历史回放核对了调用配对、旧检查点的原件定位和续读。验证覆盖回执及请求契约，模型选择和整例成绩未重跑。九条回放（`.tmp/tool-result-preview-50k-20261110/replay-report.json`） · 边界反事实（`.tmp/tool-result-preview-50k-20261110/boundary-report.json`）

2026-11-10 调整原生工具回执展示。前版 Toolathlon 真实回执回放中，长行预览的原文占 45,918 个 UTF-8 字节，作为 JSON 字符串占 50,510 字节。采用 [OpenCode](https://github.com/anomalyco/opencode/blob/3104c1428ec91f809e5ab86631300de41eb6952e/packages/opencode/src/tool/truncate.ts#L124-L139) 和 [DeepAgents](https://github.com/langchain-ai/deepagents/blob/fd3e64ab6b605450bed5a2c22ef2ec84cd40542e/libs/deepagents/deepagents/middleware/_message_eviction.py#L241-L280) 的可读正文形式，保留本工程的结构化来源身份和引用边界。验收重放同一批 PDF 回执及长行反例，核对适配器实际组装的工具消息角色、调用 ID、原文保真、可用续读、保存失败和压缩后定位。普通回执、已读证据行和结构化回执保留原有契约。

展示验证重放 9 条真实 PDF 回执，工具消息保持原调用 ID，正文与工具文本逐字一致。长行反例保留同一份 36,738 字符预览，工具消息正文从 51,458 字节降到 46,891 字节。中英文、原件不可读、结构化输入和第 17、18、27 轮历史回放通过。抽查的 5 条已读原件和搜索工具消息与归档逐字一致。此处核对的是适配器组装结果，整例模型与评分未重跑。请求回放（`.tmp/tool-result-preview-display-20261110/replay-report.json`） · 展示边界（`.tmp/tool-result-preview-display-20261110/boundary-report.json`）

调整前，同一 PDF 回执的离线回放通过 10 项检查，覆盖预览限长、调用配对、不同请求视图和当轮续读能力。Toolathlon 实际运行中，9 条超限 PDF 回执均携带配对预览、原件引用和合法读取指引，随后读搜了其中 6 个原件。整例因预算结束且上游评分未通过，验证结论限于超限回执机制。离线回放（`.tmp/tool-observation-preview-20261110/result.json`） · 实发请求审计（`.tmp/tool-observation-preview-live-20261110/model-input-audit.json`） · 整例报告（`.tmp/tool-observation-preview-live-20261110/target/report.json`）

## 程序化工具调用

[ADR 0125](../adr/0125-ptc.md) 的 PTC 预设在系统指令区插入 `tools:ptc-only` 和 `tools:sdk`。使用说明、`ToolArgsMap`、`ToolOutputMap` 和 `tools` 声明由插件从本步有效操作生成。工具说明只作数据。SDK 和程序校验沿用工具自身的必填字段，仅对直接提交给提供方的严格函数转换必填集合。提供方收到 `run_code` 的参数契约，已绑定函数不再作为独立原生工具声明。PTC 的使用说明替换主提示的原生操作协议。明确限制或失败由 SDK 独立提交，正常终答仍使用助手正文，需审批的操作同样通过 SDK 调用，宿主对实际子调用单独询问，不授予整个程序权限。无可用程序工具、预算耗尽或收尾时不投放 SDK。角色、授权、加载和契约不变时保持声明顺序和内容稳定。恢复使用原请求，派发时核对当前绑定。

程序用 `await tools.名称(参数)` 取完整结果，`inspect` 输出必要内容。回执只接续程序整体输出或交由宿主处理的操作，超限按本页预览和文件规则处理。状态控制和等待须独立调用。异常不表示先前效果已撤销。
