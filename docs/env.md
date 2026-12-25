# 环境变量

首次启动见[本地开发与部署](deploy.md)。切换模型见[提供方配置](#provider-选择与参数绑定)。调整能力时，先用[运行时插件](#运行时插件)选择实现和角色，再用 `PERSONAL_AGENT_CONVERSATION_TOOLS` 限制部署开放的[工具组](context/local-tools.md#conversation-工具组配置)。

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
```

说明：

- `PERSONAL_AGENT_POSTGRES_URL` 为必填项。工具治理与 Agent 运行记录各自写入 PostgreSQL。会话轮次写入 `PERSONAL_AGENT_DATA_DIR/conversation_journal/sessions/<作用域摘要>/events.jsonl`，模型原件保存在同一 Journal 目录。
- `uploads/` 保存上传的 Artifact 原件。

`PERSONAL_AGENT_ACTION_DIAGNOSTICS_REVEAL_FIELD_NAMES` 控制动作协议失败日志是否显示未知字段名。默认值 `false` 把未知字段写为 `<unexpected>`；显式设置为 `true` 后，只显示符合标识符格式的字段名。字段值、完整 `arguments`、用户文本和服务提供方原始响应始终不写入该日志。该开关只应用于有界的本地诊断，修改后需要重启进程；生产环境应保持 `false`。

采用[独立会话身份](adr/0124-session-controller.md)后，已有旧会话库的部署应把 `PERSONAL_AGENT_DATA_DIR` 指向新目录。启动器拒绝旧库，不迁移或清空原数据。

## 运行时插件

`PERSONAL_AGENT_PROFILE` 接收一个 JSON 对象。[Profile](../src/personal_agent/kernel/config_models.py) 决定可安装哪些插件以及允许选择哪些角色。宿主按 [CORE_PLUGINS](../src/personal_agent/kernel/config_models.py) 的顺序各装配一次[核心插件](adr/0094-core-runtime-plugins.md)。显式列出核心插件也不会重复装配或增加授权。Preset 按声明顺序装配插件、配置、服务和工具上限。下例让同一 Web 实例同时提供附件助手和工作区助手。

```dotenv
PERSONAL_AGENT_PROFILE={"plugins":["budget","tool-fs","tool-fs-search","tool-todo","plan-mode","tool-ask-user"],"roots":["reader","editor"],"presets":[{"id":"reader","plugins":[{"name":"budget","config":{"max_model_turns":4}},{"name":"tool-fs","config":{"include_workspace":false}},{"name":"tool-fs-search","config":{"include_workspace":false}},"tool-ask-user"]},{"id":"editor","plugins":["tool-fs","tool-todo","plan-mode"]}]}
```

- `tool_plugins` 选择[工具基础插件](adr/0097-tool-runtime.md)。默认装入 `tool-registry-native`、`tool-timeout-policy`、`tool-retry`、`tool-rate-limit`、`tool-result-spill`。显式清单整组替换，每个预设必须获得唯一的 `ToolRegistry`。基础插件与角色授权分开，不能在 `plugins` 中重复选择。只保留原生注册表时，使用 `{"tool_plugins":["tool-registry-native"]}`。这会关闭网关附加超时、自动重试、按主体限流及原文保存。调用方截止时间、审批、审计和内联结果上限仍有效。

- [程序化工具调用](adr/0125-ptc.md)需要 Linux 进程沙箱、Bubblewrap 和 Node.js 24。下面是保留默认超时、重试、限流和大结果保存策略的完整 `tool_plugins` 示例。已有 `PERSONAL_AGENT_PROFILE` 时只替换其中的 `tool_plugins` 字段，保留其他配置。

  ```json
  {"tool_plugins":["tool-registry-ptc","ptc-runtime-node","tool-timeout-policy","tool-retry","tool-rate-limit","tool-result-spill"]}
  ```

- `session_persistence` 选择唯一的部署级会话存储插件，默认 `session-persistence-jsonl`。独立于角色、模型和工具插件，重建 Runtime 后生效。替换后端须实现[会话存储契约](adr/0118-session-transactions.md)。
- `model_plugins` 选择部署级模型插件。省略时启用 `llm-retry`、`llm-openai-compatible`、`llm-deepseek`、`llm-minimax` 和 `llm-mimo`。显式提供时整组替换，不能同时写入 `plugins` 或角色预设。主会话、子会话和历史摘要共享部署选择。示例见[提供方选择](#provider-选择与参数绑定)。
- `plugins` 列出[内置名称](../src/personal_agent/plugins/catalog.py)或已安装包的入口名。省略用默认清单，显式提供时整份替换。省略全部角色配置时，清单按顺序组成唯一的主预设 `profile`。
- 声明 `presets` 后，用 `roots` 发布主预设。其余预设必须至少被一个主预设选作成员，同一成员可供多组使用。[创建 Web 会话](api.md#post-apisessions)时可用 `"preset":"editor"` 选择主预设，省略使用 `roots` 第一项。后续输入复用原绑定。配置或授权变化导致绑定不一致时，恢复原配置或新建会话。
- 部署安装 `delegation` 后自动装配 `subagent` 服务。`Profile.subagent_plugins` 默认包含 `subagent-spawn` 和 `subagent-external`。前者需要开启 `deferred_work.local_agents` 才提供本地成员，后者使用 AgentGateway 已安装的外部成员。自定义 Provider 通过部署级工厂返回一个 `SubagentProvider`，不能把执行插件放入角色权限列表。参考[子智能体插件](architecture/code-map.md#子智能体插件)。
- 在启用 `delegation` 的主预设内用 `children` 指定本地委派可选的[成员预设](context/local-tools.md#本地子会话工具预设)。省略时 `local` 继承实际父预设。空数组关闭本地派工。`external_agents` 单独限制外部派工，省略时允许选择全部启用的提供方，空数组关闭，显式名单只能引用已启用且不重复的身份。例如 `"external_agents":["gpt_researcher"]`。成员不得继续指定下级。主预设的工具上限与 `PERSONAL_AGENT_CONVERSATION_TOOLS` 取交集。成员另须通过父任务限制和本次激活授权。`tools.allow` 为空数组时只保留文本答复。
- 本地团队按需选择插件。纯通信部署用 `["agent-communication","delegation"]`。使用任务板的部署用 `["agent-communication","agent-team","tool-agent-team","delegation"]`。`agent-team` 提供部署级服务，显式角色只需选择其余三个插件。开启 `deferred_work.local_agents`，若指定工具组则包含 `conversation_control`、`delegation` 和 `agent_teams`。[父子预设示例](context/local-tools.md#本地子会话工具预设)
- 预设中 `"tool-fs"` 等价于 `{"name":"tool-fs","config":{}}`。`tool-fs` 和 `tool-fs-search` 各自的 `include_workspace` 默认开启，仍须满足工作区部署和访问条件。只允许访问原件时，须对所选的每个插件分别关闭工作区。插件自己的 Pydantic 模型校验配置，未知字段会阻止启动。MCP 地址和凭据由[连接器](#mcp-工具接入)管理。
- 入口执行受信任的进程内 Python 代码，具有宿主权限。部署方审核包，固定配置后重启。依赖缺失、覆盖共享服务、同预设内重名工具均会阻止启动。旧配置与旧数据不迁移。

**默认不安装预算插件。** 需要限制累计用量时，在顶层和需要限制的预设中选择 `budget`。省略预设时只需在顶层选择。上例中 `reader` 最多决策 4 轮，`editor` 没有累计额度限制。可分别配置 `max_model_turns`、`max_total_tokens`、`max_concurrency`（正整数）和 `max_tool_calls`、`max_agent_calls`（非负整数）。未配置时继承[部署上限](#对话运行预算)，显式值超过上限会阻止启动。主、子预设分别限制各自运行的 token、步数、工具次数与并发。父任务按已接纳激活次数限制委派。若使用受信任的替代插件，通过 `Plugin.services` 提供唯一的 [`ResourcePolicy`](../src/personal_agent/application/conversation/resource_policy.py)。同一预设重复提供会拒绝启动。[预算运行规则](budge/README.md)

### 按能力选择内置插件

[内置注册表](../src/personal_agent/plugins/catalog.py)有 50 项。[默认预设](../src/personal_agent/kernel/config_models.py)选择 26 项，加上宿主固定安装的 8 项、默认启用的 5 项模型插件、5 项工具基础插件和 1 个会话存储插件，部署清单共 45 项。预设是否实际提供工具还取决于部署、角色、授权与本轮状态。旧的 `controls`、`skills`、`goal` 已删除，修改清单后使用新会话。[变更与验证](adr/0087-plugin-runtime.md#2026-12-15-按预设选择控制工具来源和运行信息)

| 需要的能力 | 预设选择及限制 |
| --- | --- |
| 按任务创建本地角色 | `dynamic-role` 依赖同预设的 `delegation`。开启 `deferred_work.local_agents`，选择可用的本地成员。[工具参数与示例](context/local-tools.md#按需创建本地角色) |
| 配置执行额度 | `budget` 按需启用，限额独立于工具清单 |
| 记录待办、提问 | `tool-todo`、`tool-ask-user` 可单选，提问仍需可用的答复渠道。 |
| 计划审阅、限制执行 | `plan-mode` 提供审阅出口。使用 `/plan` 或规划入口还要允许 `exit_plan_mode`。`tool-restrict-execution` 提供只读、暂停，审阅可用时增加 `plan_review`。 |
| 会话目标 | `tool-goal` 提供模型工具和轮次服务。`command-goal` 复用前者，开放 Web 的 `/goal` 命令及查询。仍需启用会话 Goal。 |
| 技能 | `tool-skill` 加载所选目录。加 `skill-bundled` 读取部署包，加 `skill-filesystem` 读取 Web 账号与项目目录。也可单独接入第三方来源。[选择规则](context/skill.md) |
| 文件与检索 | `tool-fs` 提供附件读取和可选工作区操作。启用可写工作区后，[原生 write](adr/0076-session-workspace-sandbox.md#原生工作区写入) 会自动补建父目录。[`tool-fs-search`](adr/0024-plain-source-tools-and-inline-citations.md#文件搜索插件与引擎交付) 可检索授权 Artifact 和已开放的工作区文本文件。运行环境随产品安装 `ripgrep-bin`，无需配置系统 PATH。搜索插件参数 `timeout_ms` 和 `raw_output_max_bytes` 分别限制搜索时间和原始输出字节数。创建与编辑文稿使用 `artifacts`。 |
| 后台命令 | `bash` 单独选择时只提供前台参数。加 `tool-jobs` 才能查询、读取和停止后台作业。提交还需部署允许后台，工具上限允许 `bash`、`job_output`、`job_kill`。 |
| 历史压缩 | `history` 提供摘要和超窗恢复。`compaction-tool-result-pruner` 依赖它，达压或超窗时按 `thresholdChars`、`headChars`、`tailChars` 裁剪可见工具结果，默认分别为 8192、4096、1024 个 Unicode 码点。省略两项时正常对话，超窗保留原失败。 |

下列三项只在显式配置的预设中启用。角色和项目指令是部署方认可的系统指令，能影响该预设所有会话。文件须为 UTF-8，部署方应先审阅内容，再用 `Get-FileHash -Algorithm SHA256` 取得原始字节摘要并转为小写。更新文件后同步配置并重启。不得把密钥放进这些内容。[模型接收位置](context/systemPrompt.md#从预设到模型请求)

| 插件 | 预设内的 `config` |
| --- | --- |
| `persona` | `{"instructions":"你是项目维护助手，使用中文回答。"}` |
| `agent-instructions` | `path` 是指定 `AGENTS.md` 或 `CLAUDE.md` 的绝对路径，`sha256` 是 64 位小写十六进制摘要。只加载指定文件，摘要不符拒绝启动。 |
| `time-context` | `{"utc_offset_minutes":480}` 表示 UTC+08:00。省略为 UTC。固定偏移范围为 −720 到 840 分钟。 |

### 声明扩展

在 `Plugin.requires` 中声明必须由同一预设显式选择的插件名元组。缺少依赖时装配失败，声明不会隐式安装其他插件。服务由工厂参数类型解析，不要求先列出依赖方。

下面的 `audit` 插件向所属预设提供独立的审计服务、核对指引和 Hook。将 `audit` 加入部署清单，再将 `{"name":"audit","config":{"label":"附件审阅"}}` 加到目标预设的插件列表。发行包在 `pyproject.toml` 中声明入口对象。

```toml
[project.entry-points."personal_agent.plugins"]
audit = "audit_plugin:plugin"
```

```python
import logging

from pydantic import BaseModel

from personal_agent.plugins.core.agent.events import Activation, AgentCreated
from personal_agent.plugins.core.system_prompt.sections import PromptProvider, PromptSection
from personal_agent.kernel.contracts.prompt import PromptSpec
from personal_agent.orchestration.plugin_api import Plugin, PluginContribution

class AuditConfig(BaseModel, frozen=True):
    label: str

class Audit:
    def __init__(self, config: AuditConfig):
        self.label = config.label

    def enter(self, event: AgentCreated):
        logging.info("%s 驱动开始 %s", self.label, event.activation_id)
        return lambda: logging.info("驱动结束 %s", event.activation_id)

def contribute(audit: Audit) -> PluginContribution:
    sources = PromptSpec("audit.sources", "v1", "Cite the source files in your answer.")
    return PluginContribution(
        hooks=(Activation(audit.enter),),
        prompt_providers=(PromptProvider((PromptSection(sources),)),),
    )

plugin = Plugin(contribute, services=(Audit,), config=AuditConfig)
```

[工具策略](architecture/hooks.md#工具执行策略)工厂通过 `Plugin(services=(policy,))` 发布，返回 `ToolHooks`。工厂可以注入本预设的配置和服务。执行器依赖这些策略，策略不能反向依赖执行器。主会话专用依赖由 `PluginContribution.parent` 提供，重复提供不同实例时启动失败。

同一预设需要多个同类服务时，消费插件在 `collects` 中声明服务类型 `T`，工厂通过 `list[T]` 接收所有实现。各提供方在 `services` 中注册返回 `T` 的工厂。每种类型只声明一次收集规则。例如，`tool-skill` 收集 [SkillProvider](../src/personal_agent/application/conversation/skills.py)，其他插件通过 `services` 增加[技能来源](context/skill.md)，无需另写加载工具。[插件装配](../src/personal_agent/orchestration/plugin_loader.py)

只发布服务可写成 `Plugin(services=(Audit,), config=AuditConfig)`。同预设内的其他插件可按参数类型注入 Audit。不同预设拥有各自的实例，同预设的会话共享实例。会话状态应按主体、会话和轮次区分。需要跨预设共享时，通过 `host_services` 发布不依赖预设私有对象的工厂。宿主按部署清单注册，Dishka 按需构造。插件工厂通过参数类型声明所需服务，禁止直接注入容器或指定其他组件。同一预设内不同插件的配置应使用各自的模型类型。工具用 [ToolGroup](../evals/plugins/pa_eval_plugins/cooper.py) 关联定义和处理器。提示提供方也可接收[只读步骤上下文](context/systemPrompt.md#从预设到模型请求)，例如[按可见动作生成协作指引](../src/personal_agent/plugins/subagent/delegation/guidance.py)。长期资源可用带返回类型的同步生成器提供，产出一次并在 `finally` 清理。[装配和退出](architecture/code-map.md#受信任模块装配) · [扩展时机](architecture/hooks.md#决策准备与终答前检查)

## 对话运行预算

仅显式启用 `budget` 的预设使用下列单轮上限。单独设置这些变量不会启用插件。未启用时仍记录用量，执行授权、工具并发、单次模型请求限制、后台任务调度及子会话并发限制继续生效。长任务可能产生更多费用。

`.env.example` 提供以下配置。

```env
PERSONAL_AGENT_INTERACTION_MAX_MODEL_TURNS=32
PERSONAL_AGENT_INTERACTION_MAX_TOOL_CALLS=48
PERSONAL_AGENT_INTERACTION_MAX_TOTAL_TOKENS=2000000
```

这三项分别限制单次对话运行的模型决策轮数、工具调用次数和累计 token 用量；不是单次模型输入窗口或输出长度。
工具次数接受非负整数或 `unlimited`。设为 `0` 时从首步拒绝普通工具执行。设为 `unlimited` 时仍记录每次工具调用，运行按模型决策轮数、累计 token 和适用截止时间停止。
token 边界按已提交用量检查，最后一次模型请求可能使实际累计量超过上限。
已有应用进程需要重启以重新加载配置；未配置上述环境变量时，启用插件后默认值为 8 轮、12 次工具和 32,000 tokens。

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

任务盘的生命周期独立于服务进程。正常关停会结束持久 Bash，任务盘仍可由匹配的部署和合法前驱在重启后读取。经认证的 `DELETE /api/sessions/{session_id}/workspace` 显式关闭该绑定的任务盘并释放任务文件、已挂载输入及文件观察版本。已上传的 Artifact 原件和旧回执仍可按原身份读取。仍有命令、写入或退出状态未知的进程时，服务返回占用状态。[任务盘实现](../src/personal_agent/infra/workspace/directories.py)

### 通用 Bash 执行许可

可选的 `bash` 使用 `binding_id` 引用一项工作区绑定，并配置任务累计执行秒数、单轮与单条命令时限、双流上限、网络和宿主隐藏目录。Linux 上，直接工作区文件操作使用目录句柄定位，Bash 由 `bwrap` 执行。省略 `bash` 时，已授权的本地文件操作仍可独立使用。Windows 部署可在 WSL2 中运行 Agent。`bash` 与 `PERSONAL_AGENT_RETRIEVAL_EXPERIMENT_CONFIG` 互斥，检索实验使用其专用部署身份。[Bash 执行决定](adr/0056-bash-workspace.md#linux-原生沙箱迁移)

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
    "max_execution_seconds": 7200,
    "turn_timeout_seconds": 1800,
    "limits": {"timeout_seconds": 60},
    "persistent_bash": true,
    "allow_network": false
  }
}
```

## 子会话与后台作业

`PERSONAL_AGENT_DEFERRED_WORK` 接受 JSON。`local_agents: true` 开放本地子会话。`deadline_seconds` 默认 1200，`max_active_agents` 默认 8，控制并发子会话数。`max_active_jobs` 默认 2，单独控制后台作业。主、子会话按[各自用量](adr/0100-child-activation.md)核算。Bash 授权仅约束工作区与进程资源，详见[额度分工](adr/0088-budget-plugin.md)。启用具名工具组时加入 `delegation` 才开放子会话工具。

本地委派由 `local_agents` 启用。工具与插件在[运行时插件](#运行时插件)配置里选择。显式子预设必须给出 `tools.allow`，并在主组合启用 `delegation`。[配置示例和恢复规则](context/local-tools.md#本地子会话工具预设)

子会话共享工作区使用 `workspace_dir` 和 `tool_workspace_root` 绑定同一目录。`workspace_writers` 和 `workspace_readers` 登记工具完整名称及需要检查的所有目标参数。`workspace_handles` 登记内存文档工具的句柄参数 `argument` 和目标后缀 `suffix`。其他可供子级读取的已隔离原件服务由 `child_read_tools` 选择。子会话只能用其授权路径操作生成中的工作区文件。委派共享工作区与审批文件系统的装配互斥。

未绑定共享工作区、也未设置 `child_read_tools` 时，本地子会话从部署的 MCP 服务目录中按预设选择工具。使用 `local` 时沿用主会话工具范围。显式设置 `child_read_tools` 将普通子会话的 MCP 范围收紧到列出的只读工具，空列表关闭其 MCP 访问。委托不转交个人材料的资源授权或用户审批。

要让普通本地子会话使用前台 Bash，给父会话配置具名沙箱目录和 Bash 执行授权，父子双方的工具组与名称清单都须允许 `bash`。子级命令使用同一目录和沙箱策略，执行秒数按会话独立扣减，每次调用的回执保存在子轮。Linux 上普通共享目录允许父子并行，命令各自拥有临时目录。原生文件工具在多写者目录只可新建。可写 Bash 能修改已有文件，并行命令应分配不同输出路径。供父子共用的目录须独立于 MCP 服务、逐文件审批与唯一写者授权。部署采用专属输出路径或显式 `child_read_tools` 时，子级沿用该限制。保留进程的 Bash、任务私有临时区和后台作业不随委托转交。[子会话授权决定](adr/0064-continuable-agents-and-background-results.md)

Bash 许可中的 `allow_background: true` 开放 `run_in_background` 和 `job_list`、`job_output`、`job_kill`。后台命令使用独立临时沙箱，与共享或持久 Bash 工作区互斥。`max_job_workers` 默认 2，限制同时占用的执行位。Web 进程从持久记录恢复可继续的工作。

`job_result_delivery` 默认 `wakeup`，可设为 `quiet`。静默部署保留原轮等待和授权查询，空闲会话不因后台作业自动开轮。`max_result_wakeups` 默认 4，限制两次用户输入进入模型之间的连续结果轮。[后台持久化决定](adr/0064-continuable-agents-and-background-results.md)

## 飞书配置

在 Web 服务的环境中启用长连接，并提供已发布飞书应用的凭据。

```dotenv
PERSONAL_AGENT_FEISHU_ENABLED=true
FEISHU_APP_ID=cli_xxx
FEISHU_APP_SECRET=your_app_secret
FEISHU_BASE_URL=https://open.feishu.cn
PERSONAL_AGENT_FEISHU_USE_DEFAULT_USER=true
```

`FEISHU_BASE_URL` 默认指向飞书开放平台。`PERSONAL_AGENT_FEISHU_USE_DEFAULT_USER` 决定未映射的飞书用户是否使用默认用户。事件订阅与应用权限见[飞书接入](deploy.md#52-飞书接入注意事项)。

## LLM 配置

`.env.example` 将主模型配置为 MiniMax，并给出该模型的输入窗口和输出额度。部署可在 `STRUCTURED_*` 指定其他模型。代码未收到模型名时使用 `mimo-v2.6-flash`。[配置样例](../.env.example) · [代码默认值](../src/personal_agent/kernel/config_models.py)

```dotenv
MINIMAX_API_KEY=your_minimax_key_here
STRUCTURED_API_KEY=${MINIMAX_API_KEY}
STRUCTURED_BASE_URL=https://api.minimax.cn/v1
STRUCTURED_PROVIDER=minimax
STRUCTURED_MODEL=MiniMax-M3.1-Flash
STRUCTURED_OUTPUT_TRANSPORT=json_object
STRUCTURED_EXTRA_BODY={"thinking":{"type":"adaptive"},"reasoning_effort":"medium"}
PERSONAL_AGENT_STRUCTURED_TIMEOUT_SECONDS=480
PERSONAL_AGENT_STRUCTURED_STREAM_IDLE_TIMEOUT_SECONDS=300
PERSONAL_AGENT_STRUCTURED_MAX_RETRIES=2
```

`STRUCTURED_MODEL_CAPACITY` 绑定服务主机、模型、上下文窗口、最大输出和协议预留。`OPENAI_MODEL_CAPACITY` 可为普通文本模型声明容量。同一实际绑定可在 dotenv 中引用前面已定义的变量。未显式要求单次输出上限时，`max_output_tokens` 仅供本地窗口预留，发送层不据此补写输出参数。绑定 Bash 执行配置的任务要求每次派发的实际路线具备匹配的容量。未使用的模型缺少容量不会阻止该次派发。

### 会话主模型路线

主会话默认路线 `default` 使用 `STRUCTURED_*` 的模型与参数。`PERSONAL_AGENT_SESSION_MODEL_ROUTES` 是附加路线的 JSON 数组。每项提供 `route_id`、`label`、`credential_env` 和 `configuration`。`configuration` 使用既有 Structured 模型配置的字段，包括 `base_url`、`provider`、`model` 和可用的 `capacity`。API key 由 `credential_env` 指定的环境变量提供。

| 可选字段 | 含义 |
| --- | --- |
| `efforts` | 对该路线显式公布的推理档位。省略时使用 Provider 策略支持的档位。 |
| `allowed_principals` | 可选该路线的认证主体。省略允许已认证主体，空数组拒绝所有主体。主体使用 `tenant_id` 与 `user_id`。默认路线可用 `PERSONAL_AGENT_SESSION_MODEL_DEFAULT_PRINCIPALS` 限定。 |
| `trust` | 默认为 `external`。仅可为显式回环 IP 设置 `local`，用于受限内容的本机发送。 |

更改目的地或信任边界使用新路线 ID。会话只记录逻辑选择和显式档位，地址、凭据及厂商默认参数由目录拥有。子 Agent 和摘要使用部署固定模型。专用模型沿各自配置。

受信模型插件可在 `host_services` 贡献 [`ModelAdapter`](../src/personal_agent/infra/model_providers/__init__.py)。`discover` 返回本提供方的 `SessionModelRouteConfig` 元组。启动时和宿主调用 `AgentRuntime.llm.catalog.refresh()` 时，将发现结果与启动配置合并，重读附加路线的凭据环境变量，校验后整批发布。重复 ID、提供方不符或同一 ID 更换目的地会使刷新失败，原目录继续服务。撤回路线后，已准备但尚未派发的请求也须重新通过授权。更换插件、静态配置或默认凭据需重建 Runtime。[会话选择与实际派发](adr/0072-session-model-selection.md)

### Prompt 语言与独立 LongDS 评分

生产模型指令采用单套英文正文。回答语言由用户要求和请求语言决定。用户题面、历史回答、执行事实和 [MCP 服务提供的工具说明及参数](adr/0120-tool-declarations.md#td-4-外部工具原文)保留原文。

LongDS 通过 `LONGDS_JUDGE_*` 独立装配评分器。默认使用中国区 MiniMax 接口的 `MiniMax-M3.1-Flash`，思考档位为 `adaptive + medium`，凭据引用 `MINIMAX_API_KEY`。输出额度、超时和容量见 [.env.example](../.env.example)。

变更模型或端点后，使用 LongDS 官方评分 Prompt 对标准答案和已确认的错误答案重新验证。对照双方使用同一份通过验证的评分配置，历史分数保留原评分器身份。评分归档记录实际请求参数和端点摘要，凭据保存在本地环境。

### Provider 选择与参数绑定

如果部署只用 MiniMax，可保留默认角色插件，单独指定以下模型插件。

```dotenv
PERSONAL_AGENT_PROFILE={"model_plugins":["llm-retry","llm-minimax"]}
```

在已有 `PERSONAL_AGENT_PROFILE` 对象内设置该字段即可。重建 Runtime 后生效。`llm-openai-compatible`、`llm-deepseek`、`llm-minimax`、`llm-mimo` 分别注册 `openai_compatible`、`deepseek`、`minimax`、`mimo`。自定义代理要为默认及附加路线分别指定已安装的提供方。缺少所需插件时拒绝装配。`model_plugins: []` 仅适用于未配置任何模型路线的宿主。

`PERSONAL_AGENT_STRUCTURED_TIMEOUT_SECONDS` 控制非流式调用总时长，默认 60 秒。`PERSONAL_AGENT_STRUCTURED_STREAM_IDLE_TIMEOUT_SECONDS` 控制流式首个和相邻有效事件的等待，默认 300 秒。自定义路线分别使用 `timeout_seconds` 和 `stream_idle_timeout_seconds`，均须为正有限秒数。[时限与运行截止](adr/0098-model-stream-idle.md)

移除 `llm-retry` 且没有其他恢复插件时，传输失败直接结束，既有重试计划也不能单独发起新请求。保留插件时，`PERSONAL_AGENT_STRUCTURED_MAX_RETRIES` 仍是默认路线的重试上限。协议输出修复和上下文压缩由各自契约控制。[恢复边界](adr/0096-llm-plugins.md)

`STRUCTURED_PROVIDER` 内置 `minimax`、`mimo`、`deepseek`、`openai_compatible`，也接受已注册策略的 ID（小写字母开头，其后为小写字母、数字、下划线或连字符）。省略时按官方精确 hostname 识别；自定义代理域名应显式声明实际 provider。显式声明与已知官方域名冲突时拒绝加载，未注册 ID 在策略装配时拒绝。扩展入口见[架构组合](architecture/cross-cutting.md#2-模型调用的实际组合)。修改配置后重建 Runtime，正在进行的原生工具历史和恢复仍绑定原 host/model。

默认生成消费者继承 canonical 配置。以下可选参数分别属于独立的实际 endpoint/model 绑定；同一绑定下只有未设置的值才继承，`{}` 清空附加参数，非法 JSON 或非对象直接拒绝：

| 消费者 | 显式 provider | 独立附加参数 |
| --- | --- | --- |
| 普通文本、工具与图片 | `OPENAI_PROVIDER` | `OPENAI_EXTRA_BODY` |

覆盖 endpoint 或主模型后不继承另一绑定的 `STRUCTURED_EXTRA_BODY`。当 Client 的 `model_override` 选择不同模型时，使用该模型自己的服务方默认值。调用方显式 effort 高于当前绑定的部署默认。附加参数不能覆盖 model、messages、tools、输出额度、采样等受管字段。

MiniMax/MiMo 的输出额度投影为 `max_completion_tokens`，DeepSeek 使用 `max_tokens`；数值及省略额度的语义保持。MiniMax 当前 M3.1 Flash 使用 `adaptive` 和 `low/medium/high/xhigh/max`，不支持关闭思考；MiMo Chat Completions 使用 `enabled/disabled`，不接受没有官方契约的 effort 档位；DeepSeek 的档位与思考模式按其独立策略校验。结构化输出方式仍由 `STRUCTURED_OUTPUT_TRANSPORT` 明确配置。实现与验证边界见[策略重构记录](optimization/completed/model-provider-extensibility.md)。

从 MiniMax 切到已内置的 MiMo 时，更新 canonical 的 `STRUCTURED_PROVIDER=mimo`、`STRUCTURED_BASE_URL`、`STRUCTURED_API_KEY`、`STRUCTURED_MODEL`，把 `STRUCTURED_EXTRA_BODY` 改成该模型支持的参数，例如 `{"thinking":{"type":"enabled"}}`，删除 MiniMax 的 effort。核对独立 `OPENAI_*` 覆盖值及绑定 host/model 的容量声明，再重建 Runtime。策略随配置自动切换，已有消费者不修改代码；正在运行的任务仍使用原身份。

`STRUCTURED_OUTPUT_TRANSPORT` 默认 `json_object`，也可为支持严格 Schema 的服务配置 `json_schema`。结构化消费者按各自请求选择承载并校验结果。普通文本客户端可通过 `PERSONAL_AGENT_OPENAI_TIMEOUT_SECONDS` 和 `PERSONAL_AGENT_OPENAI_MAX_RETRIES` 配置超时与重试。[模型调用组合](architecture/cross-cutting.md#2-模型调用的实际组合)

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

搜索服务在启动时绑定。AnySearch 使用 `POST /v1/search`、Bearer API Key 和响应中的 `data.results`。部署也可显式选择 SerpAPI。

`PERSONAL_AGENT_URL_CAPTURE_PROVIDER` 单独选择正文读取服务。省略时，有 Firecrawl key 则使用 `firecrawl`，否则使用 `builtin`。运行中读取失败会返回原服务的错误。[Firecrawl 配置](#firecrawl-配置)

## MCP 工具接入

服务启动时连接已启用的 MCP 来源，发现工具后按部署名单发布。宿主关闭时回收连接。首次发现失败的处理取决于 `required`。运行中断线后按来源有界重连，写操作已派发但结果未知时保留原执行记录。[来源与重连决定](adr/0060-tool-binding-and-mcp-source.md)

默认预设安装 [`user-approval`](adr/0126-user-approval.md)。自定义预设需要审批时，在 `plugins` 清单安装该插件，并在对应预设中选择它。默认策略 `ask` 使用已认证的 Web 应答入口。无人值守预设可用 `{"name":"user-approval","config":{"policy":"never"}}` 自动拒绝所有需批准操作。移除插件或没有应答入口时也不会派发需审批操作。PTC 程序内的每个此类调用均单独询问，等待占用程序时限。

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

Notion MCP 也有一组一等配置，默认开放授权工作区中的页面搜索与正文读取。

```env
PERSONAL_AGENT_NOTION_MCP_ENABLED=true
NOTION_TOKEN=your_notion_integration_token_here
PERSONAL_AGENT_NOTION_MCP_TOKEN_ENV=NOTION_TOKEN
PERSONAL_AGENT_NOTION_MCP_TOOLS=API-post-search,API-retrieve-page-markdown
```

启用后会注册：

- `mcp__notion__api_post_search`：搜索当前 Notion integration 授权可见的页面和 data source。
- `mcp__notion__api_retrieve_page_markdown`：读取指定 Notion 页面 Markdown 正文。

默认 stdio 命令是 `npx -y @notionhq/notion-mcp-server`。这些工具都声明为 `public_agent`、`low` 风险、`external_network`、`notion:workspace:read`，并通过 ToolGateway 统一执行审计、超时、重试和限流。当前 preset 不映射 `update-page-markdown`、`move-page`、评论、data source 更新等写操作；这些能力应作为单独 workflow 接入，并声明中高风险、确认和幂等策略。

`PERSONAL_AGENT_MCP_SERVERS` 接收一个 JSON 对象。每个启用的服务先握手并发现完整工具目录，随后只发布 `tools` 允许列表中的远端工具。映射填写 `remote_name` 和部署治理字段。调用名由服务标识和远端原名生成，描述以及输入与输出 Schema 来自服务发现。

| 字段 | 含义 |
| --- | --- |
| `required` | 默认 `true`，首次发现失败即拒绝启动。可选服务失败时，其目录暂不可用，其余服务继续。 |
| `tool_loading` | 默认 `eager`。设置为 `on-demand` 时，模型先按 Step Context 中的目录选择准确名称，从下一步起可调用。 |
| `business_effect` | `read`、`write` 或 `may_write`。默认 `may_write`。 |
| `concurrency` 和 `retry_safe` | 默认 `exclusive` 和 `false`。经确认的读取可分别声明 `parallel` 和允许重试，实际重试次数来自 `max_retries`。 |
| `side_effects`、`allowed_domains` 和 `permission_scope` | 声明出网等副作用、允许域名和业务权限。 |
| `output_schema` | 可选业务消费约束。远端声明的 `outputSchema` 先独立校验。 |

`http` 使用 `endpoint`、`headers` 或 `authorization`。支持 Streamable HTTP 响应和服务协商的通知订阅。`stdio` 使用 `command`、`args` 和显式 `env`。子进程仅继承启动所需环境和显式绑定变量，例如 `${GITHUB_PAT}`。发现通知会暂停对应服务的新派发，完整目录刷新后恢复。

普通工具只需映射和治理字段。参与业务等价选择的工具还须一并填写 `semantic_domains`、`resource_types`、`operations`、`trust_level`、`credential_mode`、`data_egress_class`、`attestation_status`、`freshness_profile`、`output_contract`、`evidence_contract` 和 `failure_semantics`。

使用通用配置接入 GitHub 只读工具的示例。

```env
GITHUB_PAT=your_github_personal_access_token_here
PERSONAL_AGENT_MCP_SERVERS={"enabled":true,"servers":[{"server_id":"github","transport":"stdio","command":"docker","args":["run","-i","--rm","-e","GITHUB_PERSONAL_ACCESS_TOKEN","-e","GITHUB_READ_ONLY","ghcr.io/github/github-mcp-server"],"env":{"GITHUB_PERSONAL_ACCESS_TOKEN":"${GITHUB_PAT}","GITHUB_READ_ONLY":"1"},"tools":[{"remote_name":"search_code","business_effect":"read","concurrency":"parallel","retry_safe":true,"permission_scope":"github:repo:read","side_effects":["external_network"],"allowed_domains":["github.com"]},{"remote_name":"get_file_contents","business_effect":"read","concurrency":"parallel","retry_safe":true,"permission_scope":"github:repo:read","side_effects":["external_network"],"allowed_domains":["github.com"]}]}]}
```

部署时配置中的工具名和路径授权应与当前目录及业务入口一致。工作区确认接入见 [MCP 工作区配置](mcpDesign/README.md#523-工作区变更确认与接续)。

## GPT Researcher A2A 配置

默认安装 `gpt-researcher` 宿主插件。自定义部署将它加入顶层 `plugins`，并在使用委派的主预设选择 `delegation`。主预设用 `external_agents` 选择可派工的外部成员，`children` 只约束本地成员。其他受信任提供方用 `Plugin(host_services=(factory,))` 返回 [ExternalAgent](../src/personal_agent/agents/gateway.py)，传入唯一身份及适配器。仅声明身份表示禁用。适配器在 `SubagentProfile.target_digest` 声明 64 位小写十六进制目标摘要。更换目标须更新摘要。详见[绑定和恢复](workflow/gpt-researcher-a2a-workflow.md)。没有主预设使用委派时，运行时无需启动网关。详见[内置工厂](../src/personal_agent/plugins/catalog.py)。

本工程可把已部署的 `gpt-researcher` A2A JSON-RPC 后端注册为外部 Agent `gpt_researcher`，由 AgentGateway 治理 `ChildAgentRunRecord` / `ChildAgentRunEvent` / `ChildAgentArtifactIndex`。后端必须同时加载基础 Compose 与 Provider 覆盖，避免回落到 `gpt-researcher/.env` 中的另一套模型配置：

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

## Firecrawl 配置

Firecrawl 仅作为可选的 URL 正文读取 Provider，不再提供 Web Search：

```env
FIRECRAWL_API_KEY=your_firecrawl_key
FIRECRAWL_BASE_URL=https://api.firecrawl.dev
FIRECRAWL_TIMEOUT_MS=60000
PERSONAL_AGENT_URL_CAPTURE_PROVIDER=firecrawl
```

`PERSONAL_AGENT_URL_CAPTURE_PROVIDER` 控制 URL 正文读取。搜索服务另由 `PERSONAL_AGENT_WEB_SEARCH_*` 配置。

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

完整边界见 [可观测与治理边界](topics/observability-governance.md#2-llm-trace-脱敏策略)。
