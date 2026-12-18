# ADR 0101　主、子驱动按各自预设绑定历史压缩

2026-12-18 接受设计。明确 [ADR 0091](0091-agent-loop-plugin.md) 的驱动装配边界，沿用 [窗口恢复](0073-model-request-recovery.md) 和 [子会话接纳](0100-child-activation.md)。

## 问题与证据

[MS-13](../problems/MS-Eval/README.md#取消子激活累计配额) 的 `canvas-grade-summary` 复测关闭累计预算，预设启用 `history` 和回执裁剪。子轮 `turn_18e9cec31c75207968f899a2` 的前 35 次成功请求均未记录历史压力。第 29 步保留 88 条消息和 134 个工具定义。按上一步实际输入校正，压力已达 828,997，超过 800,000 的触发线。第 36 步仍带 72 条工具回执，估算输入 809,697，低于出站硬限。MiniMax 返回 HTTP 400 和 `context window exceeds limit`。同一归档中子轮 `turn_abb854f92374b55adb1d8e4c` 的第 41 步也被同样拒绝。累计用量与单次窗口分开计量。

旧驱动通过清空主服务隔离子会话，同时丢掉历史工厂。提供方适配器又把主动语态的超窗错误归为普通无效请求。仅调整估算系数无法补上缺失的插件或恢复入口，直接复用主服务则会向子会话暴露主任务权限。

## 参考与决定

核对本地 `evals/agents/deepseek-harness` 对应评测版本 `da0d9842`。[预设](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/bundle/sdk-minimal/cordis.patch.yml#L61)装配计量和压缩，[子成员](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/subagent/subagent/src/manager.ts#L1046)经同一注册表创建或恢复。[循环](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/agent-loop/src/agent.ts#L299)发布步骤事件，[压缩插件](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/compaction/compaction-basic/src/index.ts#L191)根据当前 Agent 的会话处理压力。[错误识别](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/llm/llm/src/error.ts#L115)覆盖主动语态，[请求失败处理](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/compaction/compaction-basic/src/index.ts#L355)要求压缩取得进展才重试。

- H1　[预设贡献](../../src/personal_agent/orchestration/plugin_api.py)单独声明可选的上下文工厂，同一预设拒绝多个提供者。[驱动](../../src/personal_agent/plugins/core/agent_loop/plugin.py)用自身模型调用、用量记录和历史读取绑定新实例。`local` 沿用所选预设，命名子预设自行选择，动态角色只收窄工具并追加角色说明。子驱动继续使用空的主服务。移除旧字段，不增加兼容路径或迁移。
- H2　复用[历史插件](../architecture/hooks.md#模型请求准备与历史压缩)的压力校正、可选裁剪、摘要和原件校验。只在当前会话提交有效缩减，保留工具配对和近期结果。省略历史插件或无固定模型时沿用默认读取。每个启用的驱动多一次本地绑定，达压时可能增加投影、写入或摘要调用。拒绝扩大子会话权限来读取原件。
- H3　[提供方边界](../../src/personal_agent/infra/model_providers/failure.py)识别明确的窗口超限措辞，保留状态码与错误优先级。原步骤未消费响应、可恢复且投影严格缩小时才允许一次替换。普通参数错误、无缩减或替换再次被拒均停止。沿用本地冻结请求和 Journal 约束。

## 验收与撤回

以两个子轮分别在第 29、36 步的首次达压请求和第 36、41 步的拒绝请求为真实阶段输入。前者应在发送前缩减，后者应将原始拒绝归为超窗并给出更小的候选。检查近期回执、工具定义、主子状态隔离和不启用历史插件的路径。若越权、错误重试或无法保持调用配对，撤回对应改动。局部回放只验证请求阶段，工作簿交付仍需完整评测。

## 真实阶段回放

2026-12-18 从仓库根用虚拟环境分别执行 [bindings.py](../../.tmp/ctx-child-1218/bindings.py) 和 [replay.py](../../.tmp/ctx-child-1218/replay.py)。两个脚本在临时副本上运行，原 [MS-13 归档](../../.tmp/child-1218/target/plan.json) 保持不变。前者用原预设插件清单和两个子轮的委派事实，经部署容器和 `Agents.child` 打开驱动。主、子驱动均启用恢复，子压缩器与主驱动分离，绑定自身用量记录方法，未取得主会话的后台委派和技能服务。

后者读取原请求、Journal 修订及服务方错误，按原模型配置重建原生交换并核对请求容量摘要。对拒绝样本重新分类后，在副本中重放失败登记和替换调用登记。下表为[六个独立检查点](../../.tmp/ctx-child-1218/outcomes.json)，压力含上次实测校正，输入估算来自适配器。两者单位均为 token。

| 子轮前缀 | 步骤 | 路径 | 原压力 | 裁剪回执数 | 输入估算变化 | 新压力 |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| `18e9` | 28 | 未达压 | 796,206 | 0 | 615,420 保持 | 796,206 |
| `18e9` | 29 | 请求前裁剪 | 828,997 | 46 | 639,632 → 227,568 | 416,933 |
| `18e9` | 36 | 拒绝后替换 | 1,059,365 | 60 | 809,697 → 270,751 | 520,419 |
| `abb8` | 35 | 未达压 | 795,438 | 0 | 598,336 保持 | 795,438 |
| `abb8` | 36 | 请求前裁剪 | 830,117 | 41 | 623,764 → 264,118 | 470,471 |
| `abb8` | 41 | 拒绝后替换 | 1,031,253 | 51 | 778,758 → 329,028 | 581,523 |

四个缩减请求保留原消息、134 个工具定义、逐项调用配对和最近两步结果。两次替换沿用原步骤和模型绑定，候选不再缩小时无替换。去掉错误中的超窗措辞，仍归为普通参数错误。省略历史贡献时没有恢复处理器。

**验证边界。** 回放固定了原始消息和工具，不执行模型后续动作。另以 `--model` 尝试第 29 步的实发验证，原轮截止时间已过，隔离回放重设 180 秒后服务返回 HTTP 401。未取得缩减后的服务方实测输入或模型输出。四个样本均只需裁剪，未触发摘要。回放阶段未重跑整题。随后[MS-14 单题复测](../problems/MS-Eval/README.md#子会话历史压缩修复后复测)确认两个子会话均记录压力，但未达到裁剪阈值，整题仍超时。对照[修改前快照](../../.tmp/ctx-child-1218/before/src/)共调整 5 个生产文件，增加 27 行、删除 11 行，未增加插件、持久化字段或模型阶段。
