# ADR 0079　本地子会话的工具预设

## 场景与判据

部署需要把检索、下载等操作交给本地子会话，同时让负责人只协调和交付。旧运行 [bd_preview_015](../../.tmp/sb-pa-after50-20261208/cases/bd_preview_015/report.json) 的首个实发请求含五个业务工具，17 次模型请求未创建子会话。组合根向两侧传入同一份工具组，直接去掉扩展组也会剥夺子会话的工具。只在评测器删模型声明无法阻止派发或保护续发。

## 采用依据与边界

参考本仓库固定的 DeepSeek Harness `da0d9842537f4ce472691d53ad9467eaa5a0b0a8`。核对范围为这个指定实现与本地委派链，不推断其他框架的收益。

| 需要 | 参考实现 | 本工程决定 |
| --- | --- | --- |
| 派工选择 | [tool-subagent](../../evals/agents/deepseek-harness/packages/subagent/tool-subagent/src/index.ts) 解析预设，[childSessionMeta](../../evals/agents/deepseek-harness/packages/subagent/subagent/src/child-agent.ts) 保存选择 | 部署限定候选，模型在 `start_agent.profile` 中选用获准的成员。预设的声明与会话绑定见 [ADR 0087](0087-plugin-runtime.md)。 |
| 绑定与恢复 | [注册表](../../evals/agents/deepseek-harness/packages/preset/agent-preset-registry/src/index.ts) 将选择装配到会话作用域，启动后锁定。[会话投影](../../evals/agents/deepseek-harness/packages/preset/agent-preset-registry/src/session.ts) 恢复选择 | `ChildSession` 在首次准入保存不可变的预设及其工具范围，纳入原意图摘要和 PostgreSQL 会话记录。再次激活和领取时核对部署，撤销或同名变更即拒绝。不新增存储或迁移旧记录。 |
| 可见性与执行 | [Harness 角色插件](../../evals/SwarmBench/roles.mjs) 限制继承工具，[Harness 派发流水线](../../evals/agents/deepseek-harness/packages/core/tools/src/pipeline.ts) 复查定义 | 投影和派发都检查工具组、名称、资源、租约和父任务限制。各预设的工具注册表按 [ADR 0097](0097-tool-runtime.md) 装配。 |

## 责任与防护

[主预设的成员名单](../context/local-tools.md#本地子会话工具预设)决定可选范围。省略 `children` 时，`local` 继承父预设。空数组关闭本地派工。具名成员必须显式列出 `tools.allow`，并与工具组取交集。空名单只允许文本答复。通过[动态角色](0089-dynamic-role.md)派工时，模型只能在基础预设内缩减工具。

委派账本在首次受理时固定绑定。换选、移除、同名权限变化或在具名和继承模式间切换，均不能改绑旧会话。续发在预留前拒绝，已受理的激活在领取时按 `blocked` 终态回送。绑定增加了一份只读配置和恢复校验，避免根据新部署重解释旧授权。

## 会话工具边界

[实跑主轮](../../.tmp/pa-preset-20261210/real015/turn_9ffb4c45a621dca5bdf6b93c.trace.json)的第 10、11 步拒绝提前交付时，主循环在英文请求中插入中文反馈，要求使用未声明的 `await_results`。两次后续请求都只声明了 `tool_wait_agent` 一种等待操作。请求构造器另行判断工具名称和团队组合，无法约束这条反馈。只改反馈文字仍会让调用方各自解释权限。

[`tools` 插件](0093-tools-plugin.md)为主会话与每次子激活装配 [SessionTools](../../src/personal_agent/application/conversation/session_tools.py)。它持有不可变授权绑定与原有的处理器、执行端口和实时授权检查。[每次投影](0092-child-tool-access.md)根据当前轮次、工具目录和回执筛选，封存动作声明与指引。控制动作自行声明开放条件。会话服务转交轮次、协调动作和持久化绑定，请求构造器按原顺序拼接工具系统返回的声明与指引。审批、执行和恢复仍在各自边界核验。委派服务判定是否还有工作，等待反馈使用当步的声明和预算。

沿用已有注册和组合根，避免增加事件派发、第二份工具目录或新的可写权限状态。删除分散的组名与名称过滤、请求构造器中的工具组合分支和主循环中的加载器例外。未启用的工具不能从技能脚本、按需加载目录或恢复路径获得权限。新轮次必须记录授权绑定，不迁移旧轮次。

声明扩权、原绑定无法核对或失效授权仍可执行时，停止采用并保留轨迹。

[会话工具诊断](../../.tmp/session-tools-20261210/verification.json)用实跑封存请求复核第 10、11 步，中英文均只提示当步已声明的等待操作。通过正式 Web 强制提前交付时，下一次模型请求给出了正确的等待调用名。两次激活和越权诊断中，重构前后 12 对请求的首条系统消息与完整工具声明一致。按需加载诊断只允许列目录，加载下载操作被拒绝，列目录加载和执行均成功。控制组诊断中保留四项控制和状态动作，Bash 调用被拒绝。另两次 Web 诊断都加载了相同技能，只有允许 Bash 的部署在回执中发布脚本目录。脚本化诊断不计模型分。

## 验收

原题 `bd_preview_015` 要求负责人只协调和交付，成员只能使用指定的五项业务操作与通信工具。成功业务调用必须有子会话回传。未派工、未收齐或超时均不算编排通过。文件 F1 和严格交付由[评测入口](../../evals/SwarmBench/README.md)独立判定。

[实跑结果](../problems/SwarmBench/README.md#整体表现)分别记录权限、编排和严格交付。[隔离诊断](../../evals/SwarmBench/README.md#personalagent-主子会话隔离)覆盖越权拒绝、同一会话再次激活和回传。用实跑保存的会话记录离线核对预设移除、换选和同名权限变更，三种情况均拒绝沿用原绑定。
