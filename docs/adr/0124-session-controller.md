# ADR 0124　会话入口与主会话身份

## 背景与目标

决定采用独立的主会话身份和 Web 宿主插件。原 Web 入口由浏览器生成会话 ID，并结合历史、Goal 和排队状态提交创建标记。原列表从轮次和排队输入拼接，观察又要求存在提交。因此没有首条输入的对话无法通过正式入口创建、重开和观察。验收以用户能在发送前设置模型、刷新并继续原会话为准。

## 设计与依据

对照 DeepSeek Harness 的 [Web 装配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/web-app/cordis.patch.yml#L129)、[控制器](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/api/session-controller/src/index.ts#L123)、[创建入口](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/api/session-controller/src/agent.ts#L435)和[跟随历史](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/api/session-controller/src/web/controller.ts#L32)。采用部署级服务、服务端分配身份、先订阅再读取。保留本工程的队列、按需执行和签名游标。单纯搬走路由无法表示空会话。打开历史时激活驱动会增加读操作的副作用，因此不采用。

1. Web 使用 `POST /api/sessions` 创建主会话。创建请求号在认证主体内幂等，重复请求返回原身份，参数变化拒绝。不同请求允许独立空白会话。Toolathlon 和 LongDS 要求在宿主启动前把工作区绑定到具体会话。服务端用渠道、认证主体和创建请求号确定性派生标识。评测使用同一个函数预配工作区，正式创建后核对回执。预测标识不授予访问权。预设由既有角色目录选择。CLI 和飞书通过同一身份用例为各自渠道建立主会话。子会话沿用独立的委派身份。
2. `session-data` 持有不可变的 `SessionHeader`。同一事务写入主体、会话、绑定、创建时间和幂等依据，并提交创建事件。主会话存在性由头记录决定，轮次和输入仍保存各自执行时的绑定。列表、只读查询、模型选择、观察和首轮都要识别空白会话。
3. Web 宿主独占 `api-session-controller`。通过类型注入组合创建、读取、输入、轮次控制、观察。适配器处理身份解析和 HTTP 编解码。输入持久化后由原调度器唤醒，观察断开仅释放订阅。显式恢复要求轮次、主体和会话一致。模型、Goal、审批和执行保持各自的写入口。
4. 删除 Web 创建标记、输入预设、排队预占判断、重复转发和旧 HTTP 路径，同步前端和评测。更换存储格式只支持新库，部署必须选择新的会话目录。禁止清空已有目录或自动把旧日志当成新库。

## 目录与契约

[宿主装配](../../src/personal_agent/plugins/api/session_controller/plugin.py)向 Web 提供一个 [SessionController](../../src/personal_agent/plugins/api/session_controller/controller.py)。目录中的模块与对外成员一一对应。

| 成员 | 负责的操作 | HTTP 适配 |
| --- | --- | --- |
| [lifecycle](../../src/personal_agent/plugins/api/session_controller/lifecycle.py) | `create` 通过身份用例提交创建事务 | [sessions.py](../../src/personal_agent/adapters/web/routes/sessions.py) |
| [queries](../../src/personal_agent/plugins/api/session_controller/queries.py) | `list_sessions`、`history`、`read_task_outcome` 读取已提交视图 | [sessions.py](../../src/personal_agent/adapters/web/routes/sessions.py) |
| [inputs](../../src/personal_agent/plugins/api/session_controller/inputs.py) | `submit`、`list_inputs`、`receipt`、`withdraw` 复用循环收件箱 | [session_inputs.py](../../src/personal_agent/adapters/web/routes/session_inputs.py) |
| [turns](../../src/personal_agent/plugins/api/session_controller/turns.py) | `resume`、`stop`、`set_plan_mode`、`answer_question`、`answer_plan_review`、`decide_approval` 由原轮校验操作 | [session_turns.py](../../src/personal_agent/adapters/web/routes/session_turns.py) |
| [observation](../../src/personal_agent/plugins/api/session_controller/observation.py) | `follow`、`wait` 管理订阅、权限复核与游标推进 | [session_observation.py](../../src/personal_agent/adapters/web/routes/session_observation.py) |

[host.py](../../src/personal_agent/plugins/api/session_controller/host.py)组合投影视图，HTTP 路由负责状态码、断连、超时与编码。输入和轮次成员各自只声明调用方需要的协议，共用已装配的收件箱。预设不能安装宿主插件。CLI、飞书和本地委派均无须经过 Web 控制器。

## 验收与撤回

以独立新目录启动正式 Web 应用。创建同一请求两次应仅产生一个会话，变更预设重用请求号应冲突。空白会话可查询、订阅、等待和配置，轮次数为零。其他主体、未知会话及普通入口访问子会话应拒绝。提交中文消息、追问、重试、断开再连和显式恢复时核对回执、游标与轮次身份，重复输入不得重复执行。检查 CLI 与非 Web 装配、前端构建、依赖方向和旧调用方。任何越权、重复建会话或无法恢复均阻断发布。撤回使用配套版本和原目录，禁止双写。实际通过范围以运行证据为准。

## 本轮验证范围

在隔离数据目录用正式 Web 宿主和临时 PostgreSQL 验证。5 个并发创建请求共享一份身份，改动参数返回 409。空会话更新模型选择后重启，原创建回执、模型修订和零轮历史保持一致。已登记的失败轮在重启后仍能读取，重复输入未新增轮次，换会话恢复返回 404。同一会话的 SSE 从序号 1 续读到 7。CLI 验证了指定名称创建、拒绝未知会话和请求冲突。

本地记录位于 `.tmp/session-controller-e0eb8beb9`（失败与重放）、`.tmp/session-controller-18dbdd596`（重启与并发）和 `.tmp/session-controller-bbbeac9da`（CLI 冲突）。MiniMax 和 MiMo 的真实请求均在提供方鉴权处返回 401。尚无成功的多轮答复、飞书实发或公开数据集发布验收结论。
