# GPT Researcher A2A 委派

GPT Researcher 是 Conversation 可选择的外部 Agent 执行资源。父 Conversation 拥有用户目标、下一步决策和最终交付；AgentGateway 拥有提交、远端生命周期、执行结果与 Artifact 引用。

## 当前链路

```text
中文用户目标
  -> Conversation 物化授权后的 start_agent
  -> 模型选择 gpt_researcher profile 并提供有界任务
  -> Application 校验能力与委派边界
  -> AgentTask + DelegationGrant + 稳定 submission_key
  -> 返回 activation_ref，父级可继续独立工作
  -> 后台执行侧通过 AgentGateway 提交与轮询
  -> 子级状态、ArtifactRef 与有界内容进入父级收件箱
  -> 父 Conversation 判断补证、综合与最终交付
  -> 适用 Verification 与 Completion
```

原生委派动作由 [Conversation 工具](../../src/personal_agent/plugins/subagent/tool_subagent/start.py) 声明。外部激活由 [委派执行](../../src/personal_agent/plugins/subagent/subagent_external/plugin.py) 调用 [AgentGateway](../../src/personal_agent/agents/gateway.py)。配置与外部服务启动见 [env.md](../env.md#gpt-researcher-a2a-配置)。

## 提交、预算与恢复

父级从已准入委派构造 `AgentTask` 和 `DelegationGrant`，以运行引用与 `action_id` 派生稳定提交键。Gateway 的 durable submission 保护重复提交，事实与恢复规则见 [ADR 0004](../adr/0004-durable-agent-submission-and-artifact-reference.md)。

[主预设](../env.md#运行时插件)限定可选成员。受理时固定成员身份、提供方、协议和目标摘要。GPT Researcher 将端点和研究配置计入摘要，排除启用开关、并发上限和超时。派发时复核原绑定，网关在提交及后续远端调用前核对授权与绑定。原目标不可用或预设撤权时，未提交的激活记为受阻，已有提交且无法核实终态的激活记为结果未知。不得把原任务标识交给新目标轮询或取消。[委派恢复](../../src/personal_agent/plugins/subagent/subagent/scheduler.py) · [提供方校验](../../src/personal_agent/agents/gateway.py)

外部 A2A 激活只接受一次任务，返回句柄后由后台执行侧轮询。达到期限或关闭原任务时，执行侧通过 Gateway 对账或请求停止。父级在下一次安全模型步骤消费有界摘录和原件引用，也可通过 `await_results` 登记等待。[原轮续跑决定](../adr/0064-continuable-agents-and-background-results.md)

能力未装配或不可用时，Application 返回明确反馈。模型的 Agent 选择、Gateway 的授权和实际远端结果分别记录；拒绝后不能由执行器静默替换 provider 或改写子目标。

### A2A 任务响应的校验归属

**A2A-01：** 提交、查询和取消收到 JSON-RPC 任务结果时，由 [A2A 客户端](../../src/personal_agent/infra/a2a.py)统一拒绝非对象结果，并以同一解析规则返回 `A2AResearchResponse`。原先三个调用分别执行同一判断，错误文案和解析入口需要同步维护。复用客户端现有 RPC 方法即可集中这一规则，无需添加一层包装。Runtime 仍装配 [GPT Researcher Adapter](../../src/personal_agent/agents/gpt_researcher_a2a.py)，由 Adapter 消费客户端结果并负责状态和产物交接。

验收以改动前源码为基线：用 `rg -n 'non-object task result' src/personal_agent/infra/a2a.py` 确认校验从三处减到一处，再逐条对照三种 RPC 的方法名、参数、传输、解析顺序和异常，以及提交和流读取的上游调用。任一差异超出校验位置即撤回本轮重构。历史[真实委派记录](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/evidence-acquisition.md#L208)仅提供报告交接的运行依据；本轮验收是源码对照和工程检查。

## 证据与交付

A2A 响应可解析只证明协议形状；子任务终止与有 Artifact 只证明远端执行结果。父级按原用户要求核对来源、覆盖、时效和冲突，必要时继续读取或核验，再提交唯一最终答复。具体验收由[核验专题](../topics/verification-and-completion.md)拥有。

历史委派成功不能外推到当前模型和配置。现行验证分工见 [QLT](../devSpec/quality-security.md#1-测试职责与覆盖)，历史单元测试只读保留。
