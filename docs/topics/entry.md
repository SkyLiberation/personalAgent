# 入口层说明

本文拥有 Web、CLI 和飞书入口的适配职责与当前调用路径，具体 HTTP 字段由 [API](../api.md)拥有。
入口只做协议适配、身份解析和输入校验；开放语义由 Conversation 模型提出 typed Proposal，
权限与机械不变量由治理代码判断，入口不得补业务语义。

## 设计目标

入口层的目标是让不同来源的请求都能进入同一个 Agent 运行时，而不是各入口各写一套业务逻辑：

- Web API 负责 HTTP 参数接收、鉴权、响应和 SSE 推送
- 前端工作台通过 Web API 对话、上传附件和确认工作区变更
- CLI 提供文本对话入口
- 飞书长连接把 IM 事件转为内部 `EntryInput`
- `AgentService` 保持薄 facade，最终委托 `AgentRuntime` 中明确的 Conversation 或 Application
  use case

## 组件分层

### 1. Web API

代码位置：[api.py](../../src/personal_agent/adapters/web/api.py)、
[routes/](../../src/personal_agent/adapters/web/routes)、
[context.py](../../src/personal_agent/adapters/web/context.py)

作用：

- 创建 FastAPI 应用
- 初始化 settings 和 logging
- 通过 `WebAppContext` 装配 `AgentService` 和 `FeishuService`
- 通过 `routes.register_api_routes()` 注册分组 API 路由
- 校验 Web 来源，通过浏览器会话或请求头认证固定 owner，并按凭据授权管理能力
- 配置 CORS
- 通过 FastAPI lifespan 启动飞书长连接监听
- 托管构建后的前端静态资源

### 2. `AgentService`

代码位置：[service.py](../../src/personal_agent/orchestration/service.py)

作用：

- 作为入口层和 `AgentRuntime` 之间的薄 facade
- 由 Composition Root 注入运行依赖，不拥有领域事实
- 暴露稳定方法给 Web、CLI、飞书等入口调用

当前入口层主要通过这些方法进入运行时：

- `converse()`
- `list_tools()`
- `execute_tool()`

### 3. `cli/main.py`

代码位置：[cli/main.py](../../src/personal_agent/adapters/cli/main.py)

作用：

- 提供本地命令行入口
- 按命令装配 `AgentService` 或对应领域执行依赖
- 文本 `entry` 转换成 `ConversationMessage` 并调用 `converse()`
- 输出 JSON 或文本结果

当前 CLI 命令：

- `entry`：文本对话

### 4. `FeishuService`

代码位置：[service.py](../../src/personal_agent/adapters/feishu/service.py)

作用：

- 使用飞书官方 SDK 长连接接收消息事件
- 将飞书消息标准化为 `FeishuIncomingMessage`
- 下载飞书文件并写入本地 uploads
- 注册飞书群聊消息加载端口，由明确的业务入口按需调用
- 文本对话转换成 canonical Conversation contract；文件和固定业务命令进入对应 Application
  use case
- 将结果回复到飞书消息或群聊。已登记的事件重投读取原轮次，在原会话发送 `恢复轮次 <turn_id>` 可显式恢复。

## Web API 入口

Web 提供 Conversation、Artifact、工具和管理接口。端点、字段、鉴权及失败响应由 [API](../api.md)统一维护，本页只说明入口适配与调用路径。

## 统一入口路径

### Web entry

标准 entry 路径：

```text
HTTP request
  -> web/routes/conversation.py
  -> ConversationMessage + authenticated principal
  -> AgentService.converse()
  -> ConversationService.respond()
```

适用于：

- `POST /api/conversation/sessions/{session_id}/inputs` 持久受理补充或后续任务。用 `GET /api/conversation/sessions/{session_id}/observe` 跟随输入回执、轮次、审批项和交付。

### 飞书 entry

飞书消息路径：

```text
Feishu long connection event
  -> FeishuIncomingMessage
  -> optional file download
  -> text conversation: AgentService.converse() with channel session and event identity
  -> file/group/business command: corresponding explicit Application use case
  -> Feishu reply
```

### CLI entry

CLI 文本 `entry` 是 canonical Conversation contract 的适配器：

```text
CLI command
  -> ConversationMessage
  -> AgentService.converse(source_platform="cli")
  -> ConversationService.respond()
```

省略 `--session-id` 创建新会话。后续用 `--session-id <session_id>` 续聊，脚本重试沿用原 `--client-request-id`。恢复运行用 `--resume-turn-id <turn_id>`。

#### CLI 参数解析

`CLI-ENTRY-INPUT-01` 将参数校验和消息构造从 `entry()` 移到同文件的私有函数。调整命令参数规则时，可直接查阅解析函数。该函数在装配服务前返回可提交的 `ConversationMessage`，或在恢复参数合法时返回 `None`。`entry()` 随后选择主体并沿原会话入口提交或恢复轮次。[CLI 源码](../../src/personal_agent/adapters/cli/main.py)

验收要求 `personal-agent entry` 的帮助及 9 条无效输入的退出码、标准输出和标准错误与改前一致，并要求展开私有函数后整个模块的 Python AST 与改前一致。2026-12-09 两项对照均通过。CLI 样本覆盖空 ID、缺少输入、提交与恢复冲突、恢复携带创建或请求选项、空白和超长消息。合法输入传递、服务调用顺序及待处理和恢复分支采用源码对照验证。

## 当前能力

Web 宿主推进已受理输入，CLI 和飞书文本入口直接调用对话执行用例。Web SSE 读取会话提交。Artifact 和工作区变更通过各自入口处理，业务事实及恢复由对应服务维护。

## 已知限制

### 1. 统一的是契约与边界，不是一个总编排图

Conversation 使用统一消息、身份、作用域和结果契约。Artifact 有独立入口。依赖装配与状态责任见[当前核心架构](../architecture/core-architecture-current-state.md)。

### 2. CLI 与 HTTP 的操作范围不同

CLI 命令见上文。独立文件上传和工作区变更确认通过 HTTP API 提供。

### 3. 飞书入口是后台线程处理，缺少更完整的任务状态反馈

飞书长连接需要快速接收事件，因此当前实现采用事件线程快速接收、后台线程处理。它可以完成回复，但还没有 Web 侧类似的结构化进度事件或步骤面板反馈。

### 4. 用户身份模型仍较轻量

Web 通过固定 owner 访问实例业务，SSE 与普通请求共享同源校验和认证。飞书侧可配置是否使用默认用户。Web 与飞书各自认证。CLI 与飞书的独立用户 ID 中禁止使用冒号，它是完整主体键的分隔符。身份及隔离的实际边界见 [Context](context-engineering.md#visibility-的定义与分层)，不从入口数量推导组织级权限能力。

### 5. 流式语义仍有限

SSE 先提供一致快照，再按会话提交位置发送增量。已认证客户端可凭应用到的游标续读。执行恢复仍要求显式选择原轮次。[SSE 响应](../api.md#sse-响应)

## 证据与后续准入

当前已执行的用户结果与限制见[评测盘点](../evals/02-current-case-inventory.md)。待验证方案见[候选索引](../optimization/to_verify/README.md)。入口能力列表描述现有调用路径。
