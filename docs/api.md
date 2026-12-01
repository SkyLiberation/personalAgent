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

返回当前已注册工具的名称、描述与 `exposure`。注册清单不代表普通 Conversation 的可调用清单；曝光与准入规则见[工具专题](topics/tools.md#注册与曝光)。

示例响应：

```json
[
  {"name": "web_read", "description": "读取指定 URL 的网页正文", "exposure": "public_agent"}
]
```

---

## `POST /api/tools/{name}/execute`

执行指定名称的工具，仍经过 Gateway 与 Policy。Gateway 从请求认证结果取得主体，工具参数按注册契约校验。直接执行接受 `public_agent` 与 `scoped_agent`，管理工具要求管理 Key，普通凭据调用返回 `403`。工作流内部工具由其应用服务调用。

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

普通对话按认证主体和 `session_id` 接续。请求只提交本轮用户原话。历史来源见 [Session、Turn 与 Step 生命周期](optimization/to_verify/conversation-loop-boundaries.md#320-sessionturn-与-step-生命周期)。

模型根据用户原话和当前获得的工具选择动作。提交文件时，先上传 Artifact，再在本轮请求中附上引用。

### `POST /api/conversation/turns`

请求示例：

```json
{
  "session_id": "file-review-1",
  "text": "请汇总附件中的验收条件",
  "create_session": true,
  "client_request_id": "question-1"
}
```

Web 响应由 `ConversationTurnResponse` 定义，包含 `turn_id`、`session_id`、
`disposition` 和一条 assistant `message`。需要确认的工作区动作返回 `pending_confirmation`。
`disposition` 可能为 `answer`、`clarification_required`、`confirmation_required`、`plan_ready`、
`limitation` 或 `failed`。明确要求本次响应后继续运行并稍后查询或调整时，当前返回
`limitation`，不会创建后台任务。

首轮提交 `create_session: true`。续聊沿用 `session_id`，省略 `create_session`，提交新的 `client_request_id` 和本轮 `text`。会话不存在或不属于当前主体时返回 404。重复创建已有会话返回 409。

同一主体在同一 Session 重用 `client_request_id` 时，原话、按序原件引用和创建意图必须一致，差异返回 409。重复提交返回原 Turn 的交付结果或确认事项。暂时无法交付时返回 202、`disposition="pending"` 和原 `turn_id`。末轮阻止下一轮提交时返回 409，已登记时 `detail.turn_id` 给出原轮次身份。处理原轮次后可重试本次新输入。

用户要求先审阅时，`plan_ready` 返回待审 `working_plan`；恢复原 Turn 可取得原待审计划。请求继续接受 `interaction_mode` 字段，清单是否暂停由用户要求和计划工具的 `wait_for_user` 决定。[工作清单工具](context/local-tools.md#5-conversation-直接声明的本地动作)

Conversation Runtime 失败的 REST `detail` 为安全对象，含 message、reason_code、failure_stage、retryable；可得时附 provider_status_code／provider_response_complete。模型输出协议无效投影本地 502，请求超时 504，实际临时过载 503，本地实现或持久化异常 500；明确输入校验、权限和冲突仍沿各自契约。**本地 HTTP 状态不是上游实际状态。** 例如完整模型响应无法按当前输出协议消费时：

```json
{
  "detail": {
    "message": "模型输出不符合当前协议，无法完成本次请求。",
    "reason_code": "structured_output_invalid",
    "failure_stage": "provider_structured_decode",
    "retryable": false,
    "provider_response_complete": true
  }
}
```

缺少上游状态时省略该字段，不以本地 502 代填。此投影不含模型原文、内部异常栈或密钥，依据见 [ADR 0045](adr/0045-native-intent-loop-and-recorded-model-output.md)。

请求可附 `input_artifact_refs`（默认为空），仅接受当前认证主体拥有的确切 Artifact 引用。首次调用前校验，恢复使用该 Turn 已冻结的消息与引用。

响应的 `resources` 每项为 `{resource, download_url}`：`resource` 是原 Artifact 元数据，`download_url` 是正式下载路径，上传响应复用同一包装。内部 `ConversationTurnView` 保持原元数据类型，文件引用不包含宿主路径。下载通过当前 Cookie 或请求头凭据鉴权。

研究实验只在许可部署、主体和开发原件绑定后启用，实现及验收状态见[研究 Spec](optimization/to_verify/knowledge-decision-delivery.md)。

### `POST /api/conversation/turns/{turn_id}/workspace-changes/decision`

工作区会话在适用部署中返回 `kind=workspace_changes`、`command_digest` 和有序的 `changes`。已认证用户提交原 `command_digest` 和 `decision`（`approve` 或 `reject`），服务端从 Turn 定位所属 Session。响应包含摘要、整体状态和按批准顺序记录的执行结果。相同决定重复提交返回原回执，并发处理或决定冲突时返回 409，其他主体或错误摘要返回 404。取得回执后调用原 Turn 的恢复入口。执行成功时模型消费实际回执并继续交付，拒绝或结果未知时展示对应状态。

配置入口允许名单时，对话、SSE 和直接工具 API 的未授权请求在执行前返回 403。认证与工作区部署配置见 [MCP 接入 Spec](mcpDesign/README.md#523-工作区变更确认与接续)。

### SSE 响应

对同一个 `POST /api/conversation/turns` 请求发送 `Accept: text/event-stream`，通过有效浏览器 Cookie 或请求头凭据鉴权。校验失败且未登记时返回常规 HTTP 错误。登记后，第一条 `status` 事件携带 `turn_id` 与 `session_id`。运行完成后发送 `answer_delta` 和 `done`，`done` 携带处置、身份及适用的待确认事项。答案分块来自已交付文本。

原轮次暂未交付时发送 `pending`。登记后的错误通过 `error` 发送，数据含 `status_code` 及安全 `detail`。Cookie 会话撤销或到期后，连接停止发送业务事件，已登记 Turn 沿用原执行规则。连接断开时，可凭 `turn_id` 查询，或用同一请求键、原话、附件和创建意图重提。恢复运行使用原 Turn 的 `/resume`。

### Turn 查询与恢复

- `GET /api/conversation/sessions` 返回已认证主体的会话摘要，包括 `session_id`、`title` 和 `latest_turn_id`。
- `GET /api/conversation/sessions/{session_id}/turns` 返回有序的用户可见历史，包括 `turn_id`、`messages`、`input_artifacts` 及处置。其他主体或未知会话返回 `404`。两项查询均只读取 Journal，不触发执行。
- `GET /api/conversation/turns/{turn_id}` 读取当前主体拥有的已提交 Turn，包括主决策的
  `step_no`。跨作用域或未知 Turn 返回 `404`。
- `POST /api/conversation/turns/{turn_id}/resume` 恢复原 Turn。服务端读取
  已冻结的消息、原件引用和执行绑定。正在执行时按会话锁返回冲突，已交付则返回原结果。

### Artifact 原件与成果内容

`POST /api/artifacts/upload` 使用 multipart 的 `file` 保存原件，返回 `resource` 元数据及 `download_url`。

`GET /api/artifacts/{resource_id}/revisions/{revision}` 按当前认证主体恢复确切引用，校验原始字节摘要与长度后下载。缺资源或非 owner 返回 `404`，非法引用或完整性失败返回 `422`；下载返回已核验字节，不暴露存储路径。

旧 `POST /api/entry/upload`、`GET /api/entry/runs` 和
`POST /api/entry/runs/{run_id}/resume` 已删除并返回 `404`。文件上传使用上述 Artifact 入口。Conversation 恢复事实由 Interaction journal 与公开
`turn_id` 合约拥有，不再暴露 LangGraph run snapshot。

---

## Research

应用内 Research 已退役，原 `/api/research/*` 端点返回 `404`。当前会话通过 Conversation 入口按授权使用网页、文件和外部工具。[退役决定](adr/0062-remove-research-tools.md)

## 飞书长连接

当前飞书接入方式使用飞书官方 SDK 长连接（非 HTTP webhook）。

行为说明：

- FastAPI 启动时会自动调用飞书长连接监听器
- 已订阅 `im.message.receive_v1`
- 收到事件后，会把消息转成内部 `FeishuIncomingMessage`
- 文本对话调用 `AgentService.converse(...)`
- 最终优先使用 `message_id` 回复原消息

日志关键字：

- `Feishu long connection startup requested`
- `Feishu long connection thread started`
- `connected to wss://...`
- `Feishu long connection event accepted`
- `Feishu reply sent`
