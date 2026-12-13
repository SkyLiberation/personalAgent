# ADR 0087　用 Dishka、Pluggy 和 Pydantic 装配插件

2026-12-13。承接 [0085](0085-runtime-modules.md) 和 [0086](0086-capability-records.md)。替换内部装配协议，不保留旧安装器或迁移历史数据。

## 问题与选择

在 `d53aa7d66b3e` 加[改前工作树](../../.tmp/plugins-1213/base/src/personal_agent/)上，`AgentRuntime._compose` 逐个传入安装函数的依赖，创建两个资源栈。用 `rg 'install_|bind_bash|bind_workspace_changes|contributions' src/personal_agent/orchestration/runtime.py` 可见新增工具提供方必须改宿主。`AgentEvents` 维护同步控制、决策反馈两份订阅，再按扩展类分派，历史准备另走串行回调。仅把函数挪到新文件仍需维护这些路径。

对照 DeepSeek Harness 固定提交 [启动及失败释放](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/boot/app-boot/src/index.ts#L1378)、[依赖激活和拆除](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/vendor/cordis/src/fiber.ts#L639)、[业务服务与工具分开](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/schedule/tool-schedule/src/index.ts#L357)、[工具及指引共同登记](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/index.ts#L168)、[请求前阶段](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent-loop/src/agent.ts#L295)。采用按配置组合、按类型解析依赖、按作用域绑定、退出释放。通用依赖服务按部署构建，变更时重建宿主。运行中允许临时同步扩展与 MCP 来源目录变化。当前没有需要在线替换 Python 服务的消费者。

## 责任与验收

1. 由 Pydantic 校验部署插件选择，默认集合保持现有声明。独立可选模块可撤下，核心治理、工作区授权、持久恢复和来源身份不可由配置关闭。仅加载明确选择的受信任实现。未知、重名或依赖缺失必须在启动时失败。用临时部署对照默认与裁剪后的请求，核对未安装、重名及资源退出。
2. 使用 [Dishka 1.10.1 依赖校验](https://github.com/reagento/dishka/blob/1.10.1/src/dishka/graph_builder/validator.py)、[贡献收集](https://github.com/reagento/dishka/blob/1.10.1/src/dishka/provider/make_union_mode.py#L11)和[作用域释放](https://github.com/reagento/dishka/blob/1.10.1/src/dishka/container.py#L238)。工厂提供服务与能力，宿主只消费装配结果。必须在提供方释放前停驱动、停止工作线程。当前轮权限、原绑定、冻结事实、子授权、结果读取和历史重放仍由原业务入口判断。对照构造失败后 MCP 进程回收与同进程重建。
3. [Pluggy 1.7.0](https://github.com/pytest-dev/pluggy/blob/1.7.0/src/pluggy/_manager.py#L185) 承担同步阶段注册、签名检查、调用与解绑。保持注册顺序、首个非空决定、作用域过滤、错误传播与激活资源逆序清理。观察者隔离、事务和授权继续各自执行。用真实会话回放验证临时扩展、拒绝、解绑和反馈，检查旧分派删除。
4. 复用[上一轮工具场景](../optimization/to_verify/conversation-tool-contributions.md)，分别运行改前、改后 `host scenarios child recovery background extra`。四份附件请求逐字节相同，13 组工具场景、5 项持久受理、六个恢复窗口、两种子授权、后台结果、Goal 开关与重放均须一致。另跑 MCP、两个 Web 启动器、取消、撤去执行器和启动时不可用。用本地临时 PostgreSQL 和归档或受控 HTTP，禁止把这些结果外推为模型质量。单组十分钟仍无结果则复核阻塞。

最大风险是默认声明顺序变化、授权通过容器旁路、延迟构造把配置错误推迟到首请求，以及插件互相等待。构造期解析完整贡献并封存，实际子激活才绑定独立会话。发现越权、重复派发、资源未回收或未解释的默认请求差异即停止对应接入。框架增加两个生产依赖，以减少宿主手工接线和重复的注册协议作为验收依据。

## 落地与证据

[装配入口](../architecture/code-map.md#受信任模块装配)为每个 Runtime 创建独立容器，按类型收集 [PluginContribution](../../src/personal_agent/orchestration/conversation_tools.py)。同一宿主只构建一次主会话。每次受委派的子激活都取得独立的会话实例和检查点。外部入口按[部署名单](../env.md#运行时插件)加载，只注册为贡献工厂。Pluggy 的阶段契约见[同步扩展](../architecture/hooks.md#决策准备与终答前检查)。

插件资源可能晚于调用它的执行器构造。单靠逆序析构会使工作线程先失去依赖。宿主用独立的退出栈先停止驱动、子任务及作业调度，关闭派发入口，再让容器逆序释放插件资源。工具网关沿用原有超时语义，关闭线程池不强制中断正在运行的调用。长耗时插件应自行处理截止时间及未结束调用的资源释放。没有验证任意第三方阻塞调用的退出时限。

2026-12-13 在改前快照与本次工作树执行 [Offline Eval](../../.tmp/plugins-1213/check_results.py)。用临时 PostgreSQL、SQLite、归档响应和受控 HTTP 运行正式装配及会话入口。[结果](../../.tmp/plugins-1213/comparison-final.json)限定于下列边界。

| 边界 | 对照结果 |
| --- | --- |
| 附件、补充与后续轮 | 两轮的 4 份模型请求逐字节相同，答案、用量和执行顺序一致 |
| 工具与持久受理 | 13 组场景的 29 次工具声明一致。5 条受理的请求摘要、作用域、调用及物理绑定一致。6 个恢复窗口和 4 个执行器撤出场景符合预期 |
| 委派、后台与目标 | 核对两组子激活授权、子任务禁止后台执行、后台完成与取消、两组执行器不可用。Goal 开关共 5 次请求，重放与过期调用拒绝通过 |
| 部署与连接 | 两个评测 Web 启动器通过。MCP 构造失败和正常退出均回收进程，混合非法选择未派发，合法调用仅执行一次 |
| 外部包 | [临时插件](../../.tmp/plugins-1213/profiles.py)撤下三组可选工具，挂载仓库工具和四类同步扩展。拒绝后不请求模型，解绑后独立会话恢复正常。验证顺序、范围、可见反馈和清理。重复名、非法名、未知名、依赖缺失、工厂异常、工具冲突六种启动错误均被拒绝，已产出的资源均释放 |
| 检索实验 | 后端不可用时均记录执行失败。重建后受理记录不变。两次独立运行的请求摘要和绑定相同，命令的受理时间、截止时间及相应命令摘要不同 |

[工程对照](../../.tmp/plugins-1213/audit.json)以改前工作树为基准。Runtime 构造段从 205 行降至 82 行，直接安装调用从 10 处降至 0。删除 6 个可变装配方法和 Agent 的两套同步订阅。20 个 Python 文件合计净增 310 行，包含依赖提供方、部署选择和阶段契约。包间依赖保持 28 条。未进行真实模型产品评测，也未评估模型质量、性能或发布资格。

本地复核从仓库根执行。运行目录、改前快照和临时插件属于本次诊断材料。

```powershell
wsl -d Ubuntu -- bash .tmp/plugins-1213/run.sh base host scenarios extra child recovery background experiment
wsl -d Ubuntu -- bash .tmp/plugins-1213/run.sh final host scenarios extra local_mcp launch_web child recovery background cancel loss unavailable denied_child experiment
wsl -d Ubuntu -- bash .tmp/plugins-1213/run.sh profile profiles
.\.venv\Scripts\python.exe .tmp/plugins-1213/check_results.py
.\.venv\Scripts\python.exe .tmp/plugins-1213/audit.py
```
