# 环境变量

`PERSONAL_AGENT_CONVERSATION_TOOLS` 配置 Conversation 的[工具组](context/local-tools.md#conversation-工具组配置)。未设置时保留各入口原有的工具可用范围。

`PERSONAL_AGENT_SKILL_ROOT` 指向部署打包技能的只读根目录，适用于该服务实例。仓库内置技能目录为 `src/personal_agent/bundled_skills`。显式配置 `PERSONAL_AGENT_CONVERSATION_TOOLS` 时通过 `skills` 组启用加载。`PERSONAL_AGENT_SKILL_SCOPES` 是可选 JSON，`users` 条目用 `principal` 和绝对路径 `home` 绑定用户级目录，`projects` 条目用 `principal`、`session_id` 和绝对路径 `root` 绑定工程级目录。两类路径下面都使用 `.dsh/skills/<name>/SKILL.md` 或 `.agents/skills/<name>/SKILL.md`。配置和技能包在进程启动时读取。[技能发现和加载](context/skill.md)

例如把 `local:alice` 的个人技能供她跨会话使用，并为 `pdf-project` 会话追加一个工程目录，可在 `.env` 中配置：

```dotenv
PERSONAL_AGENT_SKILL_SCOPES='{"users":[{"principal":{"tenant_id":"local","user_id":"alice"},"home":"C:/Users/alice"}],"projects":[{"principal":{"tenant_id":"local","user_id":"alice"},"session_id":"pdf-project","root":"D:/projects/pdf"}]}'
```

`PERSONAL_AGENT_CONVERSATION_GOAL_MODE` 默认 `enabled`。设为 `disabled` 时，授权工具按各自准入规则提供。由于现有回答核验消费已接纳 Goal，该部署须将 `features.answer_verification` 设为 `false`。切换模式使用新进程和新会话，恢复沿用原模式。[Goal 装配规格](optimization/to_verify/analysis-goal-maintenance.md#goal-模块的可选装配)

部署可通过 `PERSONAL_AGENT_ANSWER_RESULT` 的 JSON 配置开启回答测试模式，例如 `{"test_mode":true}`；默认 `false`，且只接受 `test_mode` 字段。目标和回答核验由 [`config/feature_flags.toml`](../config/feature_flags.toml) 的 `features.goal_verification`、`features.answer_verification` 控制，默认均开启。`PERSONAL_AGENT_FEATURE_FLAGS_CONFIG` 可指定另一份 TOML；未指定时从进程工作目录的 `config/feature_flags.toml` 读取。文件缺失、格式错误、未知键、缺项或非布尔值时启动失败。

开关在进程启动时读取，经 Runtime 注入并在 Journal 的运行及对话边界绑定。修改配置后使用新进程和独立会话；恢复不能切换实验臂。关闭核验不生成通过事实，不提供完整核验或发布资格；两类核验的适用范围、关闭语义和比较条件由[实验组 1](evals/feature-flag-experiments.md)拥有，决定见 [ADR 0050](adr/0050-verification-feature-flags.md)。

参考 [.env.example](../.env.example)。

## 基础配置

```env
PERSONAL_AGENT_DATA_DIR=./data
PERSONAL_AGENT_LOG_LEVEL=INFO
PERSONAL_AGENT_ACTION_DIAGNOSTICS_REVEAL_FIELD_NAMES=false
PERSONAL_AGENT_DEFAULT_USER=default
PERSONAL_AGENT_GRAPHITI_URI=bolt://localhost:7687
PERSONAL_AGENT_GRAPHITI_USER=neo4j
PERSONAL_AGENT_GRAPHITI_PASSWORD=password
PERSONAL_AGENT_GRAPHITI_GROUP_PREFIX=personal-agent
PERSONAL_AGENT_GRAPH_SEARCH_STRATEGY=hybrid_rrf
PERSONAL_AGENT_GRAPH_SEARCH_LIMIT=10
PERSONAL_AGENT_GRAPH_SEARCH_CITATION_LIMIT=20
PERSONAL_AGENT_POSTGRES_URL=postgresql://postgres:postgres@127.0.0.1:15432/personal_agent?sslmode=disable
PERSONAL_AGENT_FEISHU_ENABLED=false
FEISHU_APP_ID=cli_xxx
FEISHU_APP_SECRET=xxx
FEISHU_BASE_URL=https://open.feishu.cn
```

说明：

- `PERSONAL_AGENT_POSTGRES_URL` 为必填项。Personal Knowledge/知识、Review、受治理执行、
  Research、worker queue 等各自通过生产 Store 使用 Postgres。普通 Conversation
  的 Turn 修订和模型原件保存在 `PERSONAL_AGENT_DATA_DIR/conversation_journal`。
- `uploads/` 仍用于保存原始上传文件；数据库保存其引用及提取后的知识内容。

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

## 通用 Bash 执行许可

`PERSONAL_AGENT_BASH_EXECUTION_CONFIG` 指向通过 `BashExecutionDeploymentConfig` 校验的部署 JSON。文件包含 `authorization`，许可限定主体、会话和执行额度，随服务装配生效。撤销许可时停止原服务实例，更新配置后再启动。共享工作区还绑定具名 MCP 服务和同一宿主的可写目录。Bash 由 Linux 上的 `bwrap` 执行。Windows 上可在 WSL2 中启动 Agent。

独立任务可在 `retain_task_workspace: true` 的许可上启用 `persistent_bash: true`。同一任务内的 Bash 进程和临时文件可跨轮复用，工作区关闭或服务关停时结束持久进程。旧的部署文件须移除 `expires_at` 后用于新会话，封存轮次和检查点继续使用其原版本。

匹配许可的对话取得 `bash` 并聚合历轮已消费额度。它与 `PERSONAL_AGENT_RETRIEVAL_EXPERIMENT_CONFIG` 互斥。检索实验环境可基于其既有部署身份装配本机 Bash。工作区及执行契约见 [Bash 沙箱决定](adr/0056-bash-workspace.md#linux-原生沙箱迁移)。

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

## Review Digest 飞书触达配置

Review Digest 使用数据库订阅表；环境变量用于 CLI 或 FastAPI startup 将配置型目标初始化为订阅。字段与投递行为见 [Review Digest](review-digest.md)。

```env
PERSONAL_AGENT_REVIEW_DIGEST_ENABLED=false
PERSONAL_AGENT_REVIEW_DIGEST_USER_ID=default
PERSONAL_AGENT_REVIEW_DIGEST_FEISHU_CHAT_IDS=oc_xxx,oc_yyy
PERSONAL_AGENT_REVIEW_DIGEST_TIME=09:00
PERSONAL_AGENT_REVIEW_DIGEST_TIMEZONE=Asia/Shanghai
PERSONAL_AGENT_REVIEW_DIGEST_SCHEDULER_ENABLED=false
PERSONAL_AGENT_REVIEW_DIGEST_SCHEDULER_TICK_SECONDS=60
```

- `PERSONAL_AGENT_REVIEW_DIGEST_ENABLED=true` 后，`review-digest` job 会从配置生成飞书订阅目标。
- `PERSONAL_AGENT_REVIEW_DIGEST_FEISHU_CHAT_IDS` 是飞书会话 ID 列表，多个用逗号分隔。
- `PERSONAL_AGENT_REVIEW_DIGEST_USER_ID` 决定读取哪个用户的长期知识和复习卡。
- `PERSONAL_AGENT_REVIEW_DIGEST_TIME` / `TIMEZONE` 描述订阅调度语义；当前 CLI job 不自行常驻调度，应用内 scheduler 或外部触发器都应调用内部 job 入口。
- `PERSONAL_AGENT_REVIEW_DIGEST_SCHEDULER_ENABLED=true` 时，FastAPI 进程启动应用内 scheduler，按订阅时间 tick 并调用内部 job。
- `PERSONAL_AGENT_REVIEW_DIGEST_SCHEDULER_TICK_SECONDS` 控制应用内 scheduler tick 间隔，最小按 10 秒处理。

手动触发一次内部 job：

```bash
uv run personal-agent review-digest
```

也可以覆盖本次发送目标：

```bash
uv run personal-agent review-digest --user-id default --chat-id oc_xxx
```

cron / systemd timer / K8s CronJob 可以周期性调用同一个内部 job，例如每分钟唤醒一次；业务幂等由 `digest_deliveries` 的 `subscription_id + digest_date` 保证：

```cron
* * * * * cd /path/to/personalAgent && uv run personal-agent review-digest
```

飞书内也可以直接管理当前会话订阅：

- `订阅简报`
- `取消订阅简报`
- `简报时间 08:30`

## 知识缺口主动追问

知识缺口追问是 Review Digest 之上的主动能力：后台检测知识孤岛与潜在矛盾，按独立时间主动向用户提问。复用 Review Digest 的飞书订阅目标，但调度时间独立（默认 20:00，与日报错开）。详见 [proactive-knowledge-loop.md](proactive-knowledge-loop.md)。

```env
PERSONAL_AGENT_KNOWLEDGE_GAP_ENABLED=false
PERSONAL_AGENT_KNOWLEDGE_GAP_TIME=20:00
PERSONAL_AGENT_KNOWLEDGE_GAP_SCHEDULER_ENABLED=false
PERSONAL_AGENT_KNOWLEDGE_GAP_SCHEDULER_TICK_SECONDS=300
PERSONAL_AGENT_KNOWLEDGE_GAP_MAX_GAPS=3
PERSONAL_AGENT_KNOWLEDGE_GAP_MIN_DEGREE=1
PERSONAL_AGENT_KNOWLEDGE_GAP_RECENT_NOTE_LIMIT=30
```

- `PERSONAL_AGENT_KNOWLEDGE_GAP_ENABLED=true` 启用检测；`SCHEDULER_ENABLED=true` 时 FastAPI 进程启动应用内 runner。
- `MAX_GAPS` 限制单次提问条数，避免打扰用户。
- `MIN_DEGREE` 是判定知识孤岛的图谱连接度阈值；`RECENT_NOTE_LIMIT` 是矛盾检测扫描的最近笔记数。
- 同日去重由 `knowledge_gap_deliveries` 表的 `gap:{subscription_id}:{date}` 主键保证，跨进程重启幂等。
- 提问措辞在 `OPENAI_*` 配置可用时经 LLM 改写，否则使用确定性模板。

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
PERSONAL_AGENT_GRAPHITI_LLM_BASE_URL=${STRUCTURED_BASE_URL}
PERSONAL_AGENT_GRAPHITI_LLM_API_KEY=${STRUCTURED_API_KEY}
PERSONAL_AGENT_GRAPHITI_LLM_MODEL=${STRUCTURED_MODEL}
PERSONAL_AGENT_GRAPHITI_LLM_SMALL_MODEL=${STRUCTURED_MODEL}
PERSONAL_AGENT_EXTRACT_BASE_URL=${STRUCTURED_BASE_URL}
PERSONAL_AGENT_EXTRACT_API_KEY=${STRUCTURED_API_KEY}
PERSONAL_AGENT_EXTRACT_MODEL=${STRUCTURED_MODEL}
```

`STRUCTURED_*` 是生成式模型的 canonical 配置。直接回答、结构化决策、Graphiti 生成、
LangExtract 在没有显式 Adapter override 时均从这里解析；当前部署统一使用
`MiniMax-M3.1-Flash`，使用既有中国区订阅端点 `https://api.minimax.cn/v1` 和 `adaptive + medium`。凭据别名须写在对应定义之后，以便 dotenv 展开。Embedding 单独使用 `EMBEDDING_*` / `OPENAI_EMBEDDING_MODEL`。

### Prompt 语言与独立 LongDS 评分

`PERSONAL_AGENT_PROMPT_LANGUAGE=zh` 为默认，`en` 选择完整英文资源；Root 显式装配不可变 Catalog，重建 Runtime 后生效。新增语言只扩展资源注册，业务调用方不按语言分支。资源失配或英文缺元数据说明时拒绝，不能静默混回中文。用户题面、历史回答和执行事实不翻译。

LongDS 通过 `LONGDS_JUDGE_*` 独立装配评分器。默认使用中国区 MiniMax 接口的 `MiniMax-M3.1-Flash`，思考档位为 `adaptive + medium`，凭据引用 `MINIMAX_API_KEY`。输出额度、超时和容量见 [.env.example](../.env.example)。

变更模型或端点后，使用 LongDS 官方评分 Prompt 对标准答案和已确认的错误答案重新验证。对照双方使用同一份通过验证的评分配置，历史分数保留原评分器身份。评分归档记录实际请求参数和端点摘要，凭据保存在本地环境。

### Provider 选择与参数绑定

`STRUCTURED_PROVIDER` 内置 `minimax`、`mimo`、`deepseek`、`openai_compatible`，也接受已注册策略的 ID（小写字母开头，其后为小写字母、数字、下划线或连字符）。省略时按官方精确 hostname 识别；自定义代理域名应显式声明实际 provider。显式声明与已知官方域名冲突时拒绝加载，未注册 ID 在策略装配时拒绝。扩展入口见[架构组合](architecture/cross-cutting.md#2-模型调用的实际组合)。`PERSONAL_AGENT_LLM_PROVIDER` 是既有回答入口配置，不承担这个协议选择职责。修改配置后重建 Runtime，正在进行的原生工具历史和恢复仍绑定原 host/model。

默认生成消费者继承 canonical 配置。以下可选参数分别属于独立的实际 endpoint/model 绑定；同一绑定下只有未设置的值才继承，`{}` 清空附加参数，非法 JSON 或非对象直接拒绝：

| 消费者 | 显式 provider | 独立附加参数 |
| --- | --- | --- |
| 普通文本、工具与图片 | `OPENAI_PROVIDER` | `OPENAI_EXTRA_BODY` |
| Graphiti | `PERSONAL_AGENT_GRAPHITI_LLM_PROVIDER` | `PERSONAL_AGENT_GRAPHITI_LLM_EXTRA_BODY` |
| LangExtract | `PERSONAL_AGENT_EXTRACT_PROVIDER` | `PERSONAL_AGENT_EXTRACT_EXTRA_BODY` |

覆盖 endpoint 或主模型后不继承另一绑定的 `STRUCTURED_EXTRA_BODY`。当 Client 的 `model_override` 选择不同模型时，使用该模型自己的服务方默认值。调用方显式 effort 高于当前绑定的部署默认。附加参数不能覆盖 model、messages、tools、输出额度、采样等受管字段。

MiniMax/MiMo 的输出额度投影为 `max_completion_tokens`，DeepSeek 使用 `max_tokens`；数值及省略额度的语义保持。MiniMax 当前 M3.1 Flash 使用 `adaptive` 和 `low/medium/high/xhigh/max`，不支持关闭思考；MiMo Chat Completions 使用 `enabled/disabled`，不接受没有官方契约的 effort 档位；DeepSeek 的档位与思考模式按其独立策略校验。结构化输出方式仍由 `STRUCTURED_OUTPUT_TRANSPORT` 明确配置。实现与验证边界见[策略重构记录](optimization/completed/model-provider-extensibility.md)。

从 MiniMax 切到已内置的 MiMo 时，更新 canonical 的 `STRUCTURED_PROVIDER=mimo`、`STRUCTURED_BASE_URL`、`STRUCTURED_API_KEY`、`STRUCTURED_MODEL`，把 `STRUCTURED_EXTRA_BODY` 改成该模型支持的参数，例如 `{"thinking":{"type":"enabled"}}`，删除 MiniMax 的 effort。核对独立 `OPENAI_*`、Graphiti、LangExtract 覆盖值以及绑定 host/model 的容量声明，再重建 Runtime。策略随配置自动切换，已有消费者不修改代码；正在运行的任务仍使用原身份。

主 `StructuredModelClient` 链路继续显式选择 `json_object`。`JsonObjectStructuredAdapter` 将 Pydantic Schema 作为实例语言的版本化 system
instruction 提供给模型，Runtime 随后执行同一 Pydantic 校验；首次校验失败时只允许一次完整重写，
不会自动降级到 `json_schema` 或 plain text。`json_schema` 仍作为其他明确支持原生 strict Schema
的 Provider capability profile 保留，必须由部署显式选择。

2026-10-27按用户要求切换过MiMo Flash；2026-10-28又按用户要求切回`MiniMax-M3.1-Flash`并重新测试task2，计划由[切回MiniMax](optimization/to_verify/prompt-language-selection.md#12-切回-minimax-后重新执行-task22026-10-28)拥有。沿用现有`STRUCTURED_*`、Provider Policy、OpenAI兼容Adapter及配置装配，不增加生产模块。中国区订阅接口和模型标识按 [MiniMax 官方接入说明](https://platform.minimax.cn/docs/m-plan/other-tools)核对，接口为 `https://api.minimax.cn/v1`。思考沿用2026-10-24已选定的`adaptive + medium`；保留已有请求输出额度、超时和重试策略，容量声明绑定MiniMax host／model；原已核对容量为1,000,000上下文、524,288最大输出，来源为[官方 SDK 文档](https://platform.minimax.cn/docs/api-reference/text-openai-api)和[接口参数](https://platform.minimax.cn/docs/api-reference/text-chat-openai)。独立MiMo Pro评分器及其容量、凭据和有效资格保持。密钥仅放入被Git忽略的本地`.env`，示例和归档不保存密钥。

首次模型切换先核对 `Settings.from_env()` 中主模型、直接回答、Graphiti 和 LangExtract 的解析身份，再用实际 JSON Adapter 做一次真实环境连通性检查：中文输入、最多 4,096 输出 tokens、单次最多 120 秒、零 SDK／服务／结构重试，失败即停止。该检查只验证凭据和结构化调用，不计完整 Product E2E 或长任务成绩。当时发现 `HistoryCompactor` 的关闭思考覆盖与新模型冲突，现按用户后续指令移除该局部政策，统一继承部署参数。

上述连通性检查已通过：一次实际请求返回模型名 `MiniMax-M3.1-Flash`，typed JSON 校验通过、403 tokens、未知零，约 2.23 秒。各生成式 Adapter 的配置身份一致，尚未逐一执行其业务集成；完整长任务没有重跑。配置和响应原件见[切换验证](../.tmp/minimax-switch-20261023/report.json)，当前用例边界由[评测盘点](evals/02-current-case-inventory.md#2026-10-23-minimax-配置切换与真实环境检查)拥有。

### 统一思考参数（2026-10-23）

历史MiniMax档位于2026-10-24按用户要求由 low 调为 medium，thinking.type 保持 adaptive；`.env` 与 `.env.example` 的 canonical STRUCTURED_EXTRA_BODY 同步。同一实际绑定的配置投影继承该档位，独立绑定按上节解析，显式调用参数的既有优先级保持。官方 [SDK 文档](https://platform.minimax.cn/docs/api-reference/text-openai-api)支持 medium；新完整36轮运行的判据、预算、恢复与状态由 [MiniMax medium 的完整36轮验证](optimization/to_verify/verify_results/longds-analysis.md#5-minimax-medium-的完整36轮验证)拥有。下文 low 的接入和2/2实发证据是历史身份，不重标为 medium 验证。

2026-10-23用户要求 MiniMax 部署统一开启思考、深度为 `low`。当时实发请求采用省略深度的默认值，摘要还带 `thinking.type=disabled`；普通回答、Graphiti 和 LangExtract 没有消费 canonical 附加参数，单改 `.env` 不足以实现统一。架构保持现有模型 Port、Adapter、Graphiti 工厂和 LangExtract SDK 包装；`STRUCTURED_EXTRA_BODY` 是唯一部署来源，配置加载器只向现有消费者生成只读配置投影，不新增独立环境变量、路由或服务。

实施顺序：先保存当前源码与既有实际请求；在 `OpenAIConfig`、`LangExtractConfig` 加入外部服务方参数投影并共用原配置解析，Graphiti 工厂直接传同一来源；移除摘要及 Graphiti 的局部关闭思考逻辑；最后更新 SDK 投影和容量检查。主 Adapter 将深度投影到 SDK 原生 `reasoning_effort`，显式请求字段优先于部署默认，MiniMax 沿推荐的 `max_completion_tokens` 传递相同输出额度。当时的附件图片描述也补齐了同源参数传递。该调用随旧附件检查工具退役。已核对安装的 LangExtract：其 SDK 参数构造只传白名单字段，构造函数收到 `extra_body` 并不会发出。因此只在既有 LangExtract 包装中增加明确的 SDK 子类，沿原参数构造点补入服务方扩展及默认深度，显式运行深度仍优先；不修改依赖包或采用运行时 monkey patch。容量检查只追加已核对的 `thinking.type=adaptive`，不放宽受管字段覆盖和非文本载荷拒绝。当时所有调用统一为 `adaptive + low`；当前按同一来源继承 `adaptive + medium`，配置副本与错误反馈不能清空该值；原重试、计量、Prompt、Schema、权限、摘要原件和激活机制保持。

验证先核对真实配置及各 SDK 构造的实际参数，保留候选前拒绝证据；再执行两个完整真实 SDK 阶段：首次 MiniMax 连通性请求和已封存的真实历史摘要请求。前者最多 4,096、后者沿原 8,192 输出上限，最多两次物理发送、500,000 新 tokens、15 分钟；单请求分别 120／480 秒，SDK／服务／格式重试为零，未知用量、截断或任一校验失败即停止。请求保留实际材料，仅调整本次声明的模型配置和等额输出字段投影，保存实发 HTTP 正文、响应和校验和。该验证只验参数交接及相应 typed 输出；摘要激活、后继消费、语义保真、Graphiti／LangExtract 业务集成及完整 LongDS 不由这两次调用证明。归档为 `.tmp/minimax-thinking-low-20261023/`，结果另登记评测盘点。

已按原计划完成两次实际请求，最终 HTTP 正文均为 `adaptive + low`，typed 输出 2/2 合法；完整历史摘要在原 8,192 上限内返回正文，未发生参数冲突或截断。候选前容量检查拒绝已解除，受管字段覆盖仍被拒绝；Graphiti 工厂、LangExtract 参数构造及直接回答参数已核对，独立评审发现的图片附件描述遗漏已补齐并复核关闭。当前主路径、摘要、Graphiti 和 LangExtract 均消费同一配置。该轮构造检查的覆盖范围见评测记录。实际成本、时延与边界由[评测盘点](evals/02-current-case-inventory.md#2026-10-23-minimax-统一思考与-low-验证)拥有。

2026-09-26 曾按用户要求统一切换到 MiMo v2.6 Flash，后续使用 MiMo Token Plan 接口，单请求等待时间为 480 秒。相关历史
[DeepSeek 对照](evals/02-current-case-inventory.md#thinking-与输出额度的隔离诊断)保留原配置身份。
截至 2026-09-29，当前使用的 [MiMo Chat Completions API](https://mimo.mi.com/docs/en-US/api/chat/openai-api) 对该模型只公布 `thinking.type=enabled|disabled`，没有思考强度档位或 `reasoning_effort` 参数。[MiMo Responses API](https://mimo.mi.com/docs/en-US/api/chat/responses) 虽接受 `reasoning.effort` 的 `none`、`minimal`、`low`、`medium`、`high` 等值，官方明确说明 `none` 关闭思考，其余有效值当前均以相同方式开启思考，不能调节实际强度；`max_completion_tokens` 只限制思考与正文的总输出量。本轮研究验证维持现有 `enabled` 配置。
诊断输出额度独立声明，不通过 `extra_body` 覆盖调用方的 typed 输出预算。已有应用进程需
重新加载配置才能使用切换后的模型；配置不代表所有生成式 Adapter 已通过真实集成验收。
正式 Conversation 意图识别及其既有修订请求共用 32,768 输出上限，Action/Final 调用方也指定 32,768，额度均包含思考与正文；Conversation 语义核验调用也指定 32,768；具体构造和职责见[核验专题](topics/verification-and-completion.md)。这些额度修正用于避免已复现的思考截断，不代表完整链路预算或答案质量已验收。正式入口的预算诊断和独立组件请求分别记录于[连续链路证据](evals/02-current-case-inventory.md#mimo-thinking-连续链路与意图输出预算)与[MiMo thinking 组件诊断](evals/02-current-case-inventory.md#mimo-thinking-成文与对话反问诊断)，不能混算。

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
- `OPENAI_EMBEDDING_MODEL`：`BAAI/bge-m3`

可选调参：

```env
PERSONAL_AGENT_LLM_PROVIDER=  # LLM provider，默认 "stub"（仅开发调试用，生产需设 openai）
PERSONAL_AGENT_OPENAI_TIMEOUT_SECONDS=30
PERSONAL_AGENT_OPENAI_MAX_RETRIES=2
```

## Offline Eval 的遗留 Ask 组件配置

下列配置用于仍消费 `Settings.ask` 的独立检索组件与离线 runner。它们不控制当前 Conversation 的最终回答链；实际消费边界见[检索专题](topics/retrieval-reasoning.md)与 [RAG 评测](evals/README.md)。

```env
PERSONAL_AGENT_ASK_RERANKER=heuristic
PERSONAL_AGENT_ASK_GRAPH_PROVIDER=graphiti
PERSONAL_AGENT_ASK_CANDIDATE_ENRICHER=parent_child
PERSONAL_AGENT_ASK_PARENT_CHILD_TOP_N=3
PERSONAL_AGENT_ASK_PARENT_CHILD_MIN_OVERLAP=2
PERSONAL_AGENT_ASK_NEIGHBOR_CHUNK_WINDOW=0
PERSONAL_AGENT_ASK_GRAPH_NOTE_EVIDENCE_MODE=all
PERSONAL_AGENT_ASK_GRAPH_NOTE_EVIDENCE_MIN_OVERLAP=2
PERSONAL_AGENT_ASK_CONTEXT_MAX_ITEMS=12
PERSONAL_AGENT_ASK_CONTEXT_CHAR_BUDGET=5000
PERSONAL_AGENT_ASK_LLM_RERANK_TOP_N=20
PERSONAL_AGENT_ASK_LLM_RERANK_TIMEOUT_SECONDS=20
PERSONAL_AGENT_ASK_LLM_RERANK_MODEL=
```

- `PERSONAL_AGENT_ASK_RERANKER` 当前可选 `heuristic` / `llm`。默认 `heuristic` 保持原有稳定路径；`llm` 会先用启发式召回 top N，再用 strict `json_schema` listwise rerank 重排证据。
- `PERSONAL_AGENT_ASK_GRAPH_PROVIDER` 当前只接受 `graphiti` / `structural` / `hybrid`。
  `graphiti` 使用在线实体关系图谱；`structural` 使用本地 parent-section 结构召回；
  `hybrid` 组合 structural + Graphiti。未知值在配置加载阶段 fail closed，不会静默改绑 Provider。
- `PERSONAL_AGENT_ASK_CANDIDATE_ENRICHER` 当前可选 `parent_child` / `none`。默认 `parent_child` 会在 rerank 前补齐 parent 命中的高相关 child sections，以及 child 命中的 parent。邻近 chunk 默认不补，避免给 LLM rerank 注入过多相邻但不直接回答的候选。
- `PERSONAL_AGENT_ASK_GRAPH_NOTE_EVIDENCE_MODE` 当前可选 `all` / `cited_overlap` / `none`。`all` 会把 Graphiti 映射回来的 notes 作为 evidence 交给 ContextPack；`cited_overlap` 只放入 citation 命中或 query overlap 足够的 notes；`none` 关闭该桥接。
- LLM rerank 使用 `PERSONAL_AGENT_EXTRACT_*` 指定的模型配置；未配置 extract key 时复用 `OPENAI_*`。
- `PERSONAL_AGENT_ASK_CONTEXT_MAX_ITEMS` 和 `PERSONAL_AGENT_ASK_CONTEXT_CHAR_BUDGET` 控制进入 prompt 的 evidence 数量和字符预算。

## Embedding 配置

```env
EMBEDDING_BASE_URL=https://api.siliconflow.cn/v1
EMBEDDING_API_KEY=your_embedding_key
OPENAI_EMBEDDING_MODEL=BAAI/bge-m3
```

推荐使用 SiliconFlow 的 `BAAI/bge-m3`。`EMBEDDING_BASE_URL` 填 API
根路径 `/v1`，OpenAI-compatible 客户端会自动追加 `/embeddings`。

可选：

```env
PERSONAL_AGENT_EMBEDDING_PROVIDER=local  # embedding provider，默认 "local"
```

## Graphiti 配置条件

当前工程默认以 Graphiti 为核心能力，不再提供图谱启停开关。需要同时满足下面条件，图谱链路才可正常工作：

1. Neo4j 可连接
2. canonical `STRUCTURED_*` 或显式 `PERSONAL_AGENT_GRAPHITI_LLM_*` override 已齐全
3. `EMBEDDING_API_KEY` 或 `OPENAI_API_KEY` 可用
4. `EMBEDDING_BASE_URL` 或 `OPENAI_BASE_URL` 可用

补充说明：

- Graphiti 抽取模型可单独覆盖；当前部署直接引用 canonical `STRUCTURED_*`：

```env
PERSONAL_AGENT_GRAPHITI_LLM_API_KEY=${STRUCTURED_API_KEY}
PERSONAL_AGENT_GRAPHITI_LLM_BASE_URL=${STRUCTURED_BASE_URL}
PERSONAL_AGENT_GRAPHITI_LLM_MODEL=${STRUCTURED_MODEL}
PERSONAL_AGENT_GRAPHITI_LLM_SMALL_MODEL=${STRUCTURED_MODEL}
```

- Graphiti OpenAI-compatible Adapter 会归一化 reasoning 字段，并在 Graphiti 提供响应模型时使用 `json_schema` 结构化输出
- `PERSONAL_AGENT_GRAPH_SEARCH_STRATEGY` 用于切换图谱检索策略，当前可选：
  - `hybrid_rrf`：默认策略，Graphiti combined hybrid search + RRF
  - `hybrid_mmr`：Graphiti combined hybrid search + MMR
  - `hybrid_cross_encoder`：Graphiti combined hybrid search + BFS + cross encoder
  - `edge_rrf`：只检索关系边，RRF 重排
  - `edge_node_distance`：只检索关系边，node distance 重排
- `PERSONAL_AGENT_GRAPH_SEARCH_LIMIT` 控制 Graphiti search 原始返回规模，`PERSONAL_AGENT_GRAPH_SEARCH_CITATION_LIMIT` 控制项目侧从 Graphiti edges 中保留多少 citation hits 用于 episode -> note 映射。
- 如果 Neo4j 或模型配置缺失，图谱写入/检索会失败，日志中会提示具体原因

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

GitHub MCP 有一组一等配置，适合默认启用官方 Docker stdio server 的只读仓库能力：

```env
PERSONAL_AGENT_GITHUB_MCP_ENABLED=true
GITHUB_PAT=your_github_personal_access_token_here
PERSONAL_AGENT_GITHUB_MCP_TOKEN_ENV=GITHUB_PAT
PERSONAL_AGENT_GITHUB_MCP_TOOLS=search_code,get_file_contents,search_repositories
```

启用后会注册：

- `github.search_code`：搜索 GitHub 仓库代码。
- `github.get_file_contents`：读取 GitHub 仓库文件内容。
- `github.search_repositories`：搜索 GitHub 仓库。

这些工具都声明为 `public_agent`、`low` 风险、`external_network`、`github:repo:read`，并通过 ToolGateway 统一执行审计、超时、重试和限流。默认 Docker 启动参数会传入 `GITHUB_READ_ONLY=1`，避免暴露 issue/PR/文件写入类工具。

同时，每个 GitHub MCP mapping 会注册一份 `MCPCapability`：

| Tool | semantic_domains | resource_types | operations | trust / credential / egress / attestation |
| --- | --- | --- | --- | --- |
| `github.search_code` | `codebase` | `repository`, `file`, `code` | `search` | `scoped` / `delegated_token` / `content` / `pinned` |
| `github.get_file_contents` | `codebase`, `docs` | `repository`, `file` | `read` | `scoped` / `delegated_token` / `content` / `pinned` |
| `github.search_repositories` | `codebase`, `repository_discovery` | `repository` | `search` | `scoped` / `delegated_token` / `content` / `pinned` |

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

- `notion.search`：搜索当前 Notion integration 授权可见的页面和 data source。
- `notion.retrieve_page_markdown`：读取指定 Notion 页面 Markdown 正文。

默认 stdio 命令是 `npx -y @notionhq/notion-mcp-server`。这些工具都声明为 `public_agent`、`low` 风险、`external_network`、`notion:personal knowledge:read`，并通过 ToolGateway 统一执行审计、超时、重试和限流。当前 preset 不映射 `update-page-markdown`、`move-page`、评论、data source 更新等写操作；这些能力应作为单独 workflow 接入，并声明中高风险、确认和幂等策略。

每个 Notion MCP mapping 也会注册一份 `MCPCapability`：

| Tool | semantic_domains | resource_types | operations | trust / credential / egress / attestation |
| --- | --- | --- | --- | --- |
| `notion.search` | `knowledge_knowledge`, `docs` | `page`, `data_source` | `search` | `scoped` / `delegated_token` / `content` / `pinned` |
| `notion.retrieve_page_markdown` | `knowledge_knowledge`, `docs` | `page` | `read` | `scoped` / `delegated_token` / `content` / `pinned` |

`PERSONAL_AGENT_MCP_SERVERS` 仍可用一个 JSON 对象注册其他经过业务批准的 MCP 工具。项目启动时会先发现远端 MCP server 的工具，再只把 `tools` 中显式映射的能力注册进 `ToolGateway`；每个映射必须同时声明 `risk_level`、`side_effects`、`permission_scope`、限流、超时、审计配置和 capability metadata。缺少 capability metadata 的旧格式 mapping 会被配置解析拒绝：

- `semantic_domains`：能力所属语义领域，例如 `codebase`、`knowledge_knowledge`、`docs`。
- `resource_types`：可操作资源，例如 `repository`、`file`、`page`、`data_source`。
- `operations`：允许的操作类型，例如 `search`、`read`、`list`、`create`、`update`、`delete`。
- `trust_level`：`trusted`、`scoped`、`external`、`untrusted`。
- `credential_mode`：`user_token`、`delegated_token`、`service_token`、`none`。
- `data_egress_class`：`none`、`metadata`、`content`、`sensitive`。
- `attestation_status`：`verified`、`pinned`、`self_claimed`、`unknown`。
- `freshness_profile`：`realtime`、`near_realtime`、`static`、`unknown`。

这些字段写入 tool 的 `extras["mcp_capability"]`，启动时转换为 `MCPCapability` 并进入 `CapabilityPortfolio`。Portfolio 保存静态定义与 `ExecutionCapabilityAvailability`；Conversation 按定义、可用性和曝光物化能力，调用阶段再由 Admission/Gateway 检查参数、作用域与 Policy。投影和授权的实际边界见 [Context](topics/context-engineering.md#visibility-的定义与分层)。

MCP 工具参数使用 Server 提供的 `inputSchema`。已有映射中的 `allowed_request_headers` 与 `use_upstream_input_schema` 需移除。[`inputSchema` 参数契约](mcpDesign/README.md#524-沿用上游输入-schema)

当前支持两类 transport：

- `http`：使用 `endpoint`、`headers` 或 `authorization` 访问 JSON-RPC / Streamable HTTP MCP server。
- `stdio`：使用 `command`、`args`、`env` 启动本地 MCP server，适合 Docker 或本地二进制形式的 MCP server。

GitHub MCP 的只读仓库检索示例：

```env
GITHUB_PAT=your_github_personal_access_token_here
PERSONAL_AGENT_MCP_SERVERS={"enabled":true,"servers":[{"server_id":"github","transport":"stdio","command":"docker","args":["run","-i","--rm","-e","GITHUB_PERSONAL_ACCESS_TOKEN","-e","GITHUB_READ_ONLY","ghcr.io/github/github-mcp-server"],"env":{"GITHUB_PERSONAL_ACCESS_TOKEN":"${GITHUB_PAT}","GITHUB_READ_ONLY":"1"},"tools":[{"remote_name":"search_code","name":"github.search_code","description":"Search code in GitHub repositories that the configured token can read.","business_role":"enterprise_knowledge_search","side_effects":["external_network"],"permission_scope":"github:repo:read","semantic_domains":["codebase"],"resource_types":["repository","file","code"],"operations":["search"],"trust_level":"scoped","credential_mode":"delegated_token","data_egress_class":"content","attestation_status":"pinned","freshness_profile":"near_realtime","allowed_domains":["github.com"]},{"remote_name":"get_file_contents","name":"github.get_file_contents","description":"Read file contents from a GitHub repository that the configured token can read.","business_role":"enterprise_knowledge_search","side_effects":["external_network"],"permission_scope":"github:repo:read","semantic_domains":["codebase","docs"],"resource_types":["repository","file"],"operations":["read"],"trust_level":"scoped","credential_mode":"delegated_token","data_egress_class":"content","attestation_status":"pinned","freshness_profile":"near_realtime","allowed_domains":["github.com"]}]}]}
```

同一配置展开后等价于：

```json
{
  "enabled": true,
  "servers": [
    {
      "server_id": "github",
      "transport": "stdio",
      "command": "docker",
      "args": [
        "run",
        "-i",
        "--rm",
        "-e",
        "GITHUB_PERSONAL_ACCESS_TOKEN",
        "-e",
        "GITHUB_READ_ONLY",
        "ghcr.io/github/github-mcp-server"
      ],
      "env": {
        "GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_PAT}",
        "GITHUB_READ_ONLY": "1"
      },
      "tools": [
        {
          "remote_name": "search_code",
          "name": "github.search_code",
          "business_role": "enterprise_knowledge_search",
          "side_effects": ["external_network"],
          "permission_scope": "github:repo:read",
          "semantic_domains": ["codebase"],
          "resource_types": ["repository", "file", "code"],
          "operations": ["search"],
          "trust_level": "scoped",
          "credential_mode": "delegated_token",
          "data_egress_class": "content",
          "attestation_status": "pinned",
          "freshness_profile": "near_realtime",
          "allowed_domains": ["github.com"]
        },
        {
          "remote_name": "get_file_contents",
          "name": "github.get_file_contents",
          "business_role": "enterprise_knowledge_search",
          "side_effects": ["external_network"],
          "permission_scope": "github:repo:read",
          "semantic_domains": ["codebase", "docs"],
          "resource_types": ["repository", "file"],
          "operations": ["read"],
          "trust_level": "scoped",
          "credential_mode": "delegated_token",
          "data_egress_class": "content",
          "attestation_status": "pinned",
          "freshness_profile": "near_realtime",
          "allowed_domains": ["github.com"]
        }
      ]
    }
  ]
}
```

GitHub MCP 官方镜像支持 `GITHUB_READ_ONLY=1`，建议默认启用，并且先只映射 `search_code` / `get_file_contents` 这类读工具。后续如需 issue、PR、workflow 等写入能力，应单独声明为中高风险工具并加确认、权限域和幂等策略。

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

## 图谱同步调参

```env
PERSONAL_AGENT_GRAPH_SYNC_MAX_ATTEMPTS=3
PERSONAL_AGENT_GRAPH_SYNC_INITIAL_BACKOFF_SECONDS=2.0
PERSONAL_AGENT_GRAPH_SYNC_BACKOFF_MULTIPLIER=2.0
PERSONAL_AGENT_GRAPH_SYNC_MAX_BACKOFF_SECONDS=20.0
```

## Graphiti 内部调参

```env
PERSONAL_AGENT_GRAPHITI_ADD_EPISODE_TIMEOUT_SECONDS=900
PERSONAL_AGENT_GRAPHITI_SEARCH_TIMEOUT_SECONDS=45
PERSONAL_AGENT_GRAPHITI_EPISODE_MAX_CHARS=8000
PERSONAL_AGENT_GRAPHITI_CONTENT_FILTER_FALLBACK=true
```

## 飞书补充配置

```env
PERSONAL_AGENT_FEISHU_USE_DEFAULT_USER=true  # 飞书用户未映射时是否回退到默认用户
```

## 鉴权、限流与 CORS

```env
PERSONAL_AGENT_API_KEYS={"key1":{"tenant_id":"tenant-a","user_id":"user1"}}
# 管理员 Key 使用相同 typed principal 格式：
PERSONAL_AGENT_ADMIN_API_KEYS={"admin-key":{"tenant_id":"tenant-a","user_id":"admin"}}
PERSONAL_AGENT_RATE_LIMIT_REQUESTS=60
PERSONAL_AGENT_RATE_LIMIT_WINDOW_SECONDS=60
PERSONAL_AGENT_CORS_ORIGINS=http://localhost:3000  # 多个用逗号分隔
```

## 回答校验

```env
AGENT_MAX_VERIFY_RETRIES=1  # 答案校验失败后最大重试次数
```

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

结构化模型调用通过 composition root 注入观测装饰器，Conversation、Personal Knowledge 与 Research Application 组件不读取该开关。该策略不能保证覆盖第三方库自动产生的全部 trace，
也不能覆盖尚未迁移到统一 Model Client 的旧 LLM 路径。其他 trace metadata 中不要放用户正文、长期记忆内容、URL token、
文件内容或密钥。
完整边界见 [可观测与治理边界](topics/observability-governance.md#2-llm-trace-脱敏策略)。

## PostgreSQL 与遗留 Checkpoint 配置

```env
PERSONAL_AGENT_POSTGRES_URL=postgresql://postgres:postgres@127.0.0.1:15432/personal_agent?sslmode=disable
```

说明：

- Personal Knowledge、Research、Knowledge Lifecycle、Tool governance、Agent run 与 worker queue 共享该 PostgreSQL 连接，但各自拥有事实表和恢复语义；
- 普通 Conversation 通过 `SqliteInteractionJournal` 使用 `conversation_journal/sessions.sqlite3` 和同目录下的模型原件。
- 数据库仍可能包含历史 LangGraph checkpoint/迁移表；它们用于旧数据与运维兼容，不定义当前
  Conversation 主链；
- `scripts/export_thread_checkpoints.py` 只用于历史 checkpoint 诊断，不能作为当前 Interaction
  恢复证据。
## Research / 定时情报简报

```env
PERSONAL_AGENT_RESEARCH_SCHEDULER_ENABLED=false
PERSONAL_AGENT_RESEARCH_SCHEDULER_TICK_SECONDS=60
PERSONAL_AGENT_RESEARCH_MAX_QUERIES=5
PERSONAL_AGENT_RESEARCH_MAX_SEARCH_RESULTS=30
PERSONAL_AGENT_RESEARCH_MAX_FULLTEXT_FETCHES=5
PERSONAL_AGENT_RESEARCH_MAX_TOOL_CALLS=15
```

Research 使用 `PERSONAL_AGENT_WEB_SEARCH_*` 配置的搜索 provider。

生产环境固定使用：

```text
外部 cron
  -> personal-agent research-schedule
  -> Postgres worker_queue_tasks
  -> personal-agent worker --queue research
```

生产环境必须保持 `PERSONAL_AGENT_RESEARCH_SCHEDULER_ENABLED=false`，避免多个 FastAPI 实例重复扫描。应用内 scheduler 仅用于单机开发。

预算配置统一见[对话运行预算](#对话运行预算)。各轮预算身份、超时、实际用量和原始失败由[评测盘点](evals/02-current-case-inventory.md#2026-09-29-拆分与复合识别停用对比)拥有，不从提额推导质量改善。
