# ADR 0085 受信任模块的装配与释放

2026-12-13 的首次模块拆分。依赖先建立、消费者先退出的决定保留。手工工厂安装随后由 [ADR 0087](0087-plugin-runtime.md) 的插件装配替换，工具注册表见 [ADR 0097](0097-tool-runtime.md)。

## 问题与依据

[代码地图](../architecture/code-map.md)中的组合根在 `d53aa7d6` 加工作树上同时选择实现、解释 Skill 脚本目录、组装实验、委派和会话。在该快照运行 `rg -n '_tool_executor.register|contributions.register' src/personal_agent/orchestration/runtime.py` 可以看到两种登记路径和动态来源。会话工厂还要认识 Goal、工作区、MCP 和四项控制。评测在创建应用后持有可写执行器。构造中断时外层尚未登记整个 Runtime 的关闭回调。仅移动工厂不能解决注册时序和拆除责任。

对照本地 DeepSeek Harness 固定版本 [Profile 组合](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/boot/app-boot/src/profile-context.ts#L75)、[依赖退出](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/vendor/cordis/src/fiber.ts#L734)、[工具贡献和指引](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/index.ts#L156)、[预设挂载](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/preset/agent-preset-registry/src/index.ts#L107)、[目标驱动](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/goal/goal-round-driver/src/index.ts#L387)。采用依赖先建立、消费者先退出、按作用域贡献操作和服务与工具分离。当时固定部署采用显式 Python 工厂和上下文管理器。动态来源已有 MCP 连接代际，跨进程操作沿用冻结绑定。无需热加载、服务定位器或持久插件表。单一外部实现只作设计参考。

## 决定与防护

- R1　组合根配对登记资源的创建与关闭。构造失败回收已取得的资源，正常关闭先停消费者。
- R2　只在构建时登记普通定义、动态来源、控制和策略。评测安装器与正式入口共用装配。封存时检查静态、本地与来源保留名称的冲突，派发时仍复核授权。
- R3　Goal 服务负责状态迁移与精确重放，收尾不得扩大写权限。MCP 加载后须重新投影并复核每一项。
- R4　技能、网络、文件、Bash、实验和委派分别提供工厂。委派声明父级限制的传递规则，实际指引取决于当步可用动作。复用[工具装配回放](../optimization/to_verify/conversation-tool-contributions.md#2026-12-13-实施与验证)核对行为保持。

工厂增加一次调用，换取各模块独立维护装配规则。出现越权、重发或无法解释的请求差异时，停止对应接入并按改前快照核对。

## 实施记录

2026-12-13。在本机保存[改前工作树](../../.tmp/module-composition-1213/base/src/personal_agent/)与[文件摘要和结构对照](../../.tmp/module-composition-1213/audit.json)。[代码地图](../architecture/code-map.md#受信任模块装配)说明现行入口。Runtime 构建段从 339 行降至 205 行，直接登记从 12 处降至 0 处。通用装配不再依赖原先 8 个具体实现。新增 5 个工厂文件，生产与评测 Python 合计净增 312 行。12 个包的 28 条依赖边保持一致。

| 范围 | 已验证结果 |
| --- | --- |
| R1 资源 | [本地 MCP 进程](../../.tmp/module-composition-1213/mcp-report.json)完成握手后，环境工具与本地 Goal 操作重名，装配明确失败。失败回滚、重建后的正常关闭均核对了对应进程已经退出，重复关闭成功。 |
| R2 评测与作用域 | 两种环境各拒绝一次重复定义，随后能在同一进程重建。[Web 实际请求](../../.tmp/module-composition-1213/web-result.json)中 CooperBench 的一项工具仅供会话使用，ClawArena-Team 的三项工具各声明一次，直接工具列表与各自配置一致。 |
| R3 目标与加载 | [Goal 回放](../../.tmp/module-composition-1213/verified-extra.json)关闭两步、开启三步，前后工作树的工具声明逐步相同。收尾只有状态报告。相同调用重放仍为修订 2，换调用标识提交过期轮次被拒绝。[MCP 轨迹](../../.tmp/module-composition-1213/mcp.trace)先拒绝含目录外名称的整次选择，合法加载后读取账单，实际远端调用一次。 |
| R4 行为保持 | [对照结果](../../.tmp/module-composition-1213/comparison-verified.json)中附件四份请求字节相同。13 组场景的 29 次工具声明、5 次持久受理、6 个恢复窗口、两种子授权与一次后台作业均通过既定断言。 |

本机以 WSL 的 `bash .tmp/module-composition-1213/run.sh` 运行改前 `base` 和改后 `verified` 的 `extra host scenarios child recovery background`，改后另跑 `local_mcp launch_web`。用仓库虚拟环境执行[结果对照](../../.tmp/module-composition-1213/compare_verified.py)和[结构审计](../../.tmp/module-composition-1213/audit_composition.py)。临时数据库并行初始化有一次在进入应用前超时，延长离线驱动等待后完成。分层、工程规范、编译与 Ruff 的 F401、F811、F821 检查通过。

Goal 使用 12 月 6 日归档的响应内容（[Goal 原件](../../.tmp/goal-composition-20261206/audit.json)），转换为本机流式返回并替换本次生成的 Goal 标识。历史自动轮次还提供澄清操作，改前和改后均按[直接用户任务](../../src/personal_agent/application/conversation/plan_mode.py)限制澄清。对历史原件只核对目标操作、指引及收尾，完整工具声明以同批工作树为准。上述验证使用本地回放和受控工具场景，未评估真实模型质量、远端评测成绩或发布就绪性。
