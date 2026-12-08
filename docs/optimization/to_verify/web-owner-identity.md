# Web 实例所有者与调用者身份 Spec

**问题编号** `WEB-CALLER-IDENTITY-001`　**日期** 2026-11-30　**状态** 后端已实现，验证按第 6 节记录

个人版默认把 **Agent Runtime 和 Web 页面部署在用户自己的电脑上**。FastAPI 同时托管构建后的页面和 API，用户用本机浏览器打开。一个实例服务一位所有者，后端把有效凭据解析成固定主体 `personal-agent:owner`。同一所有者有跨设备需求时，可以让其他设备访问同一个实例。各所有者使用独立实例及独立数据存储。

目标版本从空白业务存储启动，前端、后端和受影响评测客户端同版切换。这个前提决定了可以直接删除旧接口和身份映射。旧部署和评测归档按原版本保存。单 owner 是本 Spec 的部署范围决定，现有其他入口保留各自的受信身份来源。

## 1. 问题与依据

DeepSeek Harness 默认 Web 认证成功后为连接分配 `kind: "owner"`。Gateway 从连接的 `Peer` 读取调用者，`session.prompt` 只提交请求标识、会话标识、模式、内容及可选时区。personalAgent 采用这种身份归属。继续用现有 FastAPI、HTTP 和 SSE 处理请求及续接。参考版本为 `841f76d3c51966375ebed9b25512ebce4ac02079`。[Web 认证](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/host/authentication-token/src/index.ts#L31-L41) · [Gateway](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/api/gateway/src/index.ts#L776-L835) · [会话参数](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/api/session-controller/src/types.ts#L318-L331)

| personalAgent 当前行为 | 已核实的影响 |
| --- | --- |
| 已配置鉴权时，Web 从 API Key 查找主体，浏览器同时提供可编辑的用户标识。 | 部分路由校验两者是否一致，浏览器还用手填值划分会话恢复记录。一次身份设置要经过凭据和业务请求两条路径。[后端身份解析](../../../src/personal_agent/adapters/web/routes/_shared.py#L10) · [浏览器状态](../../../frontend/src/App.tsx#L140) |
| 空密钥配置下 Web 跳过鉴权。部分旧读接口直接按请求中的 `user_id` 选取范围，直接工具调用也从请求体收取主体字段。 | 认证和身份选择规则散落在路由。源码证明存在这些分支，实际跨主体访问结果待取证。[鉴权装配](../../../src/personal_agent/adapters/web/api.py#L43) · [摘要](https://github.com/SkyLiberation/personalAgent/blob/d17db563c55eb2f3531949e29fb2dd1dd67c769c/src/personal_agent/adapters/web/routes/digest.py#L24) · [图谱](https://github.com/SkyLiberation/personalAgent/blob/d17db563c55eb2f3531949e29fb2dd1dd67c769c/src/personal_agent/adapters/web/routes/graph.py#L12) · [工具执行](../../../src/personal_agent/adapters/web/routes/system.py#L84) |
| 当前前端把 API Key 写入 `localStorage`。现行部署示例以 `0.0.0.0` 启动 Uvicorn，应用装配使用 CORS 配置。 | 浏览器长期保留了可供脚本读取的凭据。个人版需要从正式启动方式约束监听地址，并在接收请求时校验来源。[前端凭据存储](../../../frontend/src/api.ts#L117) · [现行启动](../../deploy.md#5-启动后端) · [Web 装配](../../../src/personal_agent/adapters/web/api.py#L64) |
| 用户级和工程级 Skill 需要配置认证主体。会话、Artifact、任务执行和恢复继续消费 typed 主体。 | 单 owner 可以收敛部署映射与目录配置。内部资源归属仍用于判定会话、任务、审批与脚本可见性。[主体与作用域类型](../../../src/personal_agent/kernel/contracts/scope.py#L19) · [Skill 作用域决定](../../adr/0057-conversation-skill-scope.md) |
| Web 已能按已知 `turn_id` 查询一个 Turn。侧栏从内存历史与浏览器保存的摘要构造会话列表。 | 现有查询可用于恢复已知任务。首次登录的浏览器还需要从服务端发现已有会话，该需求随跨设备切片验收。[Turn 查询](../../../src/personal_agent/adapters/web/routes/conversation.py#L325) · [侧栏会话摘要](../../../frontend/src/App.tsx#L1559) |

LongDS 的实发 HTTP 请求中 `user_id` 为 `null`。Skill-Use-Bench 的正例提供了工程级、用户级目录和实际文件交付的对照。两者用于回放实际调用和确定候选验收，新的身份契约待按第 6 节验证。[LongDS 首轮请求](../../../.tmp/longds-task2-deepseek-flash-pair-20261128/personal/turn-01.request.json) · [Skill-Use-Bench 验证](../../problems/Skill-Use-Bench/SF03_t1_merge_unordered.md#工程级与用户级技能验证)

## 2. 需求与验收关系

| 编号 | 触发条件与预期行为 |
| --- | --- |
| `WEB-ID-1` | 同一实例的有效浏览器会话或普通 API Key 都解析为固定 owner。轮换 Key 后新凭据可读取原记录，旧 Key 和轮换前发出的浏览器会话失效。 |
| `WEB-ID-2` | 普通 Web 请求由认证层提供调用者，业务参数仅定位操作与资源。缺少或无效凭据返回 `401`。认证后提交旧顶层身份字段返回 `422`。查询当前主体以外或不存在的资源按资源契约返回 `404`。 |
| `WEB-ID-3` | 浏览器建立登录会话后使用 Cookie 调用业务 API。退出、到期或凭据失效后停止流式订阅、清除已呈现的私有状态。重新登录后通过已认证业务查询恢复原任务。 |
| `WEB-ID-4` | 会话续接、审批、Skill 与 Bash 消费同一份受信主体，并由各自能力校验资源与任务作用域。普通凭据调用专用管理能力返回 `403`。 |
| `WEB-ID-5` | 默认个人部署从回环地址访问，FastAPI 在同一地址提供页面和 API。登录、普通 API 和 SSE 使用一致的请求来源校验，未经授权的请求在进入业务之前被拒绝。 |
| `WEB-ID-6` | `personal-agent web` 启动本机实例。服务就绪后输出访问地址，并在适用的本机交互启动中打开浏览器。免手输 Key 作为启动体验候选，以短时、一次性凭证换取正常浏览器会话。 |
| `WEB-ID-7` | 启用跨设备接续时，全新浏览器登录后可以发现原会话、查看历史和继续对话。已提交任务可按已有标识查询和恢复。 |

## 3. 架构与取舍

**Web 入口只负责确定调用者和凭据权限。** Application 继续接收现有 `AuthenticatedPrincipal` 与 `ExecutionScope`。会话、Artifact 和执行能力沿用各自的归属检查。固定主体让 Web 只需要比较凭据，省去多用户目录和凭据映射。实例隔离承担账户之间的数据边界，运维成本是为独立所有者提供独立存储。若真实需求要求一个实例同时服务多位相互隔离的用户，需先补充场景和资源隔离证据，再重新确定部署模型。

| 责任主体 | 事实归属与装配 |
| --- | --- |
| Web Composition Root 与配置 | Web 启动时校验凭据并装配现有 `AuthMiddleware`。在组合根使用一份固定的 `AuthenticatedPrincipal(tenant_id="personal-agent", user_id="owner")`，作为 Web 路由和资源绑定的主体来源。 |
| `AuthMiddleware` 与 Web 路由 | Web 层统一检查请求来源，管理浏览器登录会话，并把 Cookie 或请求头解析成 typed 主体与权限。路由把受信主体和业务参数交给现有应用能力。会话失效由 Web 层落实到已经打开的 SSE 订阅。 |
| CLI 启动入口 | 复用已有 `personal-agent` 命令装配 Web 服务。启动器管理监听、就绪与打开浏览器，凭据签发和核销由 Web 层管理。[现行命令入口](../../../pyproject.toml#L35) |
| Conversation、Artifact、Policy 与 ToolGateway | Journal 拥有会话和 Turn 的归属及已提交历史。跨设备读取通过 Conversation 应用入口查询 Journal。Artifact 服务校验原件和版本，Policy 与 ToolGateway 检查审批、许可和执行范围。工具策略、Bash 许可和工作区绑定随 Web 主体更新。 |
| Runtime 与 `SkillCatalog` | Runtime 装配受信目录，`SkillCatalog` 按主体、入口和会话确定可见 Skill。目录解析由 [Skill 目录契约](../../context/skill.md#1-部署与可见范围)维护。 |

沿用多用户 Key 表能服务多个相互隔离的应用账户，也要继续维护用户映射、Skill 配对和相关存储隔离。用一个裸 `owner` 布尔值贯穿 Runtime 会丢失现有的资源及任务绑定。选定方案在 Web 入口简化配置，并让 Application 沿现有 typed 边界工作。[现行入口分层](../../topics/entry.md#组件分层) · [现行架构入口](../../architecture/README.md)

## 4. 部署与接口契约

### 4.1 默认部署

| 场景 | 页面与 Agent 部署 |
| --- | --- |
| 本机日常使用 | 在自己的电脑上运行 Agent Runtime，FastAPI 托管已构建的 `frontend/dist`。服务默认监听 `127.0.0.1`，浏览器打开 `http://127.0.0.1:8000/`。页面、`/api` 与 SSE 使用同一个地址。 |
| 多设备访问或需要常驻 | 在同一实例配置明确的 HTTPS 访问地址。实例可继续运行在本机，也可整体部署到常开的电脑。页面、会话、文件、Skill 和工具环境由运行 Agent 的机器提供。 |
| 前端开发 | 开发者可独立启动 Vite。开发代理保持浏览器同源，并在开发配置中声明实际页面来源。最终构建与静态托管沿用现有流程。 |

DeepSeek Harness 的 `dsh web` 默认在运行 Harness 的机器监听 `127.0.0.1:3080`。同一个 Web 服务托管已构建页面和 API。直接本机启动时默认打开浏览器，SSH 启动时打印访问地址。personalAgent 采用同样的默认部署位置，并复用已有静态托管。[DeepSeek 监听配置](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/bundle/web-app/cordis.patch.yml#L194-L218) · [页面与浏览器启动](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/bundle/web-app/src/index.ts#L210-L246) · [同服务 API 挂接](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/client/connection/src/index.ts#L122-L134)

本机部署便于 Agent 使用本机工程、文件和运行账号安装的 Skill。模型可以继续调用已配置的云端 API。[页面托管代码](../../../src/personal_agent/adapters/web/api.py#L84) · [现行前端构建流程](../../deploy.md#7-构建前端) · [开发代理](../../../frontend/vite.config.ts#L9)

**启动命令。** `personal-agent web` 复用现有 CLI 入口启动 FastAPI。启动器确认本次启动的应用已就绪且页面构建产物可用，再输出无凭据的访问地址。直接从本机交互终端启动时打开默认浏览器。SSH、非交互启动或指定 `--no-open` 时只打印地址。端口占用、配置无效或缺少页面产物时提示具体原因。仅需要 API 的评测继续从现有服务入口启动，不依赖页面产物。

**请求来源。** Web 层先校验 `Host`，无效主机或端口返回 `400`。默认只接受本机入口的明确地址，远程访问时由部署者声明可信的外部访问来源。登录、业务 API 和 SSE 检查浏览器提供的 `Origin`，按协议、主机与端口判断同源。显式跨站请求或来源不匹配时返回 `403`。Cookie 登录、退出及其他变更操作要求可验证的同源 `Origin`，缺失时用 `Referer` 校验，两者均缺失时拒绝。使用请求头的命令行客户端可以省略浏览器来源头，仍须通过 Host 与鉴权检查。反向代理转发原始访问 Host，Web 层以部署中明确声明的外部来源为准。来源校验失败时，认证状态和业务状态均未更新。[DeepSeek 来源检查](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/client/connection/src/api-request-trust.ts#L121-L175) · [OWASP 来源校验](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html#using-standard-headers-to-verify-origin)

### 4.2 凭据与存储

- Web 必须配置 `PERSONAL_AGENT_WEB_OWNER_KEY`。通过独立的 `PERSONAL_AGENT_WEB_ADMIN_KEY` 可启用已有专用审计与管理操作。两个 Key 均映射到同一个 owner，管理权限由凭据决定。普通 Key 为空或两把 Key 相同时拒绝启动。健康探针和登录所需的页面及静态资源可公开读取，业务 API 必须鉴权。[现行配置模型](../../../src/personal_agent/kernel/config_models.py#L309) · [现行审计入口](../../../src/personal_agent/adapters/web/routes/audit.py#L17)
- 每个 owner 实例使用自己的业务存储，包括 Postgres 数据库或独立 schema、配置所用的图数据库、Journal 和 Artifact 数据目录。多个设备使用同一个服务地址进入同一个实例。凭据轮换只替换服务端密钥，重启后仍读写该实例的原命名空间。[现行部署](../../deploy.md)
- CLI 和飞书继续由各自入口适配器建立主体。如果实例同时启用这些入口，Web 可达服务必须向下显式传递 owner。共用存储中仅按裸 `user_id` 读取的路径，要在正式入口验证 Web 不会读写属于其他主体的同名记录。普通 Web 请求不得回落到 `settings.default_user`。[CLI](../../../src/personal_agent/adapters/cli/main.py#L125) · [飞书](../../../src/personal_agent/adapters/feishu/service.py#L65)

**浏览器登录。** 浏览器向 `POST /api/auth/session` 提交用户输入的普通 `owner_key`。认证成功后服务端设置 `HttpOnly`、`SameSite=Strict` 的主机专用 Cookie，浏览器随后通过同源请求访问业务 API。远程 HTTPS 入口设置 `Secure`。登录表单提交后清空 Key，页面无需把 Key 写入 URL、浏览器存储或后续业务请求。脚本和评测通过请求头直接鉴权。两种入口均使用固定 owner，浏览器 Cookie 只授予普通权限。认证凭据不写入应用请求日志。[DeepSeek 登录交换](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/host/authentication-token/src/browser-auth.ts#L321-L365) · [OWASP 会话管理](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)

**登录会话失效。** 单进程 Web 实例在内存里管理登录会话，Cookie 只携带随机标识，服务端校验入口来源、有效期和撤销状态。初始绝对期限为 8 小时。退出调用 `DELETE /api/auth/session` 撤销当前登录会话并清除 Cookie。重启或轮换 Key 后所有原登录会话失效，用户重新登录即可读取原有历史。这一取舍使撤销无需单独会话数据库。会话失效后 SSE 停止发送业务事件，已经接收的 Agent 任务按现有规则执行，用户可重新登录查询原 Turn。独立实例使用独立的浏览器访问主机名划分登录边界。

**本机启动免手输 Key。** 作为 `WEB-ID-6` 的第二步，可在本机交互启动且服务就绪后生成一次性 `launch_code`。启动器只把它交给本机浏览器，浏览器加载时清除 URL 片段，再向同一个登录端点提交 `launch_code`。一个登录请求只接受一种凭据。启动码初始期限为 60 秒。服务端校验本机入口并原子核销，每个凭证最多建立一次普通浏览器会话。凭证过期时显示普通登录表单。SSH、`--no-open` 和远程 HTTPS 入口继续使用显式登录。DeepSeek 的启动 token 作用域是当前进程，本候选把启动凭证收窄为一次交换，以匹配本机启动场景。[DeepSeek 进程级 token](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/host/authentication-token/src/browser-auth.ts#L73-L78)

### 4.3 HTTP 请求与浏览器

业务 API 接受浏览器会话 Cookie 或 `Authorization: Bearer <key>`、`X-API-Key`。显式提供请求头凭据时按该凭据校验，无效时返回 `401`。普通 JSON、查询或 multipart 带废弃的顶层 `tenant_id` 或 `user_id` 时，在鉴权后显式返回 `422`。以下是 `POST /api/conversation/turns` 的普通 JSON 请求。

```json
{
  "session_id": "personal-knowledge-1",
  "client_request_id": "question-1",
  "create_session": true,
  "text": "总结我今天保存的笔记。"
}
```

| 消费者 | 目标契约 |
| --- | --- |
| 对话、SSE、补充、查询、恢复和确认 | `session_id`、`turn_id` 与 `client_request_id` 继续定位资源和幂等请求。鉴权与资源校验通过后才执行。重复提交与恢复消费原 Turn 及已提交结果，避免重复副作用。 |
| Artifact、知识、笔记、图谱、简报、Review、Research 和直接工具执行 | 普通接口的归属范围由认证主体确定。类型化资源引用仍可带归属元数据，服务端核对其归属。浏览器原件下载使用同源 Cookie。 |
| 审计与专用管理操作 | 现有管理端点先验证管理权限。显式目标或过滤条件仅可出现在具有该业务语义的管理接口。管理 Key 访问普通业务接口时仍使用固定 owner。 |
| 浏览器界面状态 | 移除用户输入框，API Key 输入仅出现在登录表单。浏览器为当前实例保存必要的恢复坐标。退出或认证失效时清理已显示的私有数据，停止订阅并忽略旧请求迟到的响应。重新登录后用业务查询确认原 Turn。 |

### 4.4 Skill 目录

启动时读取后端进程主目录下的用户级 Skill。目录通过已认证的 Web owner 进入 `SkillCatalog`。工程级 Skill 继续由部署者把可信根目录绑定到会话，随包 Skill 继续供适用入口使用。目录与脚本契约见 [Skill 目录契约](../../context/skill.md#1-部署与可见范围)。

### 4.5 跨设备发现与恢复

跨设备切片采用 DeepSeek 的服务端会话列表。个人实例通过 Conversation 查询已经提交的 Journal 记录，`GET /api/conversation/sessions` 返回当前主体的会话摘要与最近 Turn 标识。选择会话后，`GET /api/conversation/sessions/{session_id}/turns` 返回该会话已提交的用户可见历史，按 Turn 顺序展示。查询先按完整主体限定范围，其他主体及不存在的会话返回 `404`。该机制沿用现有会话与 Turn 归属，无需写入第二份会话记录。[DeepSeek 会话列表](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/api/session-controller/src/index.ts#L248-L258) · [现有 Journal 查询](../../../src/personal_agent/infra/storage/sqlite_conversation_journal.py#L242)

新浏览器登录后从该列表选择会话，之后用已有 Turn 查询和 SSE 提交、续接任务。DeepSeek 的 `follow` 将历史快照和后续增量编排到同一条流。首版使用现有 SSE 及已提交历史查询，跨设备验收覆盖会话发现、查看和继续对话，实时同步等需求另取证据。[DeepSeek 历史与增量](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/api/session-controller/src/web/controller.ts#L26-L76)

### 本轮后端切换

本轮按确认范围实施 Web 服务、CLI 安装入口、配置和直接调用 HTTP 的评测客户端。浏览器的 Cookie 使用、登录表单、侧栏和已呈现状态清理由前端后续接入。本轮后端独立提供登录、撤销、流失效、启动码兑换和 Journal 查询契约。后端在启动本机浏览器时传递启动码，前端接入后负责清除片段和兑换。目标版本使用空白业务存储，移除旧配置与请求契约，无兼容路径或迁移操作。

- Web 组合根构造一个固定主体，创建应用实例级凭据服务。认证层判定访问来源与权限，作用域由既有 Application 所有者校验。GET 登录状态与业务请求同样验证 Cookie，登录 POST 和退出 DELETE 校验浏览器来源。
- 普通路由拒绝废弃的身份字段。Conversation 和 Artifact 消费完整主体。仍使用单字段归属的存储边界须使用明确的实例归属，隔离其他入口的同名主体。审计端点经管理 Key 授权后保留其目标过滤契约。
- Conversation 通过 Journal 按完整主体读取服务器会话和已提交历史。Web 投影只输出用户可见输入、结果与恢复标识，历史查询不驱动模型或执行。
- 以归档 LongDS 请求确定废弃字段的正常形状，以归档 SF03 确定 Skill 目录与交付目标。现有中间件验证显示有效 Key 从陌生 Host 仍得到 200，登录端点返回 401。此次基线只覆盖 Web 传输层。实现后先做零模型 HTTP 工程检查，再用原 SF03 验证正式入口，并单独记录未覆盖项。

本地参考源码是 `evals/agents/deepseek-harness` 的 `841f76d3c51966375ebed9b25512ebce4ac02079`。来源校验沿 Connection 的 Host 检查、Fetch Metadata 和浏览器 Origin 判定，personalAgent 同时从精确部署来源确定协议，并约束 Cookie 写操作。浏览器凭据交换参考 Web App 与 Host 的职责交接，personalAgent 采用单次启动码和进程内可撤销 Cookie。Session Controller 的 `list` 在可见记录上过滤授权，不唤醒 Agent，personalAgent 用 Journal 的完整主体前置过滤实现同一只读边界。源码坐标见第 4 节。

信任边界决定见 [ADR 0059](../../adr/0059-web-owner-identity.md)。

## 5. 实施与删除计划

1. **确认正式入口和消费者。** 用封存的 LongDS 请求及 Skill-Use-Bench 样本核对对应路由、浏览器恢复和评测客户端。核查应用存储的 owner 条件及专用管理范围。先按[证据选择](../../devSpec/change-evidence.md#12-按实际影响选择证据)补齐受影响的权限基线，跨模块信任边界决定按 [ADR 准入](../../devSpec/migration-release.md#2-adr-准入)记录。
2. **先确立来源边界，再替换身份与登录契约。** 实施 `WEB-ID-1` 至 `WEB-ID-5`，在隔离实例先接通对话、原件和 Skill，再核对其余普通路由。完整发布时，后端、前端、评测客户端和部署配置同版切换。删除 `PERSONAL_AGENT_API_KEYS`、`PERSONAL_AGENT_ADMIN_API_KEYS`、匿名身份回落、路由内主体选择、查询字符串取 Key、前端用户选择和 API Key 持久化。目标版本启用空白存储。
3. **更新活跃评测。** LongDS、Marathon 等新运行使用固定 owner 的请求头凭据，并同步更新 Bash 授权、工具策略及 fixture。旧运行的复现由封存代码与环境承担。Toolathlon 的第二把 Key 在正式单 owner 实例验证 `401`。原有真实审批输入另做作用域回放，核对不同主体在执行边界被拒。[LongDS 环境](../../../evals/longDS/run_longds.py#L211) · [Marathon Skill 环境](../../../evals/marathon/agents.py#L148) · [Toolathlon 审批反例](../../../evals/Toolathlon/workspace_case.py#L138)
4. **接通本机启动。** 按 `WEB-ID-6` 复用静态页面托管和现有登录入口，先验收单命令启动与浏览器打开，再单独验证一次性登录凭证。同步 [API](../../api.md)、[入口层](../../topics/entry.md)、[部署](../../deploy.md)、[环境变量](../../env.md)、[架构入口](../../architecture/README.md)与受影响评测说明。
5. **按跨设备目标推进会话发现。** `WEB-ID-7` 是独立切片。先用同一 owner 的新浏览器核对侧栏不能发现原会话的基线，再接通服务端查询。侧栏改为消费服务端会话摘要后，删除浏览器持久化的会话摘要及本地历史合并逻辑。

## 6. 验收与退出

| 需求 | 样本、动作与通过判据 |
| --- | --- |
| `WEB-ID-1`、`WEB-ID-3` | 在空白目标实例生成一组会话与 Artifact。浏览器登录后用 Cookie 打开同一 Turn、读取 SSE、下载原件，评测客户端用 Key 读取同一资源。检查刷新后登录可用，浏览器存储和后续请求不带 API Key。分别触发到期、退出和轮换，确认已撤销的 Cookie 无法重放，旧 Key 返回 `401`，失效订阅停止接收业务事件。重新登录能读取原 Turn，已提交动作的重复执行数为零。 |
| `WEB-ID-2`、`WEB-ID-4` | 复用 LongDS 的真实请求形状和 Toolathlon 审批阶段输入。零模型 HTTP 验证缺失凭据、无效凭据、旧字段、归属不符和无管理权限分别触发预期 `401`、`422`、`404` 或 `403`。用不同主体的合法资源或记录验证归属拒绝，并确认拒绝请求新增 Turn、Artifact 与工具执行数均为零。审批作用域回放单独验证异主体请求无执行。 |
| `WEB-ID-1`、`WEB-ID-4` 的正式入口 | 复用 [Skill-Use-Bench PDF 合并用例](../../problems/Skill-Use-Bench/SF03_t1_merge_unordered.md#工程级与用户级技能验证)的自然请求和原始材料。用固定 owner、真实模型和正式 Web 入口完成指定 PDF 交付。检查实际 Skill 来源和脚本授权，再从另一客户端读取原 Turn。若用原请求恢复，断言已完成动作的重复执行数为零。 |
| `WEB-ID-5` | 使用有前端产物的本机实例，比较受信本机 Host 与带陌生 Host 的请求。比较同源 Cookie 登录、SSE 与外站来源，以及无浏览器来源头但有有效请求头的客户端。断言允许请求到达目标，拒绝结果在创建登录会话或业务写入前返回。远程地址以显式配置的 HTTPS 入口做同样检查。 |
| `WEB-ID-6` | 本机交互、`--no-open`、SSH 启动各验证一次。确认仅适用场景打开浏览器，失败的端口或应用启动不会打开其他进程的页面。验证启动码时检查 URL 清理、过期、重放与并发兑换，确认同一码最多签发一个会话，凭据未出现在终端访问地址或应用日志。 |
| `WEB-ID-7` | 用无站点数据的新浏览器连接同一实例。用户从侧栏找到已有会话、展开已提交历史并提交下一轮。用现有正式任务的历史和 Artifact 对照原结果，断言列表或历史查询不会触发 Agent 执行。其他主体的会话不会出现在列表，直接请求其历史返回 `404`。 |

第一轮每类确定性边界执行一次，模型预算为零。正式入口复用一条既有自然任务及其原运行预算，跨设备切片复用该任务的历史和原件。认证绕过、资源串读或恢复重执行均阻止对应切片启用。启动码或跨设备验证失败时，停止对应切片，分别回到普通浏览器登录或已知 Turn 的恢复。本轮后端已切换；浏览器客户端及完整发布验收留在后续切片。

### 后端工程结果

- 正式 Web 应用在隔离 Postgres 完成 47 项零模型检查。覆盖缺失或无效凭据、废弃参数、Cookie 来源与退出、轮换、启动码并发兑换、原件字节和已登记任务数。[HTTP 工程检查](../../../.tmp/web-owner-identity-20261130/http-engineering-smoke.json)
- 普通业务和管理工具完成 84 项归属检查与 12 项管理能力检查。隔离 SQLite 对照确认历史按完整主体查询，Cookie 退出断开 SSE，原 Turn 继续提交并可读取，恢复不新增模型调用或提交修订。Toolathlon 的异主体输入在相同作用域契约下拒绝执行。[审批阶段回放](../../../.tmp/web-owner-identity-20261130/toolathlon-approval-scope-replay.json)
- 隔离 Neo4j 查询了三组数据，普通和管理凭据的普通图谱路由只返回同一 Web owner 下的两个节点与一条边。子应用挂载继续鉴权，业务配额耗尽仍能退出，时钟前移后到期凭据无法重放。[图谱](../../../.tmp/web-owner-identity-20261130/neo4j-engineering-smoke.json) · [复核反例](../../../.tmp/web-owner-identity-20261130/review-regression-smoke.json)
- 实际 CLI 进程在就绪后打印无凭据的地址，占用端口拒绝启动。用替代的系统浏览器启动器确认了就绪后的启动码片段与一次兑换。[CLI](../../../.tmp/web-owner-identity-20261130/cli-engineering-smoke.json) · [启动交接](../../../.tmp/web-owner-identity-20261130/launcher-handoff-smoke.json)

### 正式入口验证环境修正

SF03 首轮在 WSL 中运行，Bash 绑定的工作目录位于 Windows 盘的 9p 挂载。项目 Skill 已进入真实模型请求，PDFtk 的多条页数检查达到原 60 秒命令时限。对同一 492 页 PDF，保留文件 SHA-256、PDFtk、Java 与命令参数。WSL 原生 ext4 在 2 秒内返回页数，9p 在独立诊断的 25 秒上限内没有返回。旧封存对照在 Linux 卷上以 11.52 秒完成五份文件页数检查。

首轮在已确认的环境瓶颈下再次达到命令时限时，游标为修订 327，尚无 PDF 或 FinalMessage。已接收 Turn 没有提前终止并封存的入口，首轮继续按原截止条件归档。在独立身份上将运行输出及 Bash 工作目录移到 WSL 原生 ext4，执行一次最终候选验证。两次保留相同样本、模型、产品开关、命令时限、运行预算和结果判据，各自封存源码。文件系统因果结论只来自同字节文件计时。

### 正式入口定向结果

首轮 9p 运行没有生成指定 PDF 或 FinalMessage。采集器在关闭阶段返回 `Product did not shut down gracefully` 并退出 1。实发 70 次模型请求，共 888,629 tokens。原始失败按单独身份保留。[首轮运行](../../../.tmp/web-owner-identity-20261130/sf03-project-9p-grade/report.json) · [文件系统对照](../../../.tmp/web-owner-identity-20261130/sf03-filesystem-diagnostic.json)

最终候选通过 1/1 条 SF03 原题。固定 owner 通过正式 Web 和真实 MiniMax-M3.1-Flash 加载工程级 Skill，实发输入只出现一次该技能目录项，且消费原技能全文。原生 Bash 完成合并，交付指定 926 页 PDF。确定性检查确认字母顺序、各原页文字和几何属性及五份输入哈希。实际 15 次模型请求，已知 86,761 tokens，模型评分项未调用。[定向验收报告](../../../.tmp/web-owner-identity-20261130/sf03-project-ext4-grade/report.json)

使用新 Key 启动同一封存 Journal 的只读复验，发现 1 个会话和 1 个原 Turn，用户输入与交付答复一致。原请求重提返回同一 Turn，模型调用数为零，提交修订、工具调用数与工作区哈希未变。此样本的 PDF 位于 Bash 工作区。[历史与重复提交](../../../.tmp/web-owner-identity-20261130/sf03-project-ext4-history/report.json)
