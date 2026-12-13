# ADR 0085 受信任模块的装配与释放

2026-12-13。采用内部破坏式重构。适用于正式应用和经同一 Web 入口接入的评测环境。验收记录见文末。

## 问题与依据

[代码地图](../architecture/code-map.md)中的组合根在 `d53aa7d6` 加工作树上同时选择实现、解释 Skill 脚本目录、组装实验、委派和会话。运行 `rg -n '_tool_executor.register|contributions.register' src/personal_agent/orchestration/runtime.py` 可以看到两种登记路径和动态来源。会话工厂还要认识 Goal、工作区、MCP 和四项控制。评测在创建应用后持有可写执行器。构造中断时外层尚未登记整个 Runtime 的关闭回调。仅移动工厂不能解决注册时序和拆除责任。

对照本地 DeepSeek Harness 固定版本 [Profile 组合](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/boot/app-boot/src/profile-context.ts#L75)、[依赖退出](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/vendor/cordis/src/fiber.ts#L734)、[工具贡献和指引](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/index.ts#L156)、[预设挂载](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/preset/agent-preset-registry/src/index.ts#L107)、[目标驱动](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/goal/goal-round-driver/src/index.ts#L387)。采用依赖先建立、消费者先退出、按作用域贡献操作和服务与工具分离。固定部署采用显式 Python 工厂和上下文管理器。动态来源已有 MCP 连接代际，跨进程操作沿用冻结绑定。无需热加载、服务定位器或持久插件表。单一外部实现只作设计参考。

## 决定与验收

1. R1。先将创建和关闭配对。组合根按依赖装配，最后连接驱动。构造失败回滚已登记资源，正常关闭先停消费者。故意用重名环境工具启动一次，须明确失败，原进程能重新构建和关闭。对照正常启动、关闭及关闭后重复释放。
2. R2。模块按需提交普通定义、动态来源、本地操作、控制操作及随附策略。只在构建期间写入，共享执行器持有唯一可执行定义。主会话与子激活从同一装配结果选择步骤行为。保留每步实时可见性、权限和原定义检查。替换两处评测安装器和通用启动入口，移除外观上执行器、Agent 注册和直接改写配置的入口。父子授权绑定归委派权限模块，通用装配只消费判定函数。两者各核对一次声明与正常装配。
3. R3。Goal 服务拥有合法迁移和精确重放，模块负责顶层工具、指引与驱动。通用准入和派发不再按 `update_goal` 字面量放行。收尾不新增写权限。MCP 加载必须重投影并逐项复核。与 [Goal 原件](../../.tmp/goal-composition-20261206/audit.json) 的关闭两步、开启三步对应检查工具、指引与收尾。核对过期及重放。授权和事务仍由原有入口负责。
4. R4。迁出 Skill、网络、文件、Bash、实验和委派装配，保留受治理执行、回执、完成与事件分域。前述搜索结果在 Runtime 中降至零。复用[工具装配回放](../optimization/to_verify/conversation-tool-contributions.md#2026-12-13-实施与验证)，在独立快照和新代码各运行一次 `host`、`scenarios`、`recovery`、`child`、`background`。要求四份请求字节、十三组声明与持久受理、六个恢复窗口、两种子授权和后台输出一致。每组用本机服务，十分钟重审成本，不调用付费模型。

复核现有接口发现，通用会话仍按四个名字识别委派控制，本地操作与执行器还可能同名。由委派模块随这批控制声明只读限制继承规则，按本步最终动作生成协作指引。只允许这批控制传递父级限制，子会话仍按授权选择。封存时检查本地名称与静态及动态来源的冲突。额外用本地 stdio 服务核对构造失败和正常退出时的进程回收、按需加载、拒绝目录外名称和正确调用。

整体复核时重点防止子会话继承父级控制、动态目录被封死、先启动后注册、失败遗漏释放。出现越权、重发或未解释的请求差异即停止对应接入，按原工作树快照定位。旧接口直接撤销，不迁移或删除用户数据。装配多一层工厂调用，换取规则在所属模块内变更。验收限定工程与局部行为，不能据此声明产品收益。

## 实施记录

2026-12-13。在本机保存[改前工作树](../../.tmp/module-composition-1213/base/src/personal_agent/)与[文件摘要和结构对照](../../.tmp/module-composition-1213/audit.json)。[代码地图](../architecture/code-map.md#受信任模块装配)说明现行入口。Runtime 构建段从 339 行降至 205 行，直接登记从 12 处降至 0 处。通用装配不再依赖原先 8 个具体实现。新增 5 个工厂文件，生产与评测 Python 合计净增 312 行。12 个包的 28 条依赖边保持一致。

| 范围 | 已验证结果 |
| --- | --- |
| R1 资源 | [本地 MCP 进程](../../.tmp/module-composition-1213/mcp-report.json)完成握手后，环境工具与本地 Goal 操作重名，装配明确失败。失败回滚、重建后的正常关闭均核对了对应进程已经退出，重复关闭成功。 |
| R2 评测与作用域 | 两种环境各拒绝一次重复定义，随后能在同一进程重建。[Web 实际请求](../../.tmp/module-composition-1213/web-result.json)中 CooperBench 的一项工具仅供会话使用，ClawArena-Team 的三项工具各声明一次，直接工具列表与各自配置一致。 |
| R3 目标与加载 | [Goal 回放](../../.tmp/module-composition-1213/verified-extra.json)关闭两步、开启三步，前后工作树的工具声明逐步相同。收尾只有状态报告。相同调用重放仍为修订 2，换调用标识提交过期轮次被拒绝。[MCP 轨迹](../../.tmp/module-composition-1213/mcp.trace)先拒绝含目录外名称的整次选择，合法加载后读取账单，实际远端调用一次。 |
| R4 行为保持 | [对照结果](../../.tmp/module-composition-1213/comparison-verified.json)中附件四份请求字节相同。13 组场景的 29 次工具声明、5 次持久受理、6 个恢复窗口、两种子授权与一次后台作业均通过既定断言。 |

本机以 WSL 的 `bash .tmp/module-composition-1213/run.sh` 运行改前 `base` 和改后 `verified` 的 `extra host scenarios child recovery background`，改后另跑 `local_mcp launch_web`。用仓库虚拟环境执行[结果对照](../../.tmp/module-composition-1213/compare_verified.py)和[结构审计](../../.tmp/module-composition-1213/audit_composition.py)。临时数据库并行初始化有一次在进入应用前超时，延长离线驱动等待后完成。分层、工程规范、编译与 Ruff 的 F401、F811、F821 检查通过。

Goal 使用 12 月 6 日归档的响应内容，转换为本机流式返回并替换本次生成的 Goal 标识。历史自动轮次还提供澄清操作，改前和改后均按[直接用户任务](../../src/personal_agent/application/conversation/plan_mode.py)限制澄清。对历史原件只核对目标操作、指引及收尾，完整工具声明以同批工作树为准。上述验证使用本地回放和受控工具场景，未评估真实模型质量、远端评测成绩或发布就绪性。
