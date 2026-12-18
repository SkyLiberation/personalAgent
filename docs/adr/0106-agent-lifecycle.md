# ADR 0106　Agent 工厂与激活生命周期

2026-12-18。工厂、激活身份和通知退出顺序已由 [ADR 0114](0114-agent-identity.md) 更新。调整 [ADR 0090](0090-agent-plugin.md) 的 A1 至 A3 和 [ADR 0091](0091-agent-loop-plugin.md) 的工厂装配。内部破坏式替换。保留现有模型请求、工具授权、用户入口、事件顺序、会话格式和恢复语义。

## 问题与验收范围

在 1701b38d 加[改前工作树](../../.tmp/agent-1218/before/personal_agent/)的源码根执行以下检索。主驱动由循环批量创建并发布，子驱动由 Agent 插件单独获取。事件订阅经会话服务回查扩展，每个主预设各注册一次。轮次循环还承担激活入口。三处共同决定一个驱动何时可见，何时退出。

```powershell
rg -n 'AgentRoles|roles.roots|AgentFactory|bind_hooks|agents.active' orchestration/agent_loop.py
rg -n 'agent_events|AgentEvents' application/conversation/service.py
rg -n 'agent_events.drive|def _advance' application/conversation/turn_loop.py
```

## 参考与决定

核对本地 DeepSeek Harness 提交 `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。[基础配置](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L83)先安装 agent，再安装 agent-loop。以下三项使用[本地验证目录](../../.tmp/agent-1218/)中的独立快照和相同用例。

| 责任 | DSH 的机制 | 本工程的决定和反例 |
| --- | --- | --- |
| A1 创建与恢复 | [唯一工厂](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent/src/index.ts#L422)由[循环注册](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L193)，[子会话](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/subagent/subagent/src/manager.ts#L1062)也经过该入口 | [Agents](../../src/personal_agent/plugins/core/agent/plugin.py)接收一个构造函数，持有主预设和每次子激活的资源。主预设全部就绪再发布，失败逆序释放。关闭后拒绝取用。主服务按预设共享，恢复用原快照验证绑定，成员沿用委派校验和租约。 |
| A2 激活 | [登记、通知与释放](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent/src/index.ts#L516)按实例配对，[发起方](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent/src/index.ts#L359)限于执行上下文 | 在会话入口与循环之间绑定一次激活。Agent 负责发起方、状态、退出和流式回调有效性。按主体、会话和轮次隔离。已发创建通知的实例即使初始化失败也须发释放通知。等待后重入取得新句柄。 |
| A3 观察和扩展 | [循环取得作用域](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L409)后再发布创建事件 | 主驱动共享一次部署级观察订阅，每个子激活单独隔离。同步扩展仍随各驱动绑定，以免共享请求准备和提交游标。保留 Web 主体校验。用双主预设验证单次、顺序、跨主体不可见和退出清理。 |

同一主预设服务可处理多个主体，不能用服务对象代替活跃 Agent 身份。沿用 [SessionStore](0104-session-store.md) 的写锁和 [SessionData](0103-session-data.md) 的修订，避免另建会话缓存或重复开放基于裸数据的创建入口。仅移动注册函数会留下两个创建入口和逐个订阅的依赖。增加的驱动契约须能同时删除这些依赖和会话服务的扩展字段。

## 验证计划

- 比较上述检索、分层门禁、入口和调用方。用真实双仓轨迹回放重启、历史续轮、steer 与 inject 以及本地委派。对照完整出站请求、模板版本、可见事件和退出后的句柄。接收端按计划返回 HTTP 400 以检查异常退出。
- 对真实预设装配和排队输入检查启动回滚、激活失败、清理顺序与过期发起方。任何错误不得遗留可用工厂、活跃句柄或多余请求。
- 同一 Web 入口用 MiniMax-M3.1-Flash 验证东仓 731、西仓 286、工具与成员隔离、回执配对、关闭。保留原单次查询断言并单独报告。若改变了绑定、权限、实际请求或事件顺序，先查最早偏差，无法保持则撤回对应改动。

## 实施与验证

[循环插件](../../src/personal_agent/plugins/core/agent_loop/plugin.py)只提交一个驱动构造函数。[Agent 插件](../../src/personal_agent/plugins/core/agent/plugin.py)在构造前独占注册位置，统一安装驱动扩展，退出时先撤销发布再逆序解绑。由部署宿主先停工作线程，再销毁容器。主预设的服务寿命仍为整个部署，本地子驱动的寿命为一次委派激活。

[AgentLifecycle](../../src/personal_agent/plugins/core/agent/lifecycle.py)将轮次推进函数绑定到[活跃登记](../../src/personal_agent/plugins/core/agent/registry.py)，使用同一激活身份校验流式通知。[AgentEvents](../../src/personal_agent/plugins/core/agent/events.py)保留每个驱动的同步扩展。即时观察者只需注册一次，同步决策扩展仍逐个绑定。会话服务只持有绑定后的轮次入口。

- **依赖。** 上述三条检索命中行数从 7、3、2 分别降至 0。[生产改动](../../.tmp/agent-1218/production.patch)涉及 8 个文件，新增 181 行、删除 146 行。增加一份发布状态、一个驱动契约和独立的激活模块。构造和释放只查工厂与 Agent 插件，跟踪单次激活只查生命周期和登记表。删除会话扩展字段、旧工厂结构、预设装配器中的绑定方法和循环内的激活包装。
- **装配故障。** [真实预设故障回放](../../.tmp/agent-1218/failures.py)让第二个主预设重复绑定同一扩展。改前和目标都拒绝装配，工厂不可取用，所有订阅释放。目标另验证重复注册工厂被拒绝。两个主预设分别在激活中断，均逆序释放已进入的资源，未发送模型请求，原激活上下文失效。[改前](../../.tmp/agent-1218/failure-old.log) · [目标](../../.tmp/agent-1218/failure-new.log)
- **离线对照。** [比对脚本](../../.tmp/agent-1218/compare.py)核对 [重启](../../.tmp/agent-1218/sessions.py)、[续轮](../../.tmp/agent-1218/history.py)、[补充和注入](../../.tmp/agent-1218/inbox.py)、[委派](../../.tmp/agent-1218/isolation.py) 共 10 份请求，改前后字节完全相同。按轮次核对含历史副本的 22 份请求版本。重启、补充和激活异常的 6 段通知顺序均一致。跨主体监听无事件，写锁竞争与关闭后取用均被拒绝。
- **Web 委派。** [正式 Web 入口](../../.tmp/agent-1218/current.py)收到两条自然语言请求。四个预设的清单与改前一致。两个主驱动各调用模型 4 次，两个子驱动各 2 次，12 份请求的首条系统消息与工具声明均与改前对应角色相同。[严格检查](../../.tmp/agent-1218/audit.py)和[回执审计](../../.tmp/agent-1218/web/receipt-audit.json)均通过。用户分别收到东仓 731、西仓 286，查询各一次，工具回执与模型调用配对，部署资源逆序关闭。独立模型运行的查询次数不能证明成本改善。
- **同轮重入。** [阻止与恢复回放](../../.tmp/agent-1218/resume.py)最初预期宿主传播阻止异常。[推进器](../../src/personal_agent/plugins/core/agent_loop/host/drive.py)在队首入口已将其转换为 `False`。校正回放的入口断言后，改前与目标均先收到 `blocked` 和释放通知。撤下守卫后两例均沿原轮次重新激活，标识更新，旧上下文无法取得新发起方，另两份出站请求与改前及未阻止的基线均一致。[目标记录](../../.tmp/agent-1218/blocked-new.log)

仓库虚拟环境执行 `scripts/check_layers.py`、`ruff check --select F401,F811,F821 src scripts`、`scripts/check_dev_spec.py` 和 `git diff --check`。开发工作树验证未覆盖正式发布评测。
