# ADR 0092　按步骤捕获本地子会话的工具范围

2026-12-17 已实现，按原题阶段产物和定向 Web 运行分别验证。

## 问题与范围

MS-Eval 的 [成绩汇总题](../../.tmp/ms-no-budget-1217/run2/canvas-grade-summary/report.json)在 1,800 秒观察期内未完成。两名普通成员首步分别等待 564.04 和 563.19 秒才发出模型请求，模型响应仅用 2.48 和 2.14 秒。每份请求有 131 个 MCP 工具和 3 项其他声明。原来的 `SessionTools.capabilities` 每筛选一项就调用一次子会话检查点，重复续租、读取资源并解码父轮历史。子会话不能命中父会话的解码缓存。

同题第 511 版父轮在临时库中跨会话读 10 次约 3.68 秒，同会话缓存命中约 0.025 秒。原始运行的修订在变化，不能用末版成本精确拆分 564 秒。目标是消除工具数量对授权读取次数的放大，保留模型自由选角、权限、任务截止时间、等待和评分规则。

## 方案与防护

DSH [Agent 循环](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/agent-loop/src/agent.ts#L295)在组装请求前用 [ToolStep.capture](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/step.ts#L31)取得本步骤声明。[执行入口](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/index.ts#L559)检验当前定义仍属于该步骤，[流水线](https://github.com/deepseek-ai/deepseek-harness/blob/5cbf6b8d614020bb10f4c1343b0f26c61a40767f/packages/core/tools/src/pipeline.ts#L315)另做执行检查。本工程已有步骤声明和派发校验，采用其作用域和消费顺序，保留本地持久激活、资源引用和工作区限制。

| 需求 | 责任、调用和失效条件 | 验收 |
| --- | --- | --- |
| C1 一次清单一次捕获 | [会话工具](../../src/personal_agent/plugins/core/tools/session_tools.py)向装配的策略取得本次可见性判断函数。普通和动态成员均由[本地激活](../../src/personal_agent/plugins/subagent/subagent_spawn/host.py)检查租约、父子状态、期限和资源。[委派授权](../../src/personal_agent/orchestration/deferred_tool_access.py)用同一父轮及预设在内存筛选。函数不跨清单保存。 | 同一轮 131 个 MCP 工具的枚举不再逐项续租或解码父轮。用真实归档对照工具范围、读取次数及耗时。 |
| C2 授权取自当前事实 | [父轮日志](../../src/personal_agent/plugins/core/session_data/deferred_journal.py)在一个读事务内核对原身份、终态和关闭记录，返回该版轨迹。入口权限由 [DeferredWorkAuthorization](../../src/personal_agent/application/conversation/deferred_authorization.py)检查。无权或已关闭时拒绝。仅有实际输入引用时才解析可读资源。 | 对照已封存父轮的开放、关闭或终态，核对同一主体的不同轮不可替换。 |
| C3 声明不授予执行权 | [循环装配](../../src/personal_agent/plugins/core/agent_loop/plugin.py)保留模型发出前检查，重新投影、准入和网关派发独立取当前授权，复核具体参数及原有角色、工作区和定义约束。恢复从原绑定重新取得服务。 | 检查失效后拒绝、动态角色实发范围和正常工具执行。拒绝不得放行或复用旧授权。 |

按 C2、C1、C3 迁移现有消费者，删除逐项检查点和重复父轮读取。只扩大 SQLite 缓存仍会逐工具续租和查询。跨步骤复用授权会遗漏撤销。整体复审保留每次投影和实际执行的独立检查，拒绝时停止该路径。新增成本限于一次投影内的函数绑定和当前授权，工具筛选仍为线性。

### 本地插件的授权输入

完整清单第一次回放中，131 项 MCP 的授权仅恢复父轮一次，通信插件为 `send_to_agent` 检查父预设时又读取一次。任务板采用相同方式，每个本地工具都能放大开销。两个插件只需要父预设，故由 `ChildToolScope` 同时传递委派来源和已核对的父预设。角色预览、真实激活和取消检查均使用该输入。移除插件为查询父预设而持有的日志服务。Bash 仍单独核对工作区、授权摘要与激活记录。

## 验收边界

复用[原归档](../../.tmp/ms-no-budget-1217/summary-final.json)的阶段输入，父轮读取次数不得随工具数增加。若出现逐项重读、越权或关闭后仍可取得父轮，撤回相应改动并复审。

按 [MS-Eval](../../evals/MS-Eval/README.md#移除预算插件复测)的原题、镜像和模型配置运行 `canvas-grade-summary` 和 `canvas-ta-workload-excel-email` 各一次，`--agent personal --no-budget --jobs 4`，每题观察 1,800 秒，沿用子激活限制。模型自行决定委派方式。记录实际触发、工具清单、子会话首步至派发耗时、主会话终答和上游原分。首步超过 60 秒时复查重复读取。未触发的路径单列，任务分数不替代 C1 至 C3。保留中断，不因零分或未触发重采。独立采样仅验证接入，性能机制以同输入回放和调用边界判定。

## 阶段验证

[源码差异](../../.tmp/child-tools-1217/target.patch)相对本次开始时的工作树。回放读取归档副本，按原题镜像重建目录，核对 131 个工具的原始定义，经过 `AgentRuntime`、子会话驱动和 `SessionTools.capabilities`。用 Python 监控接口按父轮 ID 统计 `decode_revision` 返回次数。检查点只回放父轮、入口策略和资源读取，不模拟已失效的 PostgreSQL 租约、子会话状态及绝对截止时间。计时不含环境启动、模型调用和工具执行。

| 阶段输入 | 每次清单恢复父轮 | 单次筛选耗时 | 可见 MCP 工具与原实发清单对照 |
| --- | ---: | --- | --- |
| [普通成员，改动前](../../.tmp/child-tools-1217/before-projection.json) | 681 次 | 288.38 秒 | 131 项一致 |
| [普通成员，最终实现](../../.tmp/child-tools-1217/projection.json) | 1 次 | 1.11、1.10、1.10 秒 | 131 项一致 |
| [动态成员，最终实现](../../.tmp/child-tools-1217/dynamic-projection.json) | 1 次 | 0.18、0.18、0.41 秒 | 2 项一致 |

普通成员使用同一份第 511 版父轮和 `child_76fc` 的输入。单看 131 项 MCP 所需的[旧读取序列](../../.tmp/child-tools-1217/before.json)，每项 5 次，共 655 次。完整筛选还会检查最终未暴露的本地工具。首版合并检查点后[仍有 2 次读取](../../.tmp/child-tools-1217/first-projection.json)，第二次来自通信插件。改为传递已核验的预设后，只剩一次。每项仍须按角色、工具定义和执行范围筛选。

动态成员取自定向运行时的[阶段副本](../../.tmp/child-tools-1217/dynamic/canvas-grade-summary/checksums.sha256)，恢复原始选角参数和工具范围。两组分别解码原首步的 5 个和 1 个工具调用，取各组第一项检查准入和派发前反馈，同时检查模型发送使用的回调。父轮开放时允许，调用 `close_deferred` 后，原调用和重新构建清单均遭拒绝。[会话和轮次错配](../../.tmp/child-tools-1217/after.json)也均被拒绝。以上阶段输入无附件，未覆盖带附件撤销、团队任务板和 Bash 工作区授权，也未重发有副作用的操作。

## 整题验证

[两道原题的结果](../problems/MS-Eval/README.md#子会话清单构建定向验证)对应[首版源码差异](../../.tmp/child-tools-1217/first-target.patch)。动态角色实际执行了 111 次成绩查询和 10 次写文件，未再出现超过 60 秒的子会话首步派发延迟。两次模型响应超时发生在派发之后。清单构建的性能目标已达到，成绩汇总题仍未交付。后续通信和任务板的预设传递调整只纳入阶段回放，未重跑整题。
