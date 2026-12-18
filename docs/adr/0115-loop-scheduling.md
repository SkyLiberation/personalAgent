# ADR 0115　统一会话驱动与步骤准入

2026-12-18。更新 [ADR 0107](0107-agent-loop.md) 的唤醒、控制输入和步骤准入实现。内部契约直接替换。保留原有对外输入、模型请求、工具权限、会话格式和物理写锁。无需数据迁移。

## 问题与证据

在 1701b38d 加[改前工作树](../../.tmp/loops-1218/before/personal_agent/)的编排目录执行 `rg -n 'ThreadPoolExecutor|drive.advance|agent_loop.wake|_goal_commands|self._plans' deferred_host.py goal_host.py loop_host.py runtime.py`。普通恢复和 Goal 独立提交同一会话的任务。两边各自去重，直到进入 SessionStore 才互斥。控制输入提交之后的唤醒分散在宿主。轮内已保存的答复和本步新答复分别检查策略并提交。

[争用回放](../../.tmp/loops-1218/race-base.log)使用真实 Goal 命令及双仓 Web 轨迹的后续输入。在首个请求的接收端暂停返回，重复提交相同请求标识五次，等待 1.2 秒。首个请求仍在执行时观测到 11 次会话推进调用，其中另一个线程触发 10 次写锁冲突。最终回执为 `bound`。未发现重复业务提交，问题在调度层。单纯缩短扫描频率或增加重试不会消除第二个派发入口。

## 参考与设计

核对本地 DeepSeek Harness 提交 `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。

| 源码机制 | 本工程的落点和取舍 |
| --- | --- |
| [输入的目标和唤醒](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L168)、[队列领取和恢复](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/inbox.ts#L164) | `LoopInbox` 负责 Web 输入、停止、交互响应、手动恢复和 Goal 命令的路由与唤醒。提交成功后通知，静默注入不唤醒。授权仍由部署入口提供，交互和输入服务校验并写入事实。沿用已提交的领取回执和模型原件，调度器不保存消息。 |
| [单一驱动、唤醒与退出](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L232)、[工厂关闭](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L49) | `LoopScheduler` 在本部署内以认证主体和会话为键。一个键最多有一次后台推进，运行中收到的唤醒合并为一次重新检查。候选来自持久队列和到期恢复，当前目标状态由 Goal 服务提供。停止派发后等待在途驱动退出，再释放工厂。手动调用和跨进程竞争仍由 SessionStore 写锁拒绝。 |
| [Goal 通过 Agent 请求下一轮](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/goal/goal-round-driver/src/index.ts#L190) | 移除 Goal 独立线程池。已激活的 Goal 与其他输入进入同一个会话仲裁器。先处理原轮等待、队首和可领取结果，再复核权限并尝试自动轮。保留目标版本与轮次校验，暂停和重启不自动激活。沿用普通会话的两个并发位置，Goal 也计入上限，多个长任务可能增加排队时间。保留到期扫描，避免依赖进程内信号恢复。 |
| [步前判断和终答复查](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L286) | `TurnLoop` 在同一步前入口区分停止、恢复已提交的答复候选、推进模型。已登记请求不重复领取补充或重新提议。恢复候选和新答复共用提交前的策略检查，提交事务仍复核来信。模型和工具事实沿原有服务读取与结算。 |

## 验收

- 同一输入回放要求在途期间只有一次后台推进、无内部写锁冲突。退出后队首只绑定一次，保留两份请求，比较时只排除新分配的 Goal 标识。单独检查真实会话写锁在外部占用时仍拒绝，释放后能继续。关闭后不能重新启动旧调度器。
- 对照改前的重启、续轮、规划与注入、补充、重试、窗口拒绝、守卫后恢复、本地委派和 Goal 请求，比较实际出站正文、版本及适用的可见通知。受控失败只验证所经边界。
- 真实 Web 入口用 MiniMax-M3.1-Flash 和验证库存插件执行东仓 A0、西仓 A1，要求用户收到 731 和 286。核对委派、回执、预设隔离和释放，另计单次查询。发生重复发送、输入丢失、越权或请求漂移时，定位最早责任并撤回不符合条件的机制。

## 验证结果

以下证据保存在本地工作区。相对本轮开始时的工作树，[生产代码差异](../../.tmp/loops-1218/production.patch)覆盖 10 个文件，增加 311 行、删除 296 行。会话后台派发从两个线程池收敛到一个，保留两个执行位置。

- [同会话争用](../../.tmp/loops-1218/race-final.log)中，在途推进调用从 11 次降到 1 次，写锁冲突从 10 次降到 0 次。五次同标识提交只绑定一次，首轮和后续各发出一次请求。[外部写锁](../../.tmp/loops-1218/external-final.log)仍阻止派发，占锁期间暂停 Goal 后没有发出请求，重新激活并释放写锁后发出一次。关闭后没有残留调度线程，旧调度器拒绝启动。
- [离线对照](../../.tmp/loops-1218/compare.py)按场景去重计 10 组。20 份请求逐字节相同，另 3 份仅归一化新分配的 Goal 标识后相同。33 条请求版本记录和 8 组生命周期通知一致。补充关停清理后复跑争用、外部写锁、Goal 和委派隔离。接收端主动返回的 HTTP 400 用于结束受控请求，不评价模型答案。
- [真实 Web 回执](../../.tmp/loops-1218/web/receipt-audit.json)中，中文任务通过 2/2，东仓 A0 为 731，西仓 A1 为 286。每仓查询一次，委派和工具回执可对应到实际调用，[资源按序释放](../../.tmp/loops-1218/web/probe.log)。12 次模型请求的系统消息和工具定义与改前 4 个对应角色一致。该验证未覆盖高负载排队延迟或所有交互控制分支，也不作为公开数据集发布结论。
