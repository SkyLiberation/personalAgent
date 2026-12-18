# ADR 0107　循环插件统一管理唤醒和步骤准备

2026-12-18。现行调度和步骤入口见 [ADR 0115](0115-loop-scheduling.md)。调整 [ADR 0091](0091-agent-loop-plugin.md) 的 L3、L4。保留 [Agent 的工厂与生命周期](0106-agent-lifecycle.md)、[会话写锁和仲裁顺序](0104-session-store.md)、请求正文、工具授权、持久化格式和外部接口。内部契约直接替换。

## 问题与基线

在 1701b38d 加[改前工作树](../../.tmp/loop-1218/before/personal_agent/)的源码根执行以下命令。部署入口直接管理两个调度器并决定何时唤醒。同步事件服务持有资源与轮次策略。模型解码器还负责领取注入、构造请求、恢复冻结原件和窗口替换。要追踪一次输入在哪个步骤生效，需要跨越这三个边界。

```powershell
rg -n 'DeferredHost|_deferred_host|_goal_host|_session_drive|_wake_session|_advance_deferred_session' orchestration/runtime.py
rg -n 'ResourcePolicy|TurnPolicy|_resources|self.policy|before_claim' application/conversation/agent_events.py
rg -n 'pending_context|begin_step|restore_request|build_decision_request|OverflowRecovery|RequestPreparation' application/conversation/model_decision.py
```

## 参考与设计

本地 DeepSeek Harness 提交 `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。[基础装配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L554)启用驱动，[注册点](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L220)向 Agent 提供工厂。

| 责任 | DSH 的机制 | 本工程的采用与约束 |
| --- | --- | --- |
| L1 输入与唤醒 | [三种输入](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L168)分开选择目标与唤醒，[驱动](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L232)处理重复唤醒和退出 | 循环插件发布 `AgentLoop`，统一持有收件箱、会话仲裁、后台与 Goal 唤醒。宿主提供授权和可选工作来源。Goal 命令只通知循环唤醒目标会话，宿主不访问调度器。followup、steer 入队后唤醒，inject 保持静默。退出时先停止调度，再释放工厂。 |
| L2 步骤准入 | [步前领取](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L286)、[中断恢复](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/inbox.ts#L169)与[终答前复查](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L378)由驱动协调 | `TurnLoop` 决定何时检查资源、轮次状态和同步守卫。事件服务只分发扩展。沿用已提交的输入绑定，已领取的 steer 随轮次恢复。已付费响应、未完成模型请求和待交付终答沿原顺序处理。 |
| L3 请求准备 | [模型选择与准备](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L595)固定本步选择，[步骤](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L423)控制首发和重试时的输入 | 独立步骤准备器把请求、历史、用量和派发所需绑定一次交给模型调用。新步骤读取可用输入，恢复只使用原件，窗口替换保留原工具和模型绑定。原件与重试时间仍分别由会话数据和模型插件负责。 |

同一输入已经有持久回执，写入与消费按会话修订校验。再建内存队列或把已绑定输入退回队首会产生重复领取。只包装宿主对象仍会保留外部调度决策。新增边界须同时移除旧调度路径、事件服务中的策略和解码器中的准备逻辑。

## 验收

以[双仓真实轨迹](../../.tmp/agent-1218/web/sdk/)和已归档真实输入回放重启、历史续轮、补充与注入、规划、守卫中断、本地委派和限流后恢复。接收端按计划截获出站请求。比较请求字节、持久版本、可见事件，验证只领取一次、恢复不混入迟到信息、子激活隔离和资源退出。用[已有 Goal 请求](../../.tmp/goal-composition-20261206/on/sdk/)复核命令提交后可自动进入模型派发，比较首份请求时单列每次分配的目标标识。真实 Web 入口用 MiniMax-M3.1-Flash 核对东仓 731、西仓 286、成员选择与调用配对，单独核对每仓一次查询。检查分层、导入、文档与差异。若请求、调度或恢复语义出现差异，先定位最早责任，无法保持则撤回对应改动。

## 结果与范围

改前、改后执行上述三条命令，命中行分别从 27、9、9 降到 0、0、0。[生产差异](../../.tmp/loop-1218/production.patch)涉及 12 个文件，新增 381 行、删除 283 行。净增 98 行，主要用于明确调度生命周期和封装每次派发所需的绑定。[分层检查](../../scripts/check_layers.py)约束部署入口、事件服务、请求准备和模型派发之间的依赖。

| 检查 | 结果 |
| --- | --- |
| [离线对照](../../.tmp/loop-1218/compare.py) | 8 组的 20 对请求逐字节一致。30 份请求记录的版本分布一致，含复用的历史记录。另比对了 4 组共 8 条事件序列。两次限流后恢复都沿用原请求，未重复运行步前和请求扩展。两次超窗时均无可压缩历史，未重复发送。未覆盖超窗后成功替换历史。 |
| [Goal 唤醒](../../.tmp/loop-1218/goal.py) | 单独重放 1 条真实命令，改前、改后都在提交后自动发出请求。仅目标标识不同。接收端按计划返回 400，验证截至首次发送。 |
| [真实 Web 委派](../../.tmp/loop-1218/web/receipt-audit.json) | 2 个会话分别返回东仓 731、西仓 286，各查询一次。4 个角色的 13 份请求均保持各自系统提示和工具声明，成员调用与回执配对。东仓在启动成员前多一次 `wait_agent` 超时，随后启动并取得结果。上一轮共 12 份请求，无法据此判断成本或延迟收益。 |

在仓库根复核已有记录。Web 验证后将守卫中断交回主循环，并收起 Goal 调度器的直接访问。分别复跑守卫恢复、重启和 Goal 唤醒。此次验证用于内部重构，未执行正式发布评测。

```powershell
.\.venv\Scripts\python.exe .tmp/loop-1218/audit.py web
.\.venv\Scripts\python.exe .tmp/loop-1218/receipts.py web
.\.venv\Scripts\python.exe .tmp/loop-1218/compare.py
.\.venv\Scripts\python.exe scripts/check_layers.py
.\.venv\Scripts\python.exe -m ruff check --select F401,F811,F821 src scripts
.\.venv\Scripts\python.exe scripts/check_dev_spec.py
git -c core.safecrlf=false diff --check
```

## 2026-12-18 团队来信与待提交答复

[投影验收](0111-projection-recovery.md)首次[双仓运行](../../.tmp/projections-1218/web/)中，西仓子轮次 `turn_37cf59d7a12a08b3468cbe5a` 的[第二次请求](../../.tmp/projections-1218/web/sdk/604cea46723743aea1078263ada0aa87.http.request.json)按系统、用户、助手调用、工具结果四条消息发出。工具回执含西仓和 286。负责人追发的交接仍为 `queued`，没有进入该冻结请求。修订 21 已保存答复候选，提交事务因未读来信拒绝交付。循环反复恢复同一候选，直到修订 7961 仍未登记新请求。首轮东仓已答复，西仓主轮次等待超时，进程未正常退出。此路径消费输入队列和轮次修订，子会话不进入 Web 投影。

参照上文 L2 的终答前复查，由 [FinalDelivery](../../src/personal_agent/application/conversation/final_delivery.py)区分已保存候选和可恢复交付的候选。恢复普通答复前通过 [SessionInputs](../../src/personal_agent/plugins/core/session_data/operations.py)复用终答事务的团队来信判据。存在未读来信时走原有新步骤，保留已付费响应和原始回执，仅在登记步骤时领取消息。最终写入仍复查，遇竞态返回循环，无需再写空修订。普通插件注入、限制结果和已绑定来信维持原规则。

在首轮数据库副本重开原候选，核对西仓须进入新步骤且消息仍待领取，东仓无来信时可恢复原候选。按原配置和判据再跑一次双仓 Web，核对用户可见答案、各一次查询和预设隔离。若同一阻塞重现，停止该路径并复审。


[原库回放](../../.tmp/projections-1218/inbound-final.log)使用修正后的正式装配，读取两个子轮次的修订 21。东仓没有待处理消息，原候选可恢复。西仓在修订 21 和 7961 都保留同一条未读来信，原候选不可恢复交付，主库摘要不变。[重验](../../.tmp/projections-1218/web2/checked.json)双仓答复均正确，均未重现追发消息的时序。该分支只验证到真实历史输入上的候选选择，未证明竞态后的完整模型交互。
