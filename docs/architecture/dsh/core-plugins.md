# DeepSeek Harness 核心插件

要追踪 DSH 怎样从一条用户消息走到一次工具执行，可以先读 **8 个宿主插件**。`dsh-agent-loop` 推进轮次和步骤，`dsh-agent` 提供 Agent 的统一入口，提示、模型和工具各由一个服务负责，会话数据、活跃会话和状态投影再分给三个服务。

这里的 8 项按 [`AgentLoop.inject`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L182) 统计，即主循环自身加上它直接注入的 7 个服务，提供方取自 [`dsh-base`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L34)。这是本文为阅读主链路选取的范围。要实际发出请求、执行工具和跨进程恢复，还要为这些服务配置适配器、根注册表和存储后端。

- 查具体实现，先看[八个插件的职责](#八个插件的职责)和[源码目录与运行时的对应关系](#源码目录与运行时的对应关系)。
- 查一次请求的执行顺序，读[创建与恢复](#创建与恢复)、[输入与唤醒](#输入与唤醒)和[一次模型步骤](#一次模型步骤)。
- 查与 personalAgent 的差异，见[核心服务对照](standard-preset-comparison.md#主循环和它直接依赖的七个服务)。查插件加载和卸载机制，见[插件机制](plugin-mechanism.md)。

## 八个插件的职责

表中第一列是包名，第二列是 Cordis 上下文中的服务名。调用方通过服务名找到当前实现。每个插件可以同时消费别的服务，并向其注册工厂、投影或处理器。

| 基础配置中的插件 | 服务 | 负责的决定或状态 | 交给谁处理 |
| --- | --- | --- | --- |
| [`dsh-agent`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent/src/index.ts#L290) | `ctx.agents` | `AgentRegistry` 管理活跃 Agent、调用发起者、轮次边界投影和唯一工厂槽 | `create`、`resume`、`createFromData` 转交已注册工厂 |
| [`dsh-agent-loop`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L181) | `ctx.agentLoop` | 安装工厂，持有会话数据句柄，管理具体 Agent 生命周期、输入队列、模型选择和循环推进 | [`ReactLoopAgent`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L111) 协调其余服务，按步骤决定继续或结束 |
| [`dsh-system-prompt`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/system-prompt/src/index.ts#L492) | `ctx.systemPrompt` | 接收指令段、变量和上下文贡献，按当前 Agent、模型和工具组装提示 | 循环取得 `PromptAssembly`，决定何时把更新写入会话 |
| [`dsh-llm`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm/src/index.ts#L336) | `ctx.llm` | `LlmRuntime` 管理可用适配器、解析调用配置、准备请求并提供响应流 | 适配器处理提供方协议，循环消费流并决定如何处理结束原因 |
| [`dsh-tools`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/index.ts#L113) | `ctx.tools` | `ToolsService` 管理工具定义、挂载、限制和根注册表选择，执行工具批次 | 根注册表给出直接入口，具体工具执行操作，循环消费结果和追加上下文 |
| [`dsh-session-store`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/session-store/src/index.ts#L608) | `ctx.sessions` | `SessionStore` 准备、登记和发布活跃会话。`Session` 校验事件、维护当前消息视图 | 事件交给会话数据层追加，已提交事件供观察者消费 |
| [`dsh-session-data-persisted`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-data-persisted/src/index.ts#L35) | `ctx.sessionData` | 按会话 ID 创建或打开数据，区分只读和可写访问，可写恢复时处理被中断的尾轮 | 配置了 `sessionPersistence` 时，由后端管理物理日志 |
| [`dsh-session-projection`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-projection/src/index.ts#L315) | `ctx.sessionProjections` | 注册从事件计算状态的规则，提供投影句柄及按键选取的快照 | 各领域定义状态含义，消费者通过句柄或 `getProjections` 读取 |

### 注入方向和调用方向

下图的箭头表示左侧服务通过 `static inject` 声明对右侧服务的依赖。图中只列这八项之间的直接依赖。启动后的工厂委托和可选后端查找另见下文。

```mermaid
flowchart LR
    loop["agentLoop"] --> agents["agents"]
    loop --> sessions["sessions"]
    loop --> llm["llm"]
    loop --> tools["tools"]
    loop --> prompt["systemPrompt"]
    loop --> projections["sessionProjections"]
    loop --> data["sessionData"]
    tools --> prompt
    agents --> projections
    prompt --> projections
    projections --> data
```

例如，[`AgentRegistry`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent/src/index.ts#L291) 和 [`SystemPrompt`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/system-prompt/src/index.ts#L493) 都需要会话投影。[`ToolsService`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/index.ts#L114) 需要提示服务。[投影注册表](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-projection/src/index.ts#L316) 再把状态定义交给 [`sessionData.register`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-projection/src/index.ts#L451)。`sessions` 通过 [`ctx.inject`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/session-store/src/index.ts#L638) 在数据服务可用时注册请求头、请求上下文和工具历史等状态，图中省略了这类动态接入。

**创建 Agent 时，实际调用方向与第一条箭头相反。** 循环启动时向 `agents` 安装工厂。随后 Web 和子 Agent 的调用方只需访问 `ctx.agents`，由注册表回调循环的工厂。这使调用方可以复用创建协议，无需自行构造循环、会话或输入队列。

## 创建与恢复

[官方 Web 组合](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/util/official-bundles/src/bundles.ts#L14) 在 `dsh-base` 上叠加 `dsh-web-app`。基础配置装入[循环](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L558)，Web 启用[预设注册表](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/web-app/cordis.patch.yml#L708)。[`AgentLoop` 初始化](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L213)先注册模型选择和收件箱投影，再调用 [`agents.setFactory`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent/src/index.ts#L421)。重复安装工厂会报错，卸载会清空工厂槽。没有可用工厂时，[注册表拒绝创建](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent/src/index.ts#L439)。

| 调用场景 | 正式入口 | 这一层额外决定什么 |
| --- | --- | --- |
| Web 新会话 | [`ctx.agents.create`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/api/session-controller/src/agent.ts#L445) | 控制器传入会话身份、模型选项和预设的 `setup` |
| 恢复已有会话 | [`ctx.agents.resume`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/api/session-controller/src/agent.ts#L315) | 循环以可写模式[打开原会话数据](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L588)，按恢复模式准备 Session |
| 从历史位置分叉 | [`source.data.fork` → `agents.createFromData`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/api/session-controller/src/commands.ts#L303) | 先选择继承边界和新 ID，再用派生的数据创建 Agent |
| 直接委派子任务 | [`SubagentManager`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/subagent/subagent/src/manager.ts#L1050) | 根据子会话状态选择 `resume` 或 `create`，传入子任务自己的选项 |

四条路径汇入[同一套工厂方法](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L193)。以新会话为例，[创建数据和准备会话](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L461)后，循环依次完成以下操作。

1. 把 Session 加入 `ctx.sessions`，发布 `session/created`，恢复中断前已领取但尚未开始步骤的输入。
2. 在 Agent 上下文中运行 `setup`，提交预设装配。此时 Session 已可写，预设可以在 Agent 对外发布前装入工具和提示。
3. 把 Agent 加入 `ctx.agents`，等待串行的 [`agent/created`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent/src/index.ts#L605) 监听器完成，返回带 `dispose` 的句柄。初始化失败时，循环取消当前活动，防止排队输入提前启动新轮次。详见[发布顺序与失败分支](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L391)。

### 会话数据、会话对象和投影如何分工

以查找一条待处理输入为例。活跃 Agent 可以从 `ctx.agents` 查到，输入队列由循环注册的 [`inbox` 投影](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/inbox.ts#L93)根据事件重建。[`Session.commit`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/session-store/src/index.ts#L481) 先校验事件、更新日志并调用 `data.append`，再通知 `session/event` 观察者。需要读取指定状态的客户端可使用[投影快照](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-projection/src/index.ts#L561)，无需创建一个执行中的 Agent。

[持久化数据服务](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-data-persisted/src/index.ts#L48)通过 `ctx.get('sessionPersistence')` 查找后端。没有后端时仍能创建内存数据，但[按 ID 恢复](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L554)会失败。基础配置另行挂载 [JSONL 后端](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L142)。[可写打开](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-data-persisted/src/index.ts#L73)会识别未正常结束的尾轮，验证并追加收尾事件。[只读打开](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-data-persisted/src/index.ts#L96)使用不同路径。恢复后的驱动还会[归还未开启步骤的输入](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/inbox.ts#L168)。前者修复日志边界，后者恢复输入队列。单凭这两步无法判断中断前的外部写入是否已完成。

## 输入与唤醒

`followup`、`steer`、`inject` 是 [`dsh-agent` 定义的 Agent 方法](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent/src/runtime-types.ts#L245)。三者的实现在 [`dsh-agent-loop` 的 `ReactLoopAgent.send`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L168)，共用收件箱。

| 方法 | 队列 | 主动唤醒 | 运行中的 Agent 何时消费 |
| --- | --- | --- | --- |
| `followup(message)` | `next-turn` | 是 | 下一轮开始时领取一条普通消息 |
| `steer(message)` | `next-step` | 是 | 最近一次尚未领取输入的步骤。当前活动已取消时，唤醒消息转入下一轮 |
| `inject(message)` | `next-step` | 否 | 下一次领取输入时一并带入。空闲时等待其他消息唤醒 |

例如，空闲时后台先 `inject` 一条作业结果，随后用户 `followup` 追问进度。[`ReactLoopInbox.claim`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/inbox.ts#L199) 先领取 `next-step` 中的补充，再取一条 `next-turn` 普通消息，两者可以进入同一轮首步。已经领取输入的请求不会因此被改写。取消或销毁可能清除待处理输入。

更多场景见[循环推进与停止](../../business/agent-loop.md)、[子 Agent 直接委派](../../business/subagent.md)和[会话恢复](../../business/session.md)。

## 一次模型步骤

一轮对话可以经历多个步骤，一个步骤也可能发出多次模型请求。下面以模型请求调用两个工具为例，按执行顺序列出各插件交接的对象。

| 阶段 | 调用与交接 | 在这个边界已经确定什么 |
| --- | --- | --- |
| 1. 领取输入 | [`preStep`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L286) 领取消息、读取当前模型选择、捕获 `ToolStep`，再调用 [`systemPrompt.assemble`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/system-prompt/src/index.ts#L696) | 当前步骤的模型、工具定义和提示组装结果已经选定。`agent/pre-step` 仍可拒绝进入步骤 |
| 2. 准备请求 | 循环执行 [`agent/request`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L612)，调用 [`llm.prepareCall`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm/src/index.ts#L955)，再[构建请求并读取响应流](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L461) | 适配器解析调用参数。请求钩子不能在这时改换已选定的提供方和模型 |
| 3. 记录模型输出 | 循环把成功流写成 [`assistant/message`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L556)，提取 `tool-call` 块 | 日志中已有模型提出的两次调用，此时还没有工具执行结果 |
| 4. 执行与结算 | 循环把调用、取消信号、原 `ToolStep` 和轮次位置交给 [`tools.execute`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/index.ts#L556) | 工具服务复核绑定、执行策略和工具，将 [`tool/result`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/batch.ts#L252) 按调用顺序追加到 Session |
| 5. 判断下一步 | 循环将 [`additionalContexts`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L572) 加入 `next-step`，检查 `concluded` 和待处理输入 | 普通工具结果通常交回模型。工具可要求结束，循环在 [`agent/turn-stopping` 后再次检查队列](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L378) |

### 两个容易混淆的失败分支

**模型请求失败，谁决定是否重试？** 当响应流以 `error` 或 `aborted` 结束时，[循环先记录 `assistant/attempt`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L524)，再触发 `agent/request-error`。独立的 [`dsh-llm-retry`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm-retry/src/index.ts#L221) 检查策略和重试次数，处理退避。循环检查取消信号，只有收到 `retry` 才继续。未获得重试决定时抛出模型错误。重试仍使用同一步的 `ToolStep` 和提示组装结果，循环会[重新准备请求并刷新上下文](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L429)。因此一次重试不等于开始了新的模型步骤。

**模型看到过的工具，为什么仍会失败？** [`ToolStep.capture`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/step.ts#L30) 保存本步可见的定义对象。假设模型生成参数期间，插件撤下工具 A，又用相同名称注册了新实现。执行时，工具服务从当前根注册表解析定义，并调用 [`ToolStep.declares`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/step.ts#L44) 比较对象身份。新定义即使同名也不能接手旧调用，原调用按 [`UNKNOWN_TOOL`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/index.ts#L538) 处理。若整个根注册表在步骤捕获前就不可用，则捕获直接失败。

### 两个工具能否并行

[调度器](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/batch.ts#L108)只把允许并行的调用放入并发池。默认上限为 [10](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/batch.ts#L24)，可通过 [`agent-loop.maxParallelToolCalls`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/index.ts#L176) 调整。若两个调用都可并行，第二个先完成时仍按模型给出的顺序提交结果和补充上下文。若第二个必须独占，它会等待前面的并行调用结束。

取消时，调度器停止启动新调用，等待已启动的调用结束，并为跳过的调用记录结果。调度器内部异常则通过 [`ToolBatchExecutionError`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/batch.ts#L93) 保留部分结果。循环接收已产生的上下文，并在[步骤异常处理](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L350)中为有调用记录却缺少结果的项补记结果。这里补齐的是会话记录，不能由此推断外部操作成功。

## 哪些能力由配套插件提供

下表列出改动某条规则时应先查的装配点。配置中的 `standard` 负责为具体 Agent 选择能力。宿主服务、服务实现和预设内的业务工具分开装配，详见 [Web 外层配置](standard-preset-comparison.md#web-宿主怎样装配核心插件)。

| 要改变的行为 | 首先查看 | 与核心服务的边界 |
| --- | --- | --- |
| 新会话默认用哪个模型 | [`dsh-agent-default-model`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-default-model/src/index.ts#L68) | 管理默认选择。进行中的会话由循环读取自己的 `modelSelection` |
| 接入另一个模型提供方 | [`dsh-llm-pi-ai`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm-pi-ai/src/index.ts#L391)、[DeepSeek 适配器](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm-deepseek/src/host.ts#L84) | 经 [`llm.registerAdapter`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/llm/llm/src/index.ts#L383) 注册路由，模型请求重试另由 [`dsh-llm-retry`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L99) 处理 |
| 改变模型能直接调用的工具 | [原生根](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tool-registry-native/src/index.ts#L18)、[PTC 根](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tool-registry-ptc/src/index.ts#L180) | 两者通过 `tools.setRoot` 接入。基础配置[启用原生根、禁用 PTC 根](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L541)，PTC 另需 `ptcRuntime` |
| 工具需要审批、超时或大结果处理 | [执行前决策](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/pipeline.ts#L312)、[超时策略](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/guard/timeout-policy/src/index.ts#L56)、[大结果策略](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/spill/spill-policy/src/index.ts#L134) | `tools/pre-execute` 可要求审批，`tools/execute` 包装实际执行，`tools/post-execute` 处理结果。基础配置另选[超时与原文保存策略](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/bundle/base/cordis.patch.yml#L438) |
| 切换会话日志介质 | [`dsh-session-persistence-jsonl`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/session/session-persistence-jsonl/src/index.ts#L347) | 提供 `sessionPersistence`。数据层仍负责创建、打开和校验，活动会话仍由 `sessions` 管理 |
| 给不同角色分配能力 | [`dsh-agent-preset-registry`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/preset/agent-preset-registry/src/index.ts#L53) 和[预设挂载](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/preset/agent-preset-registry/src/index.ts#L147) | 预设注册表管理挂载作用域。创建方通过 `setup` 应用选定组合，主循环仍共用 |

## 源码目录与运行时的对应关系

固定版本的 `packages/core` 下有 **12 个包**。其中 5 个位于上文八项主链路内。其余 3 个主链路提供方分布在 `packages/llm` 和 `packages/session`。

| `packages/core` 中的包 | 数量 | 在主链路中的位置 |
| --- | ---: | --- |
| `agent`、`agent-loop`、`session-store`、`system-prompt`、`tools` | 5 | 提供表中的五个宿主服务 |
| [`session`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/session/src/index.ts#L20)、[`session-data`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/session-data/src/data.ts#L385)、[`scope`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/scope/src/index.ts#L137) | 3 | 分别提供会话契约和辅助函数、数据服务抽象、作用域与事件分发原语 |
| `tool-registry-native`、`tool-registry-ptc` | 2 | 为同一工具服务提供可选根注册表 |
| `agent-default-model` | 1 | 为各入口提供默认模型选择 |
| [`agent-tool-presentation`](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-tool-presentation/src/index.ts#L50) | 1 | 上游已标记弃用的工具呈现选择器，保留供旧配置使用 |

按目录寻找另外三项时，查 `packages/llm/llm`、`packages/session/session-data-persisted` 和 `packages/session/session-projection`。如需查找更多插件，见[全库插件清单](plugin-catalog.md)。该清单的统计版本以其正文为准。

## 核对范围

本文依据 [DeepSeek Harness 提交 `5cbf6b8d61`](https://github.com/deepseek-ai/deepseek-harness/commit/5cbf6b8d614020bb10f4c1343b0f26c61a40767f) 和[上游架构说明](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/docs/architecture.zh.md#L9)。核对时本地 `evals/agents/deepseek-harness` 工作树干净。复核时先读 `packages/core/agent-loop/src/index.ts` 的 `static inject`，按服务名追到提供方，再到 `packages/bundle/base/cordis.patch.yml` 和 Web 补丁检查装配。目录数量只统计 `git ls-files 'packages/core/*/package.json'` 返回的包清单。

以上结论来自源码走读，覆盖官方 Web 组合、原生工具路径及列出的异常分支。用户补丁、其他宿主和运行中实际激活的插件可能改变装配结果。本次未启动 DSH 或执行模型评测。
