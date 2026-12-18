# ADR 0114　按会话登记 Agent，按激活投递事件

2026-12-18。更新 [ADR 0106](0106-agent-lifecycle.md) 的 A1 至 A3。直接替换内部工厂、活跃查询和事件协议。持久会话、模型输入、委派租约、用户入口与工具授权保持原义，不迁移旧数据。

## 问题与判据

在 1701b38d 加[本轮开始的工作树](../../.tmp/agents-1218/before/personal_agent/)中运行 `rg -n 'active|visible|observe|current_initiator' orchestration/agent_plugin.py orchestration/runtime.py application/conversation/agent_registry.py`。活跃表按轮次登记。除首尾通知外，Agent 事件只带轮次。Web 观察者按轮次回查活跃表。只改为先注销会丢失释放通知，同一轮恢复时再按轮次查询也无法证明是原激活。

[两份真实排队输入的重启回放](../../.tmp/agents-1218/sessions-base.log)中，释放回调均记录 `agent/disposed True True`，此时还能查询活跃实例和发起方。这个证据限定到通知期的身份语义，未观察到越权工具调用。目标是在保留通知配对的同时撤销旧身份，所有同步清理仍能在原激活内运行。

## 参考与决定

核对本地 DeepSeek Harness 提交 `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。

| DSH 实现 | personalAgent 的责任和防护 |
| --- | --- |
| [工厂注册和创建](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent/src/index.ts#L422)与[循环装配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L193) | [Agents](../../src/personal_agent/plugins/core/agent/plugin.py)独占工厂和本次发布的活跃表。主预设与本地子激活通过同一个带类型的装配入口创建并安装扩展。主预设全部成功后发布，退出撤回，部分失败逆序回滚。沿用预设共享主驱动、按激活创建子驱动的资源寿命。已有写入会话交给循环恢复，避免二次获取会话。 |
| [按会话登记与精确释放](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent/src/index.ts#L516) | 主体和会话共同确定唯一活跃位置。只在当前写入者持有会话时登记，绑定真实会话引用、轮次、预设、来源和激活标识。会话服务根据是否已有轮次记录区分新建与恢复。句柄没有数据读写能力。等待后重入分配新身份。 |
| [发起方作用域](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent/src/index.ts#L359)与[事件主体](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent/src/dispatch.ts#L42) | 每条 Agent 事件以同一个不可变句柄为来源，同步步骤校验发起方，流式通知和工具目录按精确实例校验。注销后保留原句柄发送释放通知。Web 入口保留授权检查，Agent 插件负责两类通知的主体、平台和会话筛选。能力事件保留已有执行作用域。工具权限与跨线程委派仍使用显式绑定。 |

按会话登记不改变持久化事实的归属。继续使用已有的轮次投影和 SessionStore 写锁。增加一份共享身份契约，删除事件单独传入的作用域和宿主推断 Agent 归属的路径。没有额外会话缓存、后台任务或裸数据创建入口。

## 验收

1. 同一双仓阶段输入回放重启、历史续轮、补充、规划与注入、重试、阻止后恢复和本地委派。比较请求字节、版本和通知顺序。强制请求失败只检查实际经过的阶段。
2. 核对工厂重复注册、第二个主预设装配失败和激活中断。已进入的扩展须逆序退出，未发布工厂不可用，未授权观察者没有事件。释放通知仍带原句柄，活跃查询和发起方均已失效，旧上下文不能取得新身份。
3. Web 入口使用 MiniMax-M3.1-Flash 查询东仓 A0 和西仓 A1。核对 731 和 286、预设、主子工具、调用回执及关闭顺序。单次查询单独核对。若出现多余请求、事件缺失、身份串用或授权变化，停止采用并撤回对应改动。

## 验证结果

- **改动范围。** 相对本轮改前快照，[生产差异](../../.tmp/agents-1218/production.patch)涉及 8 个 Python 文件，增加 243 行，删除 145 行。净增的 98 行主要用于身份契约、精确注销和事件归属检查。循环装配不再导入激活实现，宿主不再持有能力订阅表或回查 Agent 可见性。[分层检查](../../scripts/check_layers.py)约束以上依赖。
- **释放顺序。** 重启、补充、规划与注入三组共六次激活，[改前](../../.tmp/agents-1218/sessions-base.log)释放通知仍能取得活跃实例与发起方，[改后](../../.tmp/agents-1218/sessions-post.log)两者均为空。该次所有 Agent 通知引用同一个句柄，跨主体观察者未收到通知。[阻止后重入](../../.tmp/agents-1218/resume-post.log)两次保留原轮次、分配新激活，旧上下文无法取得新发起方。[重试恢复](../../.tmp/agents-1218/retry-post.log)区分新建与恢复，原请求保持一致。
- **失败与隔离。** [装配和激活中断](../../.tmp/agents-1218/failures-post.log)拒绝重复工厂和第二个主预设的重复扩展。两例同步激活失败均清理已进入资源，配对通知且没有发送模型请求。[本地成员回放](../../.tmp/agents-1218/isolation-post.log)中，主驱动的临时提示未进入子请求。
- **离线对照。** [八组回放](../../.tmp/agents-1218/compare.py)包含两例激活失败。18 份出站请求逐字节一致，按轮次比对的 28 份持久请求版本均一致，含 12 份复用历史。五组共 10 段通知顺序相同。受控的模型拒绝和限流用于检查退出与重试。
- **真实 Web 委派。** [正式入口](../../.tmp/agents-1218/current.py)执行两例，用户分别收到东仓 731、西仓 286。[回执核对](../../.tmp/agents-1218/web/receipt-audit.json)确认两位成员各查一次，四个预设清单保持一致，12 份模型请求的首条系统消息与工具声明均和改前对应角色一致。[部署资源](../../.tmp/agents-1218/web/probe.log)逆序关闭。该结果不证明成本改善。

从仓库根使用 `.venv` 执行 `scripts/check_layers.py`、`ruff check --select F401,F811,F821 src scripts`、`scripts/check_dev_spec.py` 和 `git diff --check`，均通过。归档位于本地忽略目录。开发验证限于所选中文用例和部署，未执行正式发布的公开数据集评测。
