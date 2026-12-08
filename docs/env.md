# 环境变量

`PERSONAL_AGENT_CONVERSATION_TOOLS` 配置 Conversation 的[工具组](context/local-tools.md#conversation-工具组配置)。未设置时使用当前部署的工具。旧配置若显式启用 `research_and_operations`，须删除该组。[退役决定](adr/0062-remove-research-tools.md)

`PERSONAL_AGENT_SKILL_ROOT` 指向部署打包技能的只读根目录，适用于该服务实例。仓库内置技能目录为 `src/personal_agent/bundled_skills`。显式配置 `PERSONAL_AGENT_CONVERSATION_TOOLS` 时通过 `skills` 组启用加载。Web 使用运行账号的主目录发现个人技能。可选 `PERSONAL_AGENT_SKILL_SCOPES` 用 `projects` 将 `session_id` 绑定到绝对工程路径 `root`。目录内部按 `.dsh/skills`、`.agents/skills` 发现技能，进程启动时读取。[技能发现和加载](context/skill.md)

给 `pdf-project` 会话绑定工程 Skill 根目录：

```dotenv
PERSONAL_AGENT_SKILL_SCOPES='{"projects":[{"session_id":"pdf-project","root":"D:/projects/pdf"}]}'
```

`PERSONAL_AGENT_WEB_SESSION_GOAL` 在启动时选择 Web 会话 Goal 装配，接受 `enabled`（默认）或 `disabled`。关闭会省去 Goal 服务、自动续轮、模型工具和 HTTP 路由，普通 Web 会话仍可排队和交付。启用时，服务重启后可用 `/goal resume` 重新激活。CLI、飞书提供普通回答。[会话 Goal](adr/0066-session-goal.md)

`PERSONAL_AGENT_ANSWER_RESULT` 的 JSON 字段 `test_mode` 默认 false，部署可显式开启回答测试模式。


参考 [.env.example](../.env.example)。

## 基础配置

```env
PERSONAL_AGENT_DATA_DIR=./data
PERSONAL_AGENT_LOG_LEVEL=INFO
PERSONAL_AGENT_ACTION_DIAGNOSTICS_REVEAL_FIELD_NAMES=false
PERSONAL_AGENT_DEFAULT_USER=default
PERSONAL_AGENT_POSTGRES_URL=postgresql://postgres:postgres@127.0.0.1:15432/personal_agent?sslmode=disable
PERSONAL_AGENT_FEISHU_ENABLED=false
FEISHU_APP_ID=cli_xxx
FEISHU_APP_SECRET=xxx
FEISHU_BASE_URL=https://open.feishu.cn
```

说明：

- `PERSONAL_AGENT_POSTGRES_URL` 为必填项。受治理执行及 Agent 运行记录使用各自的 PostgreSQL 存储。Conversation 的 Turn 修订和模型原件保存在 `PERSONAL_AGENT_DATA_DIR/conversation_journal`。
- `uploads/` 保存上传的 Artifact 原件。

`PERSONAL_AGENT_ACTION_DIAGNOSTICS_REVEAL_FIELD_NAMES` 控制动作协议失败日志是否显示未知字段名。默认值 `false` 把未知字段写为 `<unexpected>`；显式设置为 `true` 后，只显示符合标识符格式的字段名。字段值、完整 `arguments`、用户文本和服务提供方原始响应始终不写入该日志。该开关只应用于有界的本地诊断，修改后需要重启进程；生产环境应保持 `false`。

## 对话运行预算

当前本地 `.env` 与 `.env.example` 保留以下运行 profile，供后续启动与验证使用：

```env
PERSONAL_AGENT_INTERACTION_MAX_MODEL_TURNS=32
PERSONAL_AGENT_INTERACTION_MAX_TOOL_CALLS=48
PERSONAL_AGENT_INTERACTION_MAX_TOTAL_TOKENS=2000000
```

这三项分别限制单次对话运行的模型决策轮数、工具调用次数和累计 token 用量；不是单次模型输入窗口或输出长度。
工具次数接受非负整数或 `unlimited`。设为 `0` 时从首步隐藏普通工具。设为 `unlimited` 时仍记录每次工具调用，运行按模型决策轮数、累计 token 和适用截止时间停止。
token 边界按已提交用量检查，最后一次模型请求可能使实际累计量超过上限。
已有应用进程需要重启以重新加载配置；未配置上述环境变量时，代码默认仍为 8 轮、12 次工具和 32,000 tokens。
历史评测继续保留原配置身份，新 profile 不等同于答案质量已验收。

## 会话工作区沙箱

`PERSONAL_AGENT_WORKSPACE_SANDBOX_CONFIG` 指向受信部署管理的 JSON 文件。Runtime 在启动时读取文件并装配目录，更新部署后须重启。配置文件须为普通文件。未配置时没有部署提供的会话目录和通用 Bash 许可。[会话沙箱决定](adr/0076-session-workspace-sandbox.md)

`bindings` 中每项以唯一的 `id` 将目录权和会话模式绑定到 `principal` 与 `session_id`。同一主体和会话只设一项。Web owner 使用 `{"tenant_id":"personal-agent","user_id":"owner"}`。`default_mode` 和 `maximum_mode` 均默认为 `read-only`。要允许会话所有者选择工作区内修改，部署须将 `maximum_mode` 设为 `workspace-write`。会话选择持久化，收紧部署上限后按新的上限生效。[会话沙箱 API](api.md)

| 绑定字段 | 含义 |
| --- | --- |
| `task_workspace` | 为独立任务保留可跨轮访问的 `/tmp`。默认 `false`。复用时核对会话、任务前驱和冻结输入授权。 |
| `directory.host_path` 与 `directory.root` | 将宿主上已存在的绝对目录映射到沙箱逻辑路径。普通共享目录使用 `/workspace` 下的路径，审批目录也可使用 `/case`。共享目录须与其他绑定和 Runtime 私有数据隔离。挂载共享目录时，冻结输入位于 `/workspace/inputs`。 |
| `directory.access` | `read-only` 只读。`workspace-write` 在会话模式允许时开放写入。`approval` 在文件工具与 Bash 中仍为只读，用户批准清单后由具名 Filesystem MCP 执行对应操作。 |
| `directory.single_writer` | 默认 `false`。共享目录的精确编辑还要求 `true`，表示部署能保证所有写入受同一执行边界约束。具有独立写入方的共享目录保持 `false`。 |

`approval` 目录必须设置 `directory.mcp_server_id`。Runtime 核对 `docker start -ai <完整容器 ID>` 指向的 stdio 服务、真实宿主目录、对应可写挂载和目录重叠。该服务的 `env` 留空。部署负责 Filesystem 服务本身及 Runtime 外的单写者约束。每个 Runtime 至多配置一套审批文件系统。[工作区审批决定](adr/0053-workspace-change-approval.md)

任务盘的生命周期独立于服务进程。正常关停会结束持久 Bash，任务盘仍可由匹配的部署和合法前驱在重启后读取。经认证的 `DELETE /api/conversation/sessions/{session_id}/workspace` 显式关闭该绑定的任务盘并释放任务文件、已挂载输入及文件观察版本。已上传的 Artifact 原件和旧回执仍可按原身份读取。仍有命令、写入或退出状态未知的进程时，服务返回占用状态。[任务盘实现](../src/personal_agent/infra/workspace/directories.py)

### 通用 Bash 执行许可

可选的 `bash` 使用 `binding_id` 引用一项工作区绑定，并配置任务累计额度、单轮与单条命令时限、双流上限、网络和宿主隐藏目录。Linux 上，直接工作区文件操作使用目录句柄定位，Bash 由 `bwrap` 执行。省略 `bash` 时，已授权的本地文件操作仍可独立使用。Windows 部署可在 WSL2 中运行 Agent。`bash` 与 `PERSONAL_AGENT_RETRIEVAL_EXPERIMENT_CONFIG` 互斥，检索实验使用其专用部署身份。[Bash 执行决定](adr/0056-bash-workspace.md#linux-原生沙箱迁移)

下方配置允许 `analysis-session` 的独立任务盘跨轮保留文件和 Bash，默认以工作区内修改模式运行。

```json
{
  "bindings": [
    {
      "id": "analysis",
      "principal": {"tenant_id": "personal-agent", "user_id": "owner"},
      "session_id": "analysis-session",
      "default_mode": "workspace-write",
      "maximum_mode": "workspace-write",
      "task_workspace": true
    }
  ],
  "bash": {
    "binding_id": "analysis",
    "max_total_tokens": 2000000,
    "max_execution_seconds": 7200,
    "turn_timeout_seconds": 1800,
    "limits": {"timeout_seconds": 60},
    "persistent_bash": true,
    "allow_network": false
  }
}
```

旧部署迁移到这份 JSON 后启用新绑定。历史归档和检查点沿原版本查阅。

## 子会话与后台作业

`PERSONAL_AGENT_DEFERRED_WORK` 接受 JSON。`local_agents: true` 开放本地子会话。`deadline_seconds` 默认 1200，`max_active_agents` 和 `max_active_jobs` 默认各 2。`child_tokens` 和 `child_steps` 默认 8000 与 3，每次激活从原轮的共享额度中预留。启用具名工具组时加入 `delegation` 才开放子会话工具。

子会话共享工作区使用 `workspace_dir` 和 `tool_workspace_root` 绑定同一目录。`workspace_writers` 和 `workspace_readers` 登记工具完整名称及需要检查的所有目标参数。`workspace_handles` 登记内存文档工具的句柄参数 `argument` 和目标后缀 `suffix`。其他可供子级读取的已隔离原件服务由 `child_read_tools` 选择。子会话只能用其授权路径操作生成中的工作区文件。委派共享工作区与审批文件系统的装配互斥。

Bash 许可中的 `allow_background: true` 开放 `run_in_background` 和 `job_list`、`job_output`、`job_kill`。后台命令使用独立临时沙箱，与共享或持久 Bash 工作区互斥。`max_job_workers` 默认 2，限制同时占用的执行位。Web 进程从持久记录恢复可继续的工作。

`job_result_delivery` 默认 `wakeup`，可设为 `quiet`。静默部署保留原轮等待和授权查询，空闲会话不因后台作业自动开轮。`max_result_wakeups` 默认 4，限制两次用户输入进入模型之间的连续结果轮。[后台持久化决定](adr/0064-continuable-agents-and-background-results.md)

## 飞书配置

- `PERSONAL_AGENT_FEISHU_ENABLED=true` 后才会启用飞书集成
- `FEISHU_APP_ID` 和 `FEISHU_APP_SECRET` 用于：
  - 建立飞书长连接事件监听
  - 把 Agent 的处理结果回发到飞书会话
- `FEISHU_BASE_URL` 默认使用 `https://open.feishu.cn`

当前项目默认推荐使用“长连接接收事件”模式，因此通常只要配置：

```env
PERSONAL_AGENT_FEISHU_ENABLED=true
FEISHU_APP_ID=cli_xxx
FEISHU_APP_SECRET=xxx
```

即可完成本地开发接入。

## LLM 配置

```env
MIMO_API_KEY=your_token_plan_key
STRUCTURED_BASE_URL=https://token-plan-cn.xiaomimimo.com/v1
STRUCTURED_PROVIDER=mimo
STRUCTURED_API_KEY=${MIMO_API_KEY}
STRUCTURED_MODEL=mimo-v2.6-flash
STRUCTURED_OUTPUT_TRANSPORT=json_object
STRUCTURED_EXTRA_BODY={"thinking":{"type":"enabled"}}
PERSONAL_AGENT_PROMPT_LANGUAGE=zh
PERSONAL_AGENT_STRUCTURED_TIMEOUT_SECONDS=480
PERSONAL_AGENT_STRUCTURED_MAX_RETRIES=2

OPENAI_BASE_URL=${STRUCTURED_BASE_URL}
OPENAI_API_KEY=${STRUCTURED_API_KEY}
OPENAI_MODEL=${STRUCTURED_MODEL}
OPENAI_SMALL_MODEL=${STRUCTURED_MODEL}
```

`STRUCTURED_*` 是生成式模型的 canonical 配置。直接回答和结构化决策在没有显式 Adapter override 时从这里解析；当前部署统一使用
`MiniMax-M3.1-Flash`，使用既有中国区订阅端点 `https://api.minimax.cn/v1` 和 `adaptive + medium`。凭据别名须写在对应定义之后，以便 dotenv 展开。

### 会话主模型路线

主会话默认路线 `default` 使用 `STRUCTURED_*` 的模型与参数。`PERSONAL_AGENT_SESSION_MODEL_ROUTES` 是附加路线的 JSON 数组。每项提供 `route_id`、`label`、`credential_env` 和 `configuration`。`configuration` 使用既有 Structured 模型配置的字段，包括 `base_url`、`provider`、`model` 和可用的 `capacity`。API key 由 `credential_env` 指定的环境变量提供。

| 可选字段 | 含义 |
| --- | --- |
| `efforts` | 对该路线显式公布的推理档位。省略时使用 Provider 策略支持的档位。 |
| `allowed_principals` | 可选该路线的认证主体。省略允许已认证主体，空数组拒绝所有主体。主体使用 `tenant_id` 与 `user_id`。默认路线可用 `PERSONAL_AGENT_SESSION_MODEL_DEFAULT_PRINCIPALS` 限定。 |
| `trust` | 默认为 `external`。仅可为显式回环 IP 设置 `local`，用于受限内容的本机发送。 |

更改目的地或信任边界使用新路线 ID。现有进程通过目录的整批替换发布配置版本，常规部署重启后加载新配置。部署在有效选择里只记录逻辑 ID 和显式档位，地址、凭据及厂商默认参数由目录拥有。子 Agent、摘要和专用模型沿各自配置。[会话选择与实际派发](adr/0072-session-model-selection.md)

### Prompt 语言与独立 LongDS 评分

`PERSONAL_AGENT_PROMPT_LANGUAGE=zh` 为默认，`en` 选择完整英文资源；Root 显式装配不可变 Catalog，重建 Runtime 后生效。新增语言只扩展资源注册，业务调用方不按语言分支。资源失配或英文缺元数据说明时拒绝，不能静默混回中文。用户题面、历史回答和执行事实不翻译。

LongDS 通过 `LONGDS_JUDGE_*` 独立装配评分器。默认使用中国区 MiniMax 接口的 `MiniMax-M3.1-Flash`，思考档位为 `adaptive + medium`，凭据引用 `MINIMAX_API_KEY`。输出额度、超时和容量见 [.env.example](../.env.example)。

变更模型或端点后，使用 LongDS 官方评分 Prompt 对标准答案和已确认的错误答案重新验证。对照双方使用同一份通过验证的评分配置，历史分数保留原评分器身份。评分归档记录实际请求参数和端点摘要，凭据保存在本地环境。

### Provider 选择与参数绑定

`STRUCTURED_PROVIDER` 内置 `minimax`、`mimo`、`deepseek`、`openai_compatible`，也接受已注册策略的 ID（小写字母开头，其后为小写字母、数字、下划线或连字符）。省略时按官方精确 hostname 识别；自定义代理域名应显式声明实际 provider。显式声明与已知官方域名冲突时拒绝加载，未注册 ID 在策略装配时拒绝。扩展入口见[架构组合](architecture/cross-cutting.md#2-模型调用的实际组合)。修改配置后重建 Runtime，正在进行的原生工具历史和恢复仍绑定原 host/model。

默认生成消费者继承 canonical 配置。以下可选参数分别属于独立的实际 endpoint/model 绑定；同一绑定下只有未设置的值才继承，`{}` 清空附加参数，非法 JSON 或非对象直接拒绝：

| 消费者 | 显式 provider | 独立附加参数 |
| --- | --- | --- |
| 普通文本、工具与图片 | `OPENAI_PROVIDER` | `OPENAI_EXTRA_BODY` |

覆盖 endpoint 或主模型后不继承另一绑定的 `STRUCTURED_EXTRA_BODY`。当 Client 的 `model_override` 选择不同模型时，使用该模型自己的服务方默认值。调用方显式 effort 高于当前绑定的部署默认。附加参数不能覆盖 model、messages、tools、输出额度、采样等受管字段。

MiniMax/MiMo 的输出额度投影为 `max_completion_tokens`，DeepSeek 使用 `max_tokens`；数值及省略额度的语义保持。MiniMax 当前 M3.1 Flash 使用 `adaptive` 和 `low/medium/high/xhigh/max`，不支持关闭思考；MiMo Chat Completions 使用 `enabled/disabled`，不接受没有官方契约的 effort 档位；DeepSeek 的档位与思考模式按其独立策略校验。结构化输出方式仍由 `STRUCTURED_OUTPUT_TRANSPORT` 明确配置。实现与验证边界见[策略重构记录](optimization/completed/model-provider-extensibility.md)。

从 MiniMax 切到已内置的 MiMo 时，更新 canonical 的 `STRUCTURED_PROVIDER=mimo`、`STRUCTURED_BASE_URL`、`STRUCTURED_API_KEY`、`STRUCTURED_MODEL`，把 `STRUCTURED_EXTRA_BODY` 改成该模型支持的参数，例如 `{"thinking":{"type":"enabled"}}`，删除 MiniMax 的 effort。核对独立 `OPENAI_*` 覆盖值及绑定 host/model 的容量声明，再重建 Runtime。策略随配置自动切换，已有消费者不修改代码；正在运行的任务仍使用原身份。

主 `StructuredModelClient` 链路继续显式选择 `json_object`。`JsonObjectStructuredAdapter` 将 Pydantic Schema 作为实例语言的版本化 system
instruction 提供给模型，Runtime 随后执行同一 Pydantic 校验；首次校验失败时只允许一次完整重写，
不会自动降级到 `json_schema` 或 plain text。`json_schema` 仍作为其他明确支持原生 strict Schema
的 Provider capability profile 保留，必须由部署显式选择。

2026-10-27按用户要求切换过MiMo Flash；2026-10-28又按用户要求切回`MiniMax-M3.1-Flash`并重新测试task2，计划由[切回MiniMax](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/prompt-language-selection.md#L122)拥有。沿用现有`STRUCTURED_*`、Provider Policy、OpenAI兼容Adapter及配置装配，不增加生产模块。中国区订阅接口和模型标识按 [MiniMax 官方接入说明](https://platform.minimax.cn/docs/m-plan/other-tools)核对，接口为 `https://api.minimax.cn/v1`。思考沿用2026-10-24已选定的`adaptive + medium`；保留已有请求输出额度、超时和重试策略，容量声明绑定MiniMax host／model；原已核对容量为1,000,000上下文、524,288最大输出，来源为[官方 SDK 文档](https://platform.minimax.cn/docs/api-reference/text-openai-api)和[接口参数](https://platform.minimax.cn/docs/api-reference/text-chat-openai)。独立MiMo Pro评分器及其容量、凭据和有效资格保持。密钥仅放入被Git忽略的本地`.env`，示例和归档不保存密钥。

当时先核对 `Settings.from_env()` 中主模型、直接回答、Graphiti 和 LangExtract 的解析身份，再用实际 JSON Adapter 做一次真实环境连通性检查：中文输入、最多 4,096 输出 tokens、单次最多 120 秒、零 SDK／服务／结构重试，失败即停止。该检查只验证凭据和结构化调用，不计完整 Product E2E 或长任务成绩。当时发现 `HistoryCompactor` 的关闭思考覆盖与新模型冲突，现按用户后续指令移除该局部政策，统一继承部署参数。

上述连通性检查已通过：一次实际请求返回模型名 `MiniMax-M3.1-Flash`，typed JSON 校验通过、403 tokens、未知零，约 2.23 秒。各生成式 Adapter 的配置身份一致，尚未逐一执行其业务集成；完整长任务没有重跑。配置和响应原件见[切换验证](../.tmp/minimax-switch-20261023/report.json)，当前用例边界由[评测盘点](evals/02-current-case-inventory.md#2026-10-23-minimax-配置切换与真实环境检查)拥有。

### 统一思考参数（2026-10-23）

历史MiniMax档位于2026-10-24按用户要求由 low 调为 medium，thinking.type 保持 adaptive；`.env` 与 `.env.example` 的 canonical STRUCTURED_EXTRA_BODY 同步。同一实际绑定的配置投影继承该档位，独立绑定按上节解析，显式调用参数的既有优先级保持。官方 [SDK 文档](https://platform.minimax.cn/docs/api-reference/text-openai-api)支持 medium；新完整36轮运行的判据、预算、恢复与状态由 [MiniMax medium 的完整36轮验证](optimization/to_verify/verify_results/longds-analysis.md#5-minimax-medium-的完整36轮验证)拥有。下文 low 的接入和2/2实发证据是历史身份，不重标为 medium 验证。

2026-10-23用户要求 MiniMax 部署统一开启思考、深度为 `low`。当时实发请求采用省略深度的默认值，摘要还带 `thinking.type=disabled`；普通回答、Graphiti 和 LangExtract 没有消费 canonical 附加参数，单改 `.env` 不足以实现统一。架构保持现有模型 Port、Adapter、Graphiti 工厂和 LangExtract SDK 包装；`STRUCTURED_EXTRA_BODY` 是唯一部署来源，配置加载器只向现有消费者生成只读配置投影，不新增独立环境变量、路由或服务。

实施顺序：先保存当前源码与既有实际请求；在 `OpenAIConfig`、`LangExtractConfig` 加入外部服务方参数投影并共用原配置解析，Graphiti 工厂直接传同一来源；移除摘要及 Graphiti 的局部关闭思考逻辑；最后更新 SDK 投影和容量检查。主 Adapter 将深度投影到 SDK 原生 `reasoning_effort`，显式请求字段优先于部署默认，MiniMax 沿推荐的 `max_completion_tokens` 传递相同输出额度。当时的附件图片描述也补齐了同源参数传递。该调用随旧附件检查工具退役。已核对安装的 LangExtract：其 SDK 参数构造只传白名单字段，构造函数收到 `extra_body` 并不会发出。因此只在既有 LangExtract 包装中增加明确的 SDK 子类，沿原参数构造点补入服务方扩展及默认深度，显式运行深度仍优先；不修改依赖包或采用运行时 monkey patch。容量检查只追加已核对的 `thinking.type=adaptive`，不放宽受管字段覆盖和非文本载荷拒绝。当时所有调用统一为 `adaptive + low`；当前按同一来源继承 `adaptive + medium`，配置副本与错误反馈不能清空该值；原重试、计量、Prompt、Schema、权限、摘要原件和激活机制保持。

验证先核对真实配置及各 SDK 构造的实际参数，保留候选前拒绝证据；再执行两个完整真实 SDK 阶段：首次 MiniMax 连通性请求和已封存的真实历史摘要请求。前者最多 4,096、后者沿原 8,192 输出上限，最多两次物理发送、500,000 新 tokens、15 分钟；单请求分别 120／480 秒，SDK／服务／格式重试为零，未知用量、截断或任一校验失败即停止。请求保留实际材料，仅调整本次声明的模型配置和等额输出字段投影，保存实发 HTTP 正文、响应和校验和。该验证只验参数交接及相应 typed 输出；摘要激活、后继消费、语义保真、Graphiti／LangExtract 业务集成及完整 LongDS 不由这两次调用证明。归档为 `.tmp/minimax-thinking-low-20261023/`，结果另登记评测盘点。

已按原计划完成两次实际请求，最终 HTTP 正文均为 `adaptive + low`，typed 输出 2/2 合法；完整历史摘要在原 8,192 上限内返回正文，未发生参数冲突或截断。候选前容量检查拒绝已解除，受管字段覆盖仍被拒绝；Graphiti 工厂、LangExtract 参数构造及直接回答参数已核对，独立评审发现的图片附件描述遗漏已补齐并复核关闭。该次验证覆盖当时的主路径、摘要、Graphiti 和 LangExtract。该轮构造检查的覆盖范围见评测记录。实际成本、时延与边界由[评测盘点](evals/02-current-case-inventory.md#2026-10-23-minimax-统一思考与-low-验证)拥有。

2026-09-26 曾按用户要求统一切换到 MiMo v2.6 Flash，后续使用 MiMo Token Plan 接口，单请求等待时间为 480 秒。相关历史
[DeepSeek 对照](evals/02-current-case-inventory.md#thinking-与输出额度的隔离诊断)保留原配置身份。
截至 2026-09-29，当前使用的 [MiMo Chat Completions API](https://mimo.mi.com/docs/en-US/api/chat/openai-api) 对该模型只公布 `thinking.type=enabled|disabled`，没有思考强度档位或 `reasoning_effort` 参数。[MiMo Responses API](https://mimo.mi.com/docs/en-US/api/chat/responses) 虽接受 `reasoning.effort` 的 `none`、`minimal`、`low`、`medium`、`high` 等值，官方明确说明 `none` 关闭思考，其余有效值当前均以相同方式开启思考，不能调节实际强度；`max_completion_tokens` 只限制思考与正文的总输出量。本轮研究验证维持现有 `enabled` 配置。
诊断输出额度独立声明，不通过 `extra_body` 覆盖调用方的 typed 输出预算。已有应用进程需
重新加载配置才能使用切换后的模型；配置不代表所有生成式 Adapter 已通过真实集成验收。
正式 Conversation 意图识别及其既有修订请求共用 32,768 输出上限，Action/Final 调用方也指定 32,768，额度均包含思考与正文；具体构造和职责见[核验专题](topics/verification-and-completion.md)。这些额度修正用于避免已复现的思考截断，不代表完整链路预算或答案质量已验收。正式入口的预算诊断和独立组件请求分别记录于[连续链路证据](evals/02-current-case-inventory.md#mimo-thinking-连续链路与意图输出预算)与[MiMo thinking 组件诊断](evals/02-current-case-inventory.md#mimo-thinking-成文与对话反问诊断)，不能混算。

旧后台调查路径在正式 20 样本中为 `0/20 delivered`，且没有证明独立生命周期不可替代的
需求 baseline，因此相关服务、队列和配置已经撤回。当前 Conversation 同类研究请求重跑也为
`0/20 delivered`；这是独立的执行资源选择与答案质量缺口，不能通过恢复旧后台循环处理。
`PERSONAL_AGENT_GPT_RESEARCHER_A2A_MAX_SEARCH_RESULTS` 继续保持为 1，后续调整必须先建立新的
单变量 baseline 与 target。

`STRUCTURED_*` 也是相邻 GPT Researcher `docker-compose.deepseek.yml` 的唯一配置源；通过
`docker compose --env-file ../personalAgent/.env` 注入，不复制令牌。OpenAI SDK transport
不做隐式 retry，`*_MAX_RETRIES` 由 typed model-operation decorator 唯一执行；流式响应
在出现部分输出后不会自动重放。release E2E 默认使用
`PERSONAL_AGENT_E2E_MODEL_PROFILE=configured` 和 120 秒单请求 timeout。

默认值（不设环境变量时）：
- 所有生成式 Adapter：`mimo-v2.6-flash`

可选调参：

```env
PERSONAL_AGENT_OPENAI_TIMEOUT_SECONDS=30
PERSONAL_AGENT_OPENAI_MAX_RETRIES=2
```

## Web 搜索配置

`web_search` 工具的生产默认 Provider 是 `anysearch`，使用通用且唯一的
`PERSONAL_AGENT_WEB_SEARCH_*` 凭据：

```env
PERSONAL_AGENT_WEB_SEARCH_PROVIDER=anysearch
PERSONAL_AGENT_WEB_SEARCH_API_KEY=your_anysearch_api_key
PERSONAL_AGENT_WEB_SEARCH_BASE_URL=https://api.anysearch.com
PERSONAL_AGENT_WEB_SEARCH_TIMEOUT_MS=60000
PERSONAL_AGENT_URL_CAPTURE_PROVIDER=builtin
```

Provider 由 Composition Root 静态绑定，不做运行时 fallback；AnySearch Adapter 使用
`POST /v1/search`、Bearer API Key 和结构化 `data.results`；SerpAPI Adapter 仅保留为显式
历史/对照配置，已移除 Firecrawl Web Search Adapter。
`PERSONAL_AGENT_URL_CAPTURE_PROVIDER` 独立决定 URL 正文读取使用 `firecrawl` 还是 `builtin`；
它是一个单值绑定，不会在执行失败后自动切换 Provider。未显式设置时，有 Firecrawl key 的
环境解析为 `firecrawl`，否则解析为 `builtin`。

## MCP 工具接入

启用且声明工具映射的 Server 由 `AgentService` 连接。必需工具缺失或名称冲突会拒绝启动。服务结束会关闭所持连接和本地 stdio 进程。stdio Server 中途退出时，重启宿主以重新装配。详细责任见[连接生命周期 ADR](adr/0051-mcp-client-lifecycle.md)。

需要人工审批的普通 MCP 操作，在工具映射上声明 `requires_confirmation` 和 `approval_visible_arguments`。后者列出允许在卡片上展示完整值的参数名。举例，采购映射可配置 `{"remote_name":"place_order","business_effect":"write","requires_confirmation":true,"approval_visible_arguments":["item","quantity","total_usd"]}`。部署方应选择适合用户查看的业务字段。实际调用含未列出的参数或当前渠道无法受理决定时，工具预检拒绝派发。批准后 Runtime 使用原命令及其摘要复核绑定，再执行。[会话审批契约](adr/0077-conversation-user-interactions.md)

GitHub MCP 有一组一等配置，适合默认启用官方 Docker stdio server 的只读仓库能力：

```env
PERSONAL_AGENT_GITHUB_MCP_ENABLED=true
GITHUB_PAT=your_github_personal_access_token_here
PERSONAL_AGENT_GITHUB_MCP_TOKEN_ENV=GITHUB_PAT
PERSONAL_AGENT_GITHUB_MCP_TOOLS=search_code,get_file_contents,search_repositories
```

启用后会注册：

- `mcp__github__search_code`：搜索 GitHub 仓库代码。
- `mcp__github__get_file_contents`：读取 GitHub 仓库文件内容。
- `mcp__github__search_repositories`：搜索 GitHub 仓库。

这些工具都声明为 `public_agent`、`low` 风险、`external_network`、`github:repo:read`，并通过 ToolGateway 统一执行审计、超时、重试和限流。默认 Docker 启动参数会传入 `GITHUB_READ_ONLY=1`，避免暴露 issue/PR/文件写入类工具。

同时，每个 GitHub MCP mapping 会注册一份 `MCPCapability`：

| Tool | semantic_domains | resource_types | operations | trust / credential / egress / attestation |
| --- | --- | --- | --- | --- |
| `mcp__github__search_code` | `codebase` | `repository`, `file`, `code` | `search` | `scoped` / `delegated_token` / `content` / `pinned` |
| `mcp__github__get_file_contents` | `codebase`, `docs` | `repository`, `file` | `read` | `scoped` / `delegated_token` / `content` / `pinned` |
| `mcp__github__search_repositories` | `codebase`, `repository_discovery` | `repository` | `search` | `scoped` / `delegated_token` / `content` / `pinned` |

Notion MCP 也有一组一等配置，默认只映射 personal knowledge 只读能力：

```env
PERSONAL_AGENT_NOTION_MCP_ENABLED=true
NOTION_TOKEN=your_notion_integration_token_here
PERSONAL_AGENT_NOTION_MCP_TOKEN_ENV=NOTION_TOKEN
PERSONAL_AGENT_NOTION_MCP_TOOLS=API-post-search,API-retrieve-page-markdown
PERSONAL_AGENT_E2E_NOTION_PAGE_ID=<explicit non-sensitive test page id>
PERSONAL_AGENT_E2E_NOTION_EXPECTED_TEXT=PERSONAL_AGENT_NOTION_E18_MARKER
```

启用后会注册：

- `mcp__notion__api_post_search`：搜索当前 Notion integration 授权可见的页面和 data source。
- `mcp__notion__api_retrieve_page_markdown`：读取指定 Notion 页面 Markdown 正文。

默认 stdio 命令是 `npx -y @notionhq/notion-mcp-server`。这些工具都声明为 `public_agent`、`low` 风险、`external_network`、`notion:personal knowledge:read`，并通过 ToolGateway 统一执行审计、超时、重试和限流。当前 preset 不映射 `update-page-markdown`、`move-page`、评论、data source 更新等写操作；这些能力应作为单独 workflow 接入，并声明中高风险、确认和幂等策略。

每个 Notion MCP mapping 也会注册一份 `MCPCapability`：

| Tool | semantic_domains | resource_types | operations | trust / credential / egress / attestation |
| --- | --- | --- | --- | --- |
| `mcp__notion__api_post_search` | `personal_knowledge`, `docs` | `page`, `data_source` | `search` | `scoped` / `delegated_token` / `content` / `pinned` |
| `mcp__notion__api_retrieve_page_markdown` | `personal_knowledge`, `docs` | `page` | `read` | `scoped` / `delegated_token` / `content` / `pinned` |

`PERSONAL_AGENT_MCP_SERVERS` 接收一个 JSON 对象。每个启用的服务先握手并发现完整工具目录，随后只发布 `tools` 允许列表中的远端工具。映射填写 `remote_name` 和部署治理字段。调用名由服务标识和远端原名生成，描述以及输入与输出 Schema 来自服务发现。

| 字段 | 含义 |
| --- | --- |
| `required` | 默认 `true`，首次发现失败即拒绝启动。可选服务失败时，其目录暂不可用，其余服务继续。 |
| `tool_loading` | 默认 `eager`。设置为 `on-demand` 时，模型先按 Step Context 中的目录选择准确名称，从下一步起可调用。 |
| `business_effect` | `read`、`write` 或 `may_write`。默认 `may_write`。 |
| `concurrency` 和 `retry_safe` | 默认 `exclusive` 和 `false`。经确认的读取可分别声明 `parallel` 和允许重试，实际重试次数来自 `max_retries`。 |
| `side_effects`、`allowed_domains` 和 `permission_scope` | 声明出网等副作用、允许域名和业务权限。 |
| `output_schema` | 可选业务消费约束。远端声明的 `outputSchema` 先独立校验。 |

`http` 使用 `endpoint`、`headers` 或 `authorization`。支持 Streamable HTTP 响应和服务协商的通知订阅。`stdio` 使用 `command`、`args` 和显式 `env`。子进程仅继承启动所需环境和显式绑定变量，例如 `${GITHUB_PAT}`。发现通知会暂停对应服务的新派发，完整目录刷新后恢复。断线会在原宿主内重新握手。

普通工具只需映射和治理字段。参与业务等价选择的工具还须一并填写 `semantic_domains`、`resource_types`、`operations`、`trust_level`、`credential_mode`、`data_egress_class`、`attestation_status`、`freshness_profile`、`output_contract`、`evidence_contract` 和 `failure_semantics`。

使用通用配置接入 GitHub 只读工具的示例。

```env
GITHUB_PAT=your_github_personal_access_token_here
PERSONAL_AGENT_MCP_SERVERS={"enabled":true,"servers":[{"server_id":"github","transport":"stdio","command":"docker","args":["run","-i","--rm","-e","GITHUB_PERSONAL_ACCESS_TOKEN","-e","GITHUB_READ_ONLY","ghcr.io/github/github-mcp-server"],"env":{"GITHUB_PERSONAL_ACCESS_TOKEN":"${GITHUB_PAT}","GITHUB_READ_ONLY":"1"},"tools":[{"remote_name":"search_code","business_effect":"read","concurrency":"parallel","retry_safe":true,"permission_scope":"github:repo:read","side_effects":["external_network"],"allowed_domains":["github.com"]},{"remote_name":"get_file_contents","business_effect":"read","concurrency":"parallel","retry_safe":true,"permission_scope":"github:repo:read","side_effects":["external_network"],"allowed_domains":["github.com"]}]}]}
```

部署时配置中的工具名和路径授权应与当前目录及业务入口一致。工作区确认接入见 [MCP 工作区配置](mcpDesign/README.md#523-工作区变更确认与接续)。

## GPT Researcher A2A 配置

本工程可把已部署的 `gpt-researcher` A2A JSON-RPC 后端注册为外部 Agent `gpt_researcher`，由 AgentGateway 治理 AgentRun / AgentEvent / AgentArtifact。后端必须同时加载基础 Compose 与 Provider 覆盖，避免回落到 `gpt-researcher/.env` 中的另一套模型配置：

```powershell
docker compose --env-file ..\personalAgent\.env `
  -f docker-compose.a2a.yml `
  -f docker-compose.deepseek.yml `
  up -d --no-build
```

容器内监听 `8001`，当前宿主端口为 `18001`：

```text
Agent Card: http://127.0.0.1:18001/.well-known/agent-card.json
A2A JSON-RPC: http://127.0.0.1:18001/a2a
```

personalAgent 侧配置：

```env
PERSONAL_AGENT_GPT_RESEARCHER_A2A_ENABLED=false
PERSONAL_AGENT_GPT_RESEARCHER_A2A_ENDPOINT=http://127.0.0.1:18001/a2a
PERSONAL_AGENT_GPT_RESEARCHER_A2A_AGENT_CARD_URL=http://127.0.0.1:18001/.well-known/agent-card.json
PERSONAL_AGENT_GPT_RESEARCHER_A2A_TIMEOUT_SECONDS=240
PERSONAL_AGENT_GPT_RESEARCHER_A2A_REPORT_TYPE=research_report
PERSONAL_AGENT_GPT_RESEARCHER_A2A_REPORT_SOURCE=web
PERSONAL_AGENT_GPT_RESEARCHER_A2A_TONE=Objective
PERSONAL_AGENT_GPT_RESEARCHER_A2A_MAX_SEARCH_RESULTS=1
PERSONAL_AGENT_GPT_RESEARCHER_A2A_MAX_CONCURRENT_RUNS=4
```

启用后，GPT Researcher 作为 Agent capability 注册并进入 Conversation 的能力投影。模型提出委派动作，Application 校验参数与预算，AgentGateway 执行授权和外部调用；父级消费子级 Artifact 后按自身交付契约综合。当前链路见 [GPT Researcher A2A](workflow/gpt-researcher-a2a-workflow.md)。

父级对话使用[对话运行预算](#对话运行预算)，与外部研究服务的单次请求 timeout 分开配置；提高父级预算不保证子级成功或最终答案正确。

GPT Researcher 的 OpenAI 兼容客户端把单次请求限制为 60 秒，并允许一次 SDK 重试。该限制只能约束单次服务提供方长尾；一次研究包含多个模型阶段，因此仍可能超过父任务的授权预算。历史 20 样本为 `10/20 delivered`；2026-08-27 当前同配置组只有 `2/20 delivered`，包含 11 次子级超时和 7 次子级完成但父级未交付。该配置不得表述为稳定上线，也不得把问题简化为统一增加到 240 秒。

A2A 入口在构造 GPT Researcher 时绑定一个确定性的通用研究角色，不再额外调用模型生成展示名称和角色 Prompt；普通 GPT Researcher 入口仍保留原有自动角色选择。同任务 MiMo 诊断由 240.14 秒超时改善为 96.26 秒完成并生成两个官方来源组，但完整内容 grader 与 usage 契约仍未通过，因此该配置只关闭角色输出兼容问题，不代表研究能力已经稳定上线。

## Firecrawl 配置

Firecrawl 仅作为可选的 URL 正文读取 Provider，不再提供 Web Search：

```env
FIRECRAWL_API_KEY=your_firecrawl_key
FIRECRAWL_BASE_URL=https://api.firecrawl.dev
FIRECRAWL_TIMEOUT_MS=60000
PERSONAL_AGENT_URL_CAPTURE_PROVIDER=firecrawl
```

生产配置使用 `PERSONAL_AGENT_URL_CAPTURE_PROVIDER=builtin`；若显式选择 Firecrawl，
它只改变 URL 正文读取；`web_search` 由独立的 `PERSONAL_AGENT_WEB_SEARCH_*` 绑定。

## 飞书补充配置

```env
PERSONAL_AGENT_FEISHU_USE_DEFAULT_USER=true  # 飞书用户未映射时是否回退到默认用户
```

## Web 鉴权与来源

`PERSONAL_AGENT_WEB_OWNER_KEY` 仅在启动 Web 时必填。管理 Key 可选，与 owner Key 必须不同。此配置在进程启动时读取，修改 Key 后重启。重启使浏览器重新登录，已提交记录按实例保留。

```dotenv
PERSONAL_AGENT_WEB_OWNER_KEY=
# PERSONAL_AGENT_WEB_ADMIN_KEY=
# PERSONAL_AGENT_WEB_ORIGINS=http://127.0.0.1:8000,http://localhost:8000
# PERSONAL_AGENT_WEB_DEV_ORIGIN=http://localhost:3000
PERSONAL_AGENT_RATE_LIMIT_REQUESTS=60
PERSONAL_AGENT_RATE_LIMIT_WINDOW_SECONDS=60
```

`PERSONAL_AGENT_WEB_ORIGINS` 以逗号分隔，包含协议、主机和有效端口。远程地址必须使用 HTTPS。仅在使用本机 Vite 代理时声明 `PERSONAL_AGENT_WEB_DEV_ORIGIN`。[部署与反向代理](deploy.md#5-启动后端)

## LangSmith 可观测性

LangSmith 默认关闭。开启后，运行时会把项目配置桥接到 LangSmith 标准环境变量，并在 entry 执行入口创建 trace context。

```env
PERSONAL_AGENT_LANGSMITH_ENABLED=false
PERSONAL_AGENT_LANGSMITH_PROJECT=personal-agent-dev
PERSONAL_AGENT_TRACE_UPLOAD_INPUTS=false
PERSONAL_AGENT_TRACE_SAMPLE_RATE=1.0
LANGSMITH_API_KEY=
LANGSMITH_ENDPOINT=https://api.smith.langchain.com
LANGSMITH_WORKSPACE_ID=
```

说明：

- `PERSONAL_AGENT_LANGSMITH_ENABLED=true` 后才会启用 tracing。
- `LANGSMITH_API_KEY` 为 LangSmith API key。
- `PERSONAL_AGENT_LANGSMITH_PROJECT` 会写入 `LANGSMITH_PROJECT`。
- `LANGSMITH_ENDPOINT` 默认使用 LangSmith SaaS endpoint。
- `LANGSMITH_WORKSPACE_ID` 仅在 LangSmith API key 关联多个 LangSmith workspace 时需要；这是外部产品契约，
  不是本系统的资源可见性层。
- `PERSONAL_AGENT_TRACE_SAMPLE_RATE` 控制 entry trace 采样率，`1.0` 表示全量，`0` 表示不上传。
- `PERSONAL_AGENT_TRACE_UPLOAD_INPUTS=false` 时，LLM wrapper 只向 LangSmith 上传脱敏摘要：
  prompt 名称和版本、模型参数、消息数量/角色/字符数、工具名称、延迟、输出长度和 token usage；
  不上传消息正文、模型输出正文或工具参数。
- `PERSONAL_AGENT_TRACE_UPLOAD_INPUTS=true` 时，允许上传 wrapper 的完整输入输出，可能包含用户原文、
  prompt、检索上下文和模型输出，仅建议用于经过授权的开发环境或非敏感测试数据。

该开关不等于关闭 tracing，也不控制采样。是否启用 LangSmith 由
`PERSONAL_AGENT_LANGSMITH_ENABLED` 决定，采样比例由 `PERSONAL_AGENT_TRACE_SAMPLE_RATE` 决定。
生产环境建议保持 `PERSONAL_AGENT_TRACE_UPLOAD_INPUTS=false`。

结构化模型调用通过 composition root 注入观测装饰器，Conversation 组件不读取该开关。该策略不能保证覆盖第三方库自动产生的全部 trace，
也不能覆盖尚未迁移到统一 Model Client 的旧 LLM 路径。其他 trace metadata 中不要放用户正文、URL token、
文件内容或密钥。
完整边界见 [可观测与治理边界](topics/observability-governance.md#2-llm-trace-脱敏策略)。

## PostgreSQL 与遗留 Checkpoint 配置

```env
PERSONAL_AGENT_POSTGRES_URL=postgresql://postgres:postgres@127.0.0.1:15432/personal_agent?sslmode=disable
```

说明：

- Tool governance 和 Agent run 共享该 PostgreSQL 连接，各自拥有记录与恢复语义；
- 普通 Conversation 通过 `SqliteInteractionJournal` 使用 `conversation_journal/sessions.sqlite3` 和同目录下的模型原件。
- 数据库仍可能包含历史 LangGraph checkpoint/迁移表；它们用于旧数据与运维兼容，不定义当前
  Conversation 主链；
- `scripts/export_thread_checkpoints.py` 只用于历史 checkpoint 诊断，不能作为当前 Interaction
  恢复证据。
## 应用内 Research 退役

一次性与订阅研究的专用配置、LangExtract 配置和后台调度已退役。独立委派仍使用 [GPT Researcher A2A 配置](#gpt-researcher-a2a-配置)，网页工具仍使用各自的网络配置。[退役决定](adr/0062-remove-research-tools.md)
