# ADR 0122　子会话的身份、调度与控制

2026-12-19。替换子会话与原父任务的一对一绑定。沿用 [并发与共享预算](0100-child-activation.md) 和 [业务投影](0121-projection-owners.md)。本轮允许破坏性更换内部协议，使用新库，无迁移或旧数据分支。

## 问题与目标

[双仓运行](../../.tmp/projection-owners/current-serial/receipt-audit.json)已完成两次独立委派。原实现将父轮次保存在 ChildSession 内，续发和成员发现均要求完整 ParentTaskBinding 相同。同一用户下一轮的新任务无法找到并继续使用上轮研究员。仅放宽 SQL 条件会把上轮的文件授权、资源和用量归属一起带入新任务。原 application/delegation.py 的 503 行同时实现协议、准入、线程池、外部请求和回送，增加执行方式要求修改调度器。原插件直接注入 PostgreSQL 实现，工具、角色和宿主另行判断成员是否可用。

## 依据与取舍

复核 DeepSeek Harness `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。[运行时](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/subagent/subagent/src/index.ts#L174-L275)登记投影和 Provider，校验启动能力。[管理器](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/subagent/subagent/src/manager.ts#L1382-L1505)按持久身份恢复目标并重新准入。[目录](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/subagent/subagent/src/catalog.ts#L143-L182)归父会话。[标准预设](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/sdk-preset/presets/standard.patch.yml#L89-L105)分开装配创建和控制工具。保留本工程按预设授权、PostgreSQL 租约和确认后停止重投的机制，避免把 DSH 的进程内通知当作可靠队列。

## 决定与验收

| 需求 | 责任与边界 | 预先选定的验证 |
| --- | --- | --- |
| S1 可替换执行 | 部署收集具名 Provider，冻结成员到实现的绑定。运行时统一校验能力并创建激活，调度只负责领取、续期、结算和重投。执行时再次核对预设及提供方。具体数据库在装配层绑定 | 改前快照与改后用相同检索和分层检查。原双仓 Web 中文题面、同一模型配置，各仓只查询一次，工具可见性及角色不串仓，答案含东仓 731、西仓 286 |
| S2 成员与派工 | 创建者记录原会话和原轮次。每次激活单独记录计量、投递与授权的父任务。同一主体和根会话的主 Agent 可重新联系已完成的无文件写授权本地成员。按新任务复核绑定和历史资源，禁止同级成员借此跨任务。中断限定已接纳的激活，永久关闭阻止续发 | 真实双轮任务复用同一成员，检查两次激活的归属和结果。离线核对跨主体、跨会话、关闭、失效绑定、重复派工、故障与恢复 |
| S3 发现和恢复 | 父会话在首次预留及首次接收结果的事务内同时写入插件私有事件。目录和活动投影只作发现与观察，实际可用性由持久 Store 与授权决定。PostgreSQL 先存意图再预留，重启重试未确认意图。目录不得单独授权。没有可选成员且没有待恢复工作时不装配调度器，缺少显式指定的成员或 Provider 时部署失败 | 按真实日志重开投影，检查重复与缺失、观察权限、冷恢复和结果确认。新库不依赖旧记录 |
| S4 目录与服务 | 业务运行时、启动与控制工具、执行 Provider、角色和团队各有插件入口。模型沿用原始工具名、参数和回执。工作区和预算仍由原服务决定 | 检查实际插件部署、声明和目录，移除旧模块及导入。核对架构、链接、Ruff、层级和差异 |

本地 Provider 将激活转换为驱动请求，传递本次预设、预算归属、授权工厂、可选的角色收窄函数及存活检查。核心 agent 和 agent-loop 不读取激活记录或依赖执行插件。成员消息在进入应用层收件箱前生成事件标识，应用层只负责按当前任务定位投递目标。

若身份不一致、旧授权可重用、重复启动或回送漏失，停止对应切换并复审。本次重构覆盖现行本地独立会话及外部单次执行。Fork 要引入父历史继承和可见性规则，递归委派要改变根预算和授权边界，独立模型选择及结构化交付要改变模型契约，均单独评估，不能通过添加空 Provider 或放开子级权限实现。

## 落地与验收

- **S1**　[插件目录和装配关系](../architecture/code-map.md#子智能体插件)与源码一致。[调度器](../../src/personal_agent/plugins/subagent/subagent/scheduler.py)不再按协议分支。具体执行由 [spawn](../../src/personal_agent/plugins/subagent/subagent_spawn/plugin.py) 与 [external](../../src/personal_agent/plugins/subagent/subagent_external/plugin.py) 提供。中断由运行时提供，本次没有对模型增加中断工具。Web 使用真实 MiniMax-M3.1-Flash 和评测仓库工具。[首次双仓回执](../../.tmp/subagent-native/native/receipt-audit.json)覆盖两个预设，12 次模型请求，东仓 A0 返回 731、西仓 A1 返回 286。两次查询各执行一次，工具声明与前一轮同题存档一致。
- **S1 最终复核**　[最终双仓回执](../../.tmp/subagent-native/isolated/receipt-audit.json)记录 13 次模型请求。各预设只创建一个获准成员，实发工具声明和回执归属对照通过，仓库、数量与上次一致。[查询次数断言失败](../../.tmp/subagent-native/isolated-current.log)，东仓查一次，西仓在两次独立模型响应中分别调用 A1 查询，调用标识不同。西仓成员在说明没有其他仓库记录时自行举例提及东仓和南仓，名称检测标为不通过。核对[请求](../../.tmp/subagent-native/isolated/sdk/)未发现东仓数据传入该成员。不能保证单次查询或输出不提及其他仓库，也不能把两次独立模型请求当作一次派工的重复执行。这两项不通过均保留，未增加针对评测题目的拦截规则。
- **S2**　[初次双轮](../../.tmp/subagent-native/resume/activation-audit.json)、[收拢准入后](../../.tmp/subagent-native/final/activation-audit.json)和[驱动解耦后](../../.tmp/subagent-native/driver/activation-audit.json)分别使用独立数据库。三次均创建一个成员，第二轮实发给子模型的请求保留了首轮交互。每组两次激活分别归属两个父轮次，均已确认投递。每组只有两次预留和两次结果事件。
- **S2 限制**　前两组各调用库存工具两次。[最后一次的次数断言失败](../../.tmp/subagent-native/driver-follow.log)。[实发请求](../../.tmp/subagent-native/driver/sdk/)和四个独立工具调用标识表明，除了 A0 和 A1，模型又查了小写 a0 和一个虚构商品号。[评测工具](../../.tmp/subagent-native/p0_stock.py)按仓库返回固定数量，未按商品区分。两轮都给出东仓和工具返回的 731，第二轮指出数据可信度有限。该结果证明同一成员的续发与计量归属，不保证每次只查一次或真实库存准确性。
- **S3**　[离线回放](../../.tmp/subagent-native/offline.py)从真实双轮副本中第二次派工前的第 41 次提交处恢复。首次按当前时钟加载[过期任务](../../.tmp/subagent-native/stage-offline.log)被拒绝。按原任务截止前一秒的策略时钟[重放](../../.tmp/subagent-native/clocked-offline.log)，跨主体、跨会话、失效 Provider 与预设、同级跨任务、同一动作换内容均被拒绝。同一动作同内容返回相同回执。中断后重启可结算，结果入库后缺少投递确认再重启只记一份结果。中断后可新派工，关闭后拒绝续发。[最终回放](../../.tmp/subagent-native/last-offline.log)同样通过，退出码 0，断言结束后出现 PostgreSQL 连接池超时日志。未据此推断连接池在故障下的可靠性。
- **S4**　以本轮改前工作树快照为准，生产源码和层级检查共新增 30 个 Python 文件，修改 15 个，删除 10 个。按行对照增加 2482 行、删除 1572 行，包含目录拆分和格式变化。新增职责包括 Provider 校验、跨轮次授权、会话投影和可恢复中断。分层检查约束核心与应用模块不导入这组插件，运行时不导入具体执行与工具插件。本地证据保存在工作目录。未接入真实外部服务，未进行发布评测。
