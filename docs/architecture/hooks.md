# Hook 与生命周期回调

Conversation 提供 `turn/start`、`user/message` 和 `step/end`，用于通知本进程中受信的监听器读取已提交的轮次、用户消息和步骤事实。Web、CLI 和飞书共用的 `AgentRuntime` 默认使用空订阅。终答提交前的协作、轮次登记以及模型 HTTP 观测由各自的调用边界负责。[Runtime 装配](../../src/personal_agent/orchestration/runtime.py#L450-L475) · [正式入口装配](../../src/personal_agent/orchestration/service.py#L28-L59)

`AgentRuntime(session_event_listeners=...)` 将有序的同步监听器元组传给 `ConversationService`。签名为 `ConversationEventListener = Callable[[ConversationEvent], None]`。三个事件共用同一派发入口，在本次轮次驱动中依装配顺序同步调用。单个监听器抛出 `Exception` 时记录事件类型、轮次、适用的 Step 编号和异常类型，后续监听器照常收到通知。空元组跳过派发。[装配](../../src/personal_agent/orchestration/runtime.py#L450-L475) · [监听器签名](../../src/personal_agent/application/conversation/service.py#L217) · [派发](../../src/personal_agent/application/conversation/service.py#L645-L653)

各事件均为不可变对象，携带同一格式的 `ExecutionScope`。监听器可凭 `principal`、`session_id` 和 `turn_id` 定位 Journal 的已提交记录。授权、核验和完成判断通过各自的显式接口执行。[事件类型](../../src/personal_agent/application/conversation/models.py#L95-L125) · [横切约束](../devSpec/code-structure.md#51-横切关注点与显式组合)

## 评测 Hook 接入

评测套件通过共用 `product(..., session_event_hooks=...)` 传入 Python 文件。Web 子进程在开始接收 HTTP 请求前，按传入顺序将监听器注册到本次运行的 Runtime。空配置使用默认空订阅。直接调用共用启动器的命令行时，可以重复传入 `--session-event-hook`。[共用启动器](../../evals/conversation_http.py#L232-L250) · [Runtime 注册入口](../../src/personal_agent/orchestration/runtime.py#L1024-L1026)

Hook 文件定义 `build_listener(output, read_trace)`，返回一个同步监听器。`output` 是本次运行目录，`read_trace(event.scope)` 通过现有鉴权入口读取已提交的 Conversation Trace。评测监听器将观察结果交给评测运行目录，业务决策和上下文仍由生产链路处理。下面的 `hook.py` 在每个 `step/end` 事件记录本步模型决策的状态。

```python
def build_listener(output, read_trace):
    def on_event(event):
        if event.type != "step/end":
            return
        trace = read_trace(event.scope)
        if trace is None:
            return
        decision = next(
            (item for item in trace.model_decisions if item.step_no == event.step),
            None,
        )
        if decision is not None:
            with (output / "step-status.log").open("a", encoding="utf-8") as log:
                log.write(f"{event.scope.turn_id} {event.step} {decision.status}\n")

    return on_event
```

同目录的评测入口把文件交给共用启动器，随后沿用原有 HTTP 提交流程。

```python
with product(output, env, session_event_hooks=(Path(__file__).with_name("hook.py"),)) as (base, process):
    if not wait_for_product(base, process, 45):
        raise RuntimeError("评测 Web 子进程未就绪")
    # 在此通过 base 提交本套件的 HTTP 请求。
```

评测启动者指定受信文件。子进程从本次运行的 `session-event-hooks/` 归档加载，`web-settings.json` 的 `session_event_hooks` 保存源路径、归档路径和 SHA-256。[加载与归档](../../evals/conversation_http.py#L174-L223) · [评测验证记录](../evals/04-running-and-release.md#评测-hook-装配)

评测监听器可同时提供 `loop_feedback(scope, exchange) -> tuple[str, ...]`。共用启动器将事件监听与反馈投影分别装配。字段 `exchange` 包含主请求中可见的原生助手消息和配对回执。投影从当前作用域已经产生的意见中取出适用的反馈文本，可重复求值。Conversation 将文本追加在原交换的 `runtime_feedback`，并据此计量和登记请求。工具原件、会话事实及后续动作仍按既有接口处理。[反馈投影](../../src/personal_agent/application/conversation/model_history.py) · [模型请求装配](../../src/personal_agent/application/conversation/service.py)

## 模型请求准备与历史压缩

DeepSeek Harness 由默认配置装配 `compaction-basic`。插件注册可等待的步骤边界，主循环从 Session 读取模型可见历史。本工程在 Conversation 内提供同样的两处边界。`before_decision` 接收请求构造、刷新及计量能力。`read_history` 返回已经完成投影的消息、工具交换和附加上下文。空装配直接构建并计量请求，同样接续已有调用。[DeepSeek Harness 源码](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/compaction/compaction-basic/src/index.ts#L172) · [主循环历史契约](../context/agent-loop.md#3-角色历史与压缩边界)

`AgentRuntime` 装配历史插件。只有插件选择裁剪或摘要候选，使用同一个请求构造器校验候选，再从 Journal 读取提交后的视图。当前目标核验的上下文准备和历史原件校验通过各自的回调接入。Conversation 主流程消费通用 Hook 和历史读取接口，Journal 保留事实、检查点及费用，Artifact 保存原件。删去主流程中的压缩器实例、候选参数和专用分支，沿用原压力、失败与授权规则。

数据分析核验的压缩在评测入口装配，使用同一个容量压力计算规则和独立的核验历史。模型适配器使用同一份首请求投影做计量和发送，包含 JSON Schema 或 JSON 模式指令。运行事件继续负责交付已提交的事实，压缩由各模型消费者在组装请求时等待。[数据分析核验历史](../context/data-analysis-verifier.md#核验历史压缩)

本次验收使用 LongDS Task 2 的封存 Journal。对比变更前后普通容量下的实际请求序列化、原生配对、容量和调度用量。用既有隔离压力反例回放检查等价失败及检查点保护。通过后结束本次内部迁移验收。

Task 2 第 8、20 轮的普通请求在变更前、挂载后和空装配下序列化一致。待续跑的原始请求保持相同。隔离压力下，变更前后构造同一摘要请求，均在相同的模拟传输失败处停止，检查点与计量保持一致。本轮是零模型调用的离线回放，压力分支验证到摘要请求边界。[本轮迁移回放](../../.tmp/history-hooks-20261127/report.json) · [上轮装配回放](../../.tmp/compaction-plugins-20261127/loop-report.json)

## Conversation 的 turn/start 事件

新 Turn 首次写入 Journal 后，依次派发 `TurnStartEvent` 和首条 `UserMessageEvent`，随后调用已装配的 `on_registered(turn_id)`，再推进首步。`TurnStartEvent` 携带 `type=turn/start` 和 `scope`。重复提交、恢复与同轮接续复用已有 Turn，因此开始通知只随首次写入产生。[首次提交与派发](../../src/personal_agent/application/conversation/service.py#L784-L793) · [设计与验证](../optimization/to_verify/conversation-loop-boundaries.md#conversation-的-turnstart-事件)

## Conversation 的 user/message 事件

`UserMessageEvent` 携带已提交的用户原文 `content`、作用域 `scope` 和来源 `source`。

| 来源 | 派发条件 |
| --- | --- |
| `user` | 新 Turn 首次提交后派发，原文来自已登记轮次的最后一条用户消息。[新轮入口](../../src/personal_agent/application/conversation/service.py#L784-L793) |
| `steering` | 补充入队后，Conversation 在正常循环或限制收尾中通过同一协作领取并提交。按 Journal 新增的记录顺序逐条派发，恢复时只处理本次新领取的消息。[补充领取](../../src/personal_agent/application/conversation/service.py#L651-L663) · [正常循环](../../src/personal_agent/application/conversation/service.py#L835-L850) · [限制收尾](../../src/personal_agent/application/conversation/service.py#L3966-L3980) |

事件确认原文已提交。正常循环随后按既有上下文规则装配请求，限制收尾也可能在提交补充后直接完成。已有 DynaRev 离线回放收到一次新轮输入和一次 Step 7 后接续的补充，重复提交和恢复没有重发。[事件验证](../optimization/to_verify/conversation-loop-boundaries.md#conversation-的-usermessage-事件)

## Conversation 的 step/end 事件

| 项目 | 当前行为 |
| --- | --- |
| 载荷 | `StepEndEvent` 包含事件类型 `step/end`、执行作用域 `scope` 和轮内主模型 Step 编号 `step`。具体执行结果从同一 Journal 读取。[事件类型](../../src/personal_agent/application/conversation/models.py#L115-L122) · [作用域绑定](../../src/personal_agent/application/conversation/service.py#L373-L389) |
| 触发 | 下一次主循环迭代开始时，包括同轮补充触发的重新进入，以及本次驱动退出的 `finally` 中，读取已提交记录并通知新增的 `consumed` Step。失败的 Step 也可以已经被消费。工具批次和辅助模型调用沿所属 Step 记录。[循环入口](../../src/personal_agent/application/conversation/service.py#L835-L842) · [退出处理](../../src/personal_agent/application/conversation/service.py#L434-L437) |
| 顺序与恢复 | 在当前轮次驱动持有 Session 和 Turn 写锁期间派发。驱动开始时用 Journal 已消费 Step 初始化进度，跳过此前的记录，同轮重新进入时沿用进度。[驱动与锁](../../src/personal_agent/application/conversation/service.py#L360-L389) · [派发与去重](../../src/personal_agent/application/conversation/service.py#L665-L697) |

已有离线回放覆盖 DynaRev 的 9 个 Step、监听器异常隔离，以及 LongDS Task 2 第 2 轮的两个 Step。恢复已交付轮次时，回放未再次通知已消费的 Step。样本及结论范围见[事件验证记录](../optimization/to_verify/conversation-loop-boundaries.md#conversation-的-stepend-事件)。

## 会话入口与宿主回调

| 回调 | 装配与触发 | 实际消费者 |
| --- | --- | --- |
| `on_registered(turn_id)` | 调用方随请求传入。新轮次写入 Journal 后调用。同一请求返回已有轮次时，校验匹配后也可通知原标识。[登记回调](../../src/personal_agent/application/conversation/service.py#L784-L793) · [已有轮次](../../src/personal_agent/application/conversation/service.py#L495-L517) | Web SSE 用轮次标识发 `status`，CLI 保存轮次标识供失败或中断后恢复。[Web SSE](../../src/personal_agent/adapters/web/routes/conversation.py#L262-L283) · [CLI](../../src/personal_agent/adapters/cli/main.py#L127-L172) |
| `on_turn_stopping()` | Web 从 `WebAppContext` 传入，默认值为 `None`。普通终答候选完成适用核验且补充队列为空时，在终答提交前同步调用。异常沿轮次调用返回。提交时 Journal 再检查未接续补充，有补充则继续原轮。[Web 装配](../../src/personal_agent/adapters/web/routes/conversation.py#L194-L232) · [终答提交](../../src/personal_agent/application/conversation/service.py#L1094-L1115) · [Journal 守卫](../../src/personal_agent/application/conversation/journal.py#L335-L349) | DynaRev 的补发模式经评测启动器装配，用于通知评测器检查待投递指令。新的用户补充仍通过鉴权的 `/steer` 入口提交。[评测装配](../../evals/conversation_http.py#L256-L266) · [应用契约](../adr/0054-session-run-step-journal.md#同轮补充指令) · [补发验证](../optimization/to_verify/conversation-loop-boundaries.md#终答提交前接续l-18) |
| Web SSE 任务完成回调 | 路由用 `add_done_callback` 读取后台任务的异常，覆盖 SSE 订阅者已断开时的错误观测。轮次状态可通过已登记的标识查询。[路由回调](../../src/personal_agent/adapters/web/routes/conversation.py#L152-L158) · [装配](../../src/personal_agent/adapters/web/routes/conversation.py#L272-L276) | Web 传输适配器。 |
| FastAPI `lifespan` | 应用启动时调用 `WebAppContext.startup()`，退出时在 `finally` 调用 `shutdown()`。[应用生命周期](../../src/personal_agent/adapters/web/api.py#L109-L118) | Web 进程启动飞书事件监听和已启用的调度器。退出时排空飞书事件消息、停止调度器并释放 Runtime 与连接池。[资源启停](../../src/personal_agent/adapters/web/context.py#L61-L79) |

## 模型传输 Hook

`OpenAIModelClient._client()` 使用 `model_http_client()` 构造保留 SDK 默认设置的 HTTPX Client。回调在发出实际请求的线程上执行。每次 HTTP 请求都有独立的 `attempt_id`，观测状态存在该 `httpx.Request.extensions` 中。[SDK 装配](../../src/personal_agent/infra/structured_model.py#L290-L298) · [HTTPX 注册](../../src/personal_agent/infra/model_transport.py#L172-L214)

| 回调 | 触发与结果 |
| --- | --- |
| HTTPX `request_hook` | 发送前创建请求级观测状态，挂接 `trace` 并保留已有 trace 回调。[实现](../../src/personal_agent/infra/model_transport.py#L174-L189) |
| 请求 `trace` | 在 HTTPcore 连接和传输阶段更新观测，故障发出 `llm.http.failed`。SDK 消费完 SSE 后正常关闭迭代器产生的 `GeneratorExit` 被排除在传输失败之外。[实现](../../src/personal_agent/infra/model_transport.py#L94-L109) |
| HTTPX `response_hook` | SDK 读取正文前记录状态、白名单响应头与可取得的连接对端，发出 `llm.http.headers`。随后用透明正文包装器测量首末块和总字节，关闭时发出 `llm.http.body_closed`。[响应回调](../../src/personal_agent/infra/model_transport.py#L191-L214) · [正文包装器](../../src/personal_agent/infra/model_transport.py#L131-L169) |

模型 Adapter 将可取得的传输快照附到原失败诊断。日志时间和字节数描述 HTTP 传输，模型用量由 SDK 响应记录负责。[失败映射](../../src/personal_agent/infra/structured_model.py#L428-L451) · [观测字段](../topics/runtime.md#可观测与评测)

模型 Port 另有两项具名回调。`before_send` 在新请求派发前执行预算准入，拒绝时阻止当次发送。`response_sink` 在本地解码前将已取得的响应原件写入 Journal，写入异常向调用方传播。这两项在模型调用点显式绑定，恢复优先消费已记录的原件。[调用点](../../src/personal_agent/application/conversation/service.py#L2648-L2654) · [发送准入](../../src/personal_agent/infra/structured_model.py#L488-L496) · [响应落盘](../../src/personal_agent/infra/structured_model.py#L585-L606) · [调用组合](cross-cutting.md#2-模型调用的实际组合)
