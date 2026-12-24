# 后端接口

主要接口定义位于
[adapters/web/routes/](../src/personal_agent/adapters/web/routes)，应用装配位于
[adapters/web/api.py](../src/personal_agent/adapters/web/api.py)。

## Web 鉴权与登录

每个实例使用固定主体 `personal-agent:owner`。脚本通过 `Authorization: Bearer <key>` 或 `X-API-Key` 鉴权。需要管理权限的审计接口使用独立管理 Key。普通业务接口对两种 Key 使用同一归属。请求在认证后提交废弃的顶层 `tenant_id` 或 `user_id` 会收到 `422`，类型化资源引用仍包含完整归属。

- `POST /api/auth/session` 接受 `{"owner_key":"…"}` 或 `{"launch_code":"…"}`，成功返回 `204` 并设置 `HttpOnly`、`SameSite=Strict` 的主机专用 Cookie。HTTPS 来源同时设置 `Secure`。浏览器会话的绝对期限为 8 小时，启动码在本机发布后 60 秒内只可兑换一次。
- `GET /api/auth/session` 校验当前 Cookie，返回 `204` 或 `401`。`DELETE /api/auth/session` 返回 `204`，撤销会话并清除 Cookie。退出、到期或重启使旧会话失效。
- `Host` 与允许的地址不匹配返回 `400`，来源不受信返回 `403`。Cookie 提交写操作需要同源 `Origin` 或 `Referer`。凭据缺失或失效返回 `401`，权限不足返回 `403`，其他主体的资源按资源契约返回 `404`。

设置及反向代理要求见[部署说明](deploy.md#5-启动后端)。

## `GET /api/health`

服务已启动时返回 `{"status":"ok"}`。

## `GET /api/tools`

返回默认主预设中 Web 清单可见工具的名称、描述与 `exposure`，包括 `public_agent`、`scoped_agent` 和 `admin`。注册清单不代表普通 Conversation 的可调用清单；曝光与准入规则见[工具专题](topics/tools.md#注册与曝光)。

示例响应：

```json
[
  {"name": "web_read", "description": "读取指定 URL 的网页正文", "exposure": "public_agent"}
]
```

---

## `GET /api/capabilities/inventory`

鉴权后读取[部署清单](../src/personal_agent/capabilities/inventory.py)。不带凭据返回 401。此接口不接收会话或预设参数。

| 字段 | 含义 |
| --- | --- |
| `installed_plugins` | 先依次列出宿主必装的 `agent`、`agent-loop`、`tools`、`llm`、`system-prompt`、`session-data`、`session-projection`、`session-store`，再依次列出 [`model_plugins`、`tool_plugins` 和 `plugins`](env.md#运行时插件) 中的声明。各组保持配置顺序，名称去重，不包含配置内容。 |
| `presets[]` | 每个预设的 `id`、角色 `role`（`default`、`root` 或 `child`）、插件名 `plugins`、本地成员声明 `children`、会话工具上限 `tools`、本地注册定义 `local_tools` 与已发现的 MCP 工具名 `mcp_tools`。`external_agents` 列出当前预设选中的已启用外部成员。 |
| `presets[].contributions[]` | 按预设顺序列出插件名 `name` 及状态 `state`。`services_only` 表示只声明服务，`empty` 表示工厂返回空贡献，`contributed` 表示有会话贡献。`tools` 列出静态和当前已发现的动态工具，`local_operations` 列出会话本地操作。`hooks` 只统计 Agent 同步扩展，`prompt_providers` 单独统计预设声明的提示提供方数量。实际生成的区块数随步骤变化。另有控制、动态来源的数量及 `parent_services` 标记。清单不执行新发现，也不返回插件私有配置。 |
| `mcp_connectors`、`mcp_sources` | 部署映射、发现情况和来源连接状态。 |
| `a2a_agents` | 委派网关收集的外部成员声明。禁用时没有可调用的成员资料。 |

注册定义包含可能被会话上限排除的工具。实际会话还会检查身份、授权和本步状态。[工具曝光](topics/tools.md#注册与曝光) · [预设配置](env.md#运行时插件)

## `POST /api/tools/{name}/execute`

在默认主预设执行指定名称的工具，仍经过 Gateway 与 Policy。Gateway 从请求认证结果取得主体，工具参数按注册契约校验。直接执行接受 `public_agent` 与 `scoped_agent`，管理工具要求管理 Key，普通凭据调用返回 `403`。工作流内部工具由其应用服务调用。

请求体：

```json
{
  "kwargs": {
    "url": "https://example.com/article"
  }
}
```

示例响应：

```json
{
  "ok": true,
  "data": {"format": "web-source-text-v2", "source_url": "https://example.com/article", "provider": "builtin", "source_text": "..."},
  "error": null
}
```

工具集合由运行时注册表返回，参数由各工具的 `ArgsSchema` 校验。例如 `web_search` 接受 `query` 与可选 `limit`，`web_read` 接受 `url`。完整契约与代码入口见[工具专题](topics/tools.md)。

---

## Conversation

普通对话按认证主体和 `session_id` 接续。新输入携带本次文本及可选附件引用，历史由服务端读取。历史来源见 [Session、Turn 与 Step 生命周期](optimization/to_verify/conversation-loop-boundaries.md#320-sessionturn-与-step-生命周期)。

模型根据用户原话和当前获得的工具选择动作。提交文件时，先上传 Artifact，再在本轮请求中附上引用。

### `POST /api/sessions`

发送首条消息前，先用独立的 `client_request_id`（1 至 200 个字符）创建主会话。可选的 `preset` 指定[主预设](env.md#运行时插件)，省略使用第一个主预设。未知或成员预设返回 `422`。服务端返回 `201` 和 `session_id`、`preset`、`created_at`。同一认证主体以相同请求号和参数重试返回原回执，改动参数返回 `409`。不能提交自选会话 ID。

空会话立即出现在列表中，标题为“新对话”，`latest_turn_id` 为 `null`。可选择模型、查询空历史或订阅快照。创建与读取都不会触发模型调用。[会话身份与控制器](adr/0124-session-controller.md)

### `POST /api/sessions/{session_id}/inputs`

普通首发或续聊提交 `mode: "followup"`、`client_request_id`、本次 `text` 及可选的有序 `input_artifact_refs`。输入仅针对已创建的会话。未知会话返回 `404`，额外传入创建标记或预设返回 `422`。原绑定失效后继续提交返回 `409`，已排队但未接入的输入变为 `undelivered` 并注明 `preset_changed`。`plan_mode: true` 或 `/plan <任务>` 让本项在被接纳时进入正式规划。补充当前轮提交 `mode: "steer"`、`target_turn_id`、`client_request_id` 和纯文本。受理完成立即返回 `202`，执行由会话宿主驱动。

回执包括 `sequence`、`mode`、`state`、目标和接入轮次，以及适用的阻塞轮和原因。状态为 `queued`、`bound`、`withdrawn` 或 `undelivered`。同一认证主体和会话以原请求标识及原业务字段重试可查到当前回执；复用标识提交不同字段返回 `409 request_conflict`。补充目标已关闭返回 `409 target_closed`。

`GET /api/sessions/{session_id}/inputs` 支持 `after` 和 `limit`。末尾加 `/{request_id}` 查询单条；对同一路径执行 `DELETE` 撤回排队项，已接入返回 `409 already_bound`。等待问题答复、计划审阅、工具审批或后台交付时，后续轮保持排队。会话或输入不属于当前主体时返回 `404`。

已接入的轮次通过历史或只读订阅观察，交付可为 `answer`、`question_required`、`confirmation_required`、`plan_ready`、`waiting_results`、`limitation` 或 `failed`。作业回报可以由同源 Goal 或独立结果轮接收，历史用 `goal_round` 和 `job_result_origin_turn_id` 区分来源。

`PUT /api/sessions/{session_id}/plan-mode` 接受 `client_request_id`、`action`（`enter` 或 `cancel`）和可选 `target_turn_id`。空闲时的 `enter` 绑定下一个直接人类请求。运行中的选择在原任务下一安全步骤边界生效。原轮已开始非规划安全执行时拒绝事前审阅。

轮次的 `pending_interaction` 给出当前请求的 `type`、`request_id` 与展示内容。`user-questions/request` 的 `intent=question` 携带问题原文，`intent=plan-review` 携带原计划及修订。向 `POST /api/sessions/{session_id}/turns/{turn_id}/questions/{request_id}/answer` 提交 `{"answer":"用户原话"}`，或提交原计划的 `plan_id`、`revision`、`decision`（`approve`、`revise`、`cancel`）。要求修改时附 `feedback`。宿主接续原轮；普通聊天仍按会话输入排队。同一答复可重试，冲突答复或过期版本返回 409。[会话交互契约](adr/0077-conversation-user-interactions.md)

`POST /api/sessions/{session_id}/turns/{turn_id}/stop` 停止待答的澄清、待决的执行审批，或尚未取得派发权的模型重试。原轮登记停止原因，尚未派发的操作不执行。原轮已有不可中止的执行或没有可停止的等待时返回 409。认证主体与会话或轮次不匹配时返回 404。关闭浏览器连接只结束订阅。

Conversation Runtime 的失败详情包括 `message`、`reason_code`、`failure_stage`，可得时附 `provider_status_code` 和 `provider_response_complete`。模型输出协议无效返回 502，请求超时返回 504，临时不可用或套餐耗尽返回 503，实现及持久化异常返回 500。MiniMax 套餐耗尽的 `reason_code` 为 `provider_quota_exhausted`，`provider_status_code` 可为 429。上游与本地 HTTP 状态分别记录。完整模型响应无法消费的示例如下。

```json
{
  "detail": {
    "message": "模型输出不符合当前协议，无法完成本次请求。",
    "reason_code": "structured_output_invalid",
    "failure_stage": "provider_structured_decode",
    "provider_response_complete": true
  }
}
```

缺少上游状态时省略该字段，不以本地 502 代填。此投影不含模型原文、内部异常栈或密钥，依据见 [ADR 0045](adr/0045-native-intent-loop-and-recorded-model-output.md)。

请求可附 `input_artifact_refs`（默认为空），仅接受当前认证主体拥有的确切 Artifact 引用。首次调用前校验，恢复使用该 Turn 已冻结的消息与引用。

响应的 `resources` 每项为 `{resource, download_url}`：`resource` 是原 Artifact 元数据，`download_url` 是正式下载路径，上传响应复用同一包装。内部 `ConversationTurnView` 保持原元数据类型，文件引用不包含宿主路径。下载通过当前 Cookie 或请求头凭据鉴权。

研究实验只在许可部署、主体和开发原件绑定后启用，实现及验收状态见[研究 Spec](optimization/to_verify/knowledge-decision-delivery.md)。

### `POST /api/sessions/{session_id}/turns/{turn_id}/approvals/{request_id}/decision`

`approval/request` 携带原因、`command_digest` 和操作明细。工作区展示有序变更清单，普通 MCP 展示提供方、工具和可审参数。认证用户提交 `command_digest` 与 `decision`（`approve` 或 `reject`）。答复返回决定回执，原轮自动恢复。执行结果见原轮观察与历史。重复同一决定返回相同回执，冲突决定或摘要不符返回 409，找不到该主体的请求返回 404。

配置入口允许名单时，对话、SSE 和直接工具 API 的未授权请求在执行前返回 403。认证与工作区部署配置见 [MCP 接入 Spec](mcpDesign/README.md#523-工作区变更确认与接续)。

### 等待会话收工

向 `POST /api/sessions/{session_id}/wait` 发送一次请求。服务在同一提交位置确认根会话已空闲、已受理成员的执行结果均已送达、当前可执行的输入与后续轮次已处理，然后返回 `session_id`、提交序号 `sequence`、末轮 `turn_id`、`disposition` 和可见答复 `answer`。需要用户答复或批准时，可从返回状态识别该停顿。空闲时重复调用可直接读取当前结果。未知会话、其他主体会话或直接访问子会话返回 404。可选正数参数 `timeout_seconds` 到期返回 408；超时或断开仅结束这次等待。等待的事实来源见[会话观察决定](adr/0068-web-session-observation.md)。

### SSE 响应

用 `GET /api/sessions/{session_id}/observe` 跟随会话。首次读取返回 `snapshot`，包含 `as_of_seq`、`turns`、`inputs`、`goal` 及游标。后续 `changes` 覆盖 `after_seq < seq ≤ through_seq`，`items` 依提交顺序保留变更引用，`turns`、`inputs` 和 `goal` 提供合并后的投影。答复、进展、待确认状态和可下载成果随已提交轮次发送。Goal 的进程激活状态由独立的 `/goal` 查询提供。

轮次的 `messages` 逐条返回 `kind`、`text` 和 `source`。类型为 `request`、`question_reply`（按问题引用提交的用户原文）、`supplement`、`progress`、`waiting`、`answer` 或 `notice`。来源记录 `turn_id`、首次可见的 `revision`、`seq`、`ordinal`、提交内的 `item_no` 及轮次消息 `slot`。重新读取后取得同一条已提交进度的同一来源。正文相同的不同消息槽位各自保留。[共享消息投影](adr/0070-observation-read-model.md)

轮次的 `activity` 返回 `state` 和 `active`。状态为 `pending`、`waiting_user`、`waiting_results` 或 `finished`，人工等待的明细由同轮 `pending_interaction` 提供。活动项的 `kind` 为 `model_preparing`、`model_waiting`、`tool_processing`，携带主步骤、调用身份、适用的尝试或工具调用 ID，以及证明现态的轮次修订。工具只返回用于展示的名称。`changes` 内的 `kind=activity` 项登记来源、修订及 `started` 或 `settled` 转换。模型等待以真实派发为据，工具活动以调度器接手为据。刷新、断线续读和查历史按固定的已发布修订计算。[活动与保护边界](adr/0071-session-activity.md)

SSE 的 `id` 是同一认证主体、会话和读视图的游标。持有上个视图的客户端可以用 `Last-Event-ID` 或 `after` 续读。两者不一致或游标无效返回 `400`，会话不存在返回 `404`。同库游标对应区间已截断时发出 `reset: true` 的新快照，客户端替换原视图。观察只读，执行恢复另用原轮的 `/resume`。[提交与读取边界](adr/0068-web-session-observation.md)

### 原任务与交付

`GET /api/sessions/{session_id}/tasks/{origin_turn_id}` 从已接纳的原用户轮查看原始要求、已接入的补充、答复和作业阶段。每项带提交位置及适用的 Turn 修订。独立结果轮从实际来源关联。同源 Goal 轮在领取作业后加入原任务。已提交交付的成果可下载，下载时重新验证引用。

`kind=message` 的 `message` 与聊天使用同一消息契约，阶段和成果由 `kind=turn` 条目提供。原始要求在 `request`，补充输入和作业结果保留独立条目。

首屏返回 `as_of_seq`、会话 `cursor` 和可选的 `next`。可用 `at` 固定到先前应用的会话游标，以 `after` 传入上页的 `next`。分页固定原水位，按首次提交的 `(seq, ordinal, item_no)` 翻页。`limit` 默认 30，范围 1 到 100。游标无效返回 `400`，原任务不可见返回 `404`，水位已失效返回 `409`。[任务归属与历史来源](adr/0069-task-outcome-evidence.md)

### 会话模型选择

`GET /api/sessions/{session_id}/model` 返回 `revision`、已授权 `options`、已保存的 `selection`、有效的 `next_selection`、`current_step` 和 `last_dispatched`。首次未选时版本为 0，`selection` 为空，下步使用部署默认。当前步骤包含编号和选择。最近派发包含步骤、逻辑调用、实际尝试以及该尝试的路由、配置版本和显式及有效档位。

`PUT /api/sessions/{session_id}/model` 接受 `expected_revision` 和 `selection`。选择包含 `route_id`、`model_id` 和可为空的 `explicit_effort`。并发冲突返回 `409` 及 `detail.current`，目录外或不可用的选择返回 `422`，不可见会话返回 `404`。相同选择在当前修订重复提交保持修订不变。成功更新通过 SSE 的 `kind=model` 公开新选择修订。读取和修改均不会触发模型调用。[步骤与派发边界](adr/0072-session-model-selection.md)

### 会话沙箱与任务盘

`GET /api/sessions/{session_id}/sandbox-mode` 返回 `selection`（`mode`、`revision`）和部署允许的最高模式 `maximum`。未选择时使用部署默认，修订为 0。`PUT` 接收 `mode` 和 `expected_revision`，模式为 `read-only` 或 `workspace-write`。过期选择返回 `409` 和 `detail.current`，执行占用返回 `409` 和 `sandbox_mode_busy`，超出部署上限返回 `422`。实际选择变化通过会话 SSE 的 `kind=sandbox_mode` 公开。未绑定沙箱或不可见的会话返回 `404`。

`DELETE /api/sessions/{session_id}/workspace` 关闭本会话的保留任务盘。操作先确认旧 Bash 退出，再清除暂存文件和文件观察版本。仍有执行时返回 `409`，成功及重复关闭返回 `204`，没有任务盘绑定或不可见时返回 `404`。关闭状态在重启后继续有效。这些会话控制入口不发起模型调用。[工作区授权与生命周期](adr/0076-session-workspace-sandbox.md)

### 会话 Goal

Web 进程关闭 Goal 装配时，本节的两个接口返回 404。[部署配置](env.md)

`GET /api/sessions/{session_id}/goal` 读取当前认证主体的会话目标。无目标时返回 `{"goal":null}`。有目标时返回目标身份、版本、阶段、轮数和进程激活状态。

`POST /api/sessions/{session_id}/goal` 接收 `{"text":"/goal 核对本周账单"}`，也接受 `/goal edit <目标>`、`/goal pause`、`/goal resume` 和 `/goal clear`。用户可以在自动轮执行期间暂停。会话历史中的 `goal_round` 标识系统自动轮，重新打开页面可以查看其交付。[会话 Goal 决定](adr/0066-session-goal.md)

### Turn 查询与恢复

- `GET /api/sessions` 返回已认证主体的会话摘要，包括 `session_id`、`title` 和 `latest_turn_id`。
- `GET /api/sessions/{session_id}/turns` 返回有序的用户可见历史，包括 `turn_id`、与观察流同契约的 `messages`、`input_artifacts`、成果 `resources` 及处置。其他主体或未知会话返回 `404`。两项查询不触发执行。
- `GET /api/conversation/turns/{turn_id}` 读取当前主体拥有的已提交 Turn，包括主决策的
  `step_no`。历史替换和调用来源绑定字段向已获该 Turn 访问权的管理员开放。跨作用域或未知 Turn 返回 `404`。
- `GET /api/conversation/turns/{turn_id}/metrics` 返回整轮授权快照及指标。可选 `step` 选择主步骤，`revision` 固定 Journal 修订，如 `?step=5&revision=12`。整轮含历史压缩等轮次级调用。普通 owner 可读取模型计量、工具声明及会话结果，网关审计仅在管理员已获该 Turn 读取权限后查询。范围参数无效返回 `422`，入口被拒绝返回 `403`，不可见的 Turn 或不存在的步骤、修订返回 `404`。[观测与指标契约](topics/observability-governance.md#13-按模型步骤查看工具调用)
- `GET /api/conversation/turns/{turn_id}/invocations/{invocation_id}/history` 返回该调用绑定的历史修订、有效节点和请求区块位置。管理员在同一已授权 Turn 内可用 `node` 展开直接来源、替换链和可用摘录，用 `search` 在该次冻结输入做字面查找。权限不足返回 `403`，未知或不可见的调用返回 `404`。原件缺失或绑定冲突分别标为 `missing`、`conflict`。模型提供方的实际派发另见运行指标。[历史来源契约](adr/0069-task-outcome-evidence.md)
- `GET /api/conversation/turns/{turn_id}/invocations/{invocation_id}/attempts/{attempt_id}/request` 允许轮次所有者以管理员身份读取已派发尝试的规范化 JSON 请求正文。按尝试摘要校验原件，响应带 `Cache-Control: no-store`。请求头和认证信息由传输层单独处理。
- `GET /api/sessions/{session_id}/metrics` 读取当前主体可见的完整会话。`turns` 按会话顺序列出轮次、Journal 修订及工具审计状态，已读到授权审计时还标出独立的 `audit_sample`。`metrics` 给出跨轮结果。子会话或不可见的会话返回 `404`。提供查询参数返回 `422`。[统计口径](topics/observability-governance.md#14-会话步骤与尝试的统计口径)
- `POST /api/sessions/{session_id}/turns/{turn_id}/resume` 恢复同一轮次。等待模型重试时返回 HTTP 202，包含 `turn_id`、`session_id`、`disposition=waiting_model_retry` 和最早可派发的 `retry_at`。历史和订阅在 `model_retry.retry_at` 发布同一时刻。已受理轮次的 `failure` 与同步 REST 的错误详情来自同一终态。 服务端使用原轮冻结的输入，已交付时返回原结果。

### Artifact 原件与成果内容

`POST /api/artifacts/upload` 使用 multipart 的 `file` 保存原件，返回 `resource` 元数据及 `download_url`。

`GET /api/artifacts/{resource_id}/revisions/{revision}` 按当前认证主体恢复确切引用，校验原始字节摘要与长度后下载。缺资源或非 owner 返回 `404`，非法引用或完整性失败返回 `422`；下载返回已核验字节，不暴露存储路径。

## 飞书长连接

启用飞书后，Web 宿主启动 SDK 长连接。飞书消息通过订阅事件进入对话，服务按原消息 ID 回复。权限、订阅事件和启动步骤见[飞书接入](deploy.md#52-飞书接入注意事项)。
