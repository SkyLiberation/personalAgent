# ADR 0112　活跃会话的发布、刷新和释放

2026-12-18。更新 [ADR 0104](0104-session-store.md) 的实例管理。替换内部插件和调度接口，无旧数据迁移。保留会话修订、交付检查、队列和模型请求协议。

## 问题与目标

基线为 1701b38d 加[改动前工作树](../../.tmp/sessions-1218/before/personal_agent/)。原来 `SessionStore` 只在 `_WriterScope(local)` 登记当前线程的实例。通过 `rg -n '_WriterScope|SessionStore|AgentRegistry\(' src/personal_agent` 可定位依赖。受信插件拿到活跃 Agent 后无法关联同一次会话进入，不能为一次写入作用域配对分配和释放资源。双仓[历史回放](../../.tmp/sessions-1218/history-base.log)还显示运行时关闭后旧服务能重新开写。原句柄在跨线程、退出和同名重开时已经能拒绝读取，须保留这些行为。

## 决定

本地 DeepSeek Harness 版本 `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。[基础装配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L41)独立加载 SessionStore。[恢复](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L588)先取得数据写权，再由[循环](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L397)安排会话和 Agent 的发布顺序。

| DSH 机制 | 本工程采用和防护 |
| --- | --- |
| [准备、登记和发布](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-store/src/index.ts#L656) | [会话插件](../../src/personal_agent/plugins/core/session_store/store.py)取得后端写权，从同一快照准备尾轮和队首。新进入以主体和会话为键独占登记。当前线程内部嵌套借用同一实例。调度器消费开场快照，业务重新读取仍取得最新提交。 |
| [查找和枚举](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-store/src/index.ts#L777) | 部署内只登记一份活跃实例。查询按认证主体隔离，跨线程只取得不可变的进入身份。Agent 激活时从当前线程取得同一身份。身份不包含可读取历史的端口。独立只读查询不触发会话发布。 |
| [创建失败与释放](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-store/src/index.ts#L702) | 由宿主收集插件的同步生命周期回调。创建期间禁止同名重入，发布完成后才允许驱动。异常中止时移除登记，逆序清理已开始创建的插件，包括抛错者。单个释放异常记录日志，其余继续。部署关闭拒绝旧服务再进入。 |
| [显式刷新](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-store/src/index.ts#L754) | 本工程每次推进都持有短期写锁。最外层正常退出前刷新插件资源，所有刷新均尝试，失败向调用者传播。业务异常时直接清理。会话修订已在各自事务提交，刷新不改变事实或重试执行。 |

[会话数据](0110-session-events.md)继续拥有提交和记录校验，[会话投影](0111-projection-recovery.md)负责变化订阅和检查点。重复一份内存事件日志会产生第二套权限、前缀和恢复规则。仅增加关闭标记无法解决实例发现和插件资源配对。新增代价是部署内短锁、只读身份和生命周期回调。回调在登记锁外同步运行，仍占用后端会话写权。

首次[双扩展装配](../../.tmp/sessions-1218/lifecycle-check.log)在 `east-lead` 预设发生重复服务声明。宿主已按列表收集回调，组合根仍把每个回调单独转发给预设。部署服务的私有类型表同时约束预设声明和宿主导出，避免预设取得写入服务或重复装配回调。保留双扩展原用例重验。

## 验收

使用[双仓实际历史](../../.tmp/projections-1218/web2/)和排队输入。每组在改前和改后分别回放一次，比较续轮、重启、steer 和 inject 的出站请求，历史帧、所有游标位置、生命周期事件与主库摘要。通过真实插件装配检查创建先于 Agent、清理晚于 Agent、重入、主体隔离、跨线程竞争、同名重开、关闭失效、创建和刷新失败。用正式 Web 入口和 MiniMax-M3.1-Flash 验证东仓 A0 为 731、西仓 A1 为 286，按实际调用与回执核对预设隔离、每个调用只执行一次及资源释放。若出现旧身份复用、绕过写权、跨会话读取、请求或恢复行为改变，停止接入并回查最早偏差。


## 验收结果

2026-12-18 在本地工作树执行。证据位于本机 `.tmp/sessions-1218`。以下结论限于开发验证。

| 用例 | 结果 |
| --- | --- |
| [历史续轮](../../.tmp/sessions-1218/history-post.log)、[排队重启](../../.tmp/sessions-1218/sessions-post.log)和[补充输入](../../.tmp/sessions-1218/inbox-post.log) | 6 份出站请求与改前逐字节相同。两个会话各领取一次 steer 和 inject。关闭后旧服务从可进入变为拒绝。离线请求在本地端点返回 HTTP 400，验证请求内容与异常清理。 |
| [观察回放](../../.tmp/sessions-1218/replay-post.log) | 同一库的 2 个全量结果、70 个游标位置、54 条生命周期事件摘要与基线相同。主库摘要不变。 |
| [两组宿主回调](../../.tmp/sessions-1218/watch.py)及[故障回放](../../.tmp/sessions-1218/lifecycle-post.log) | 确认创建期间同名重入失败，重复打开和跨线程写入被拒绝。跨线程可取同一身份，其他主体不可见。分别让第二个创建、第一个刷新、第二个释放抛错，其余应执行的回调均按序完成，登记表清空，同名重开使用新身份。 |
| [Agent 与会话配对](../../.tmp/sessions-1218/paired-post.log) | 东、西仓两次激活中，Agent 创建和退出时均能取得原会话身份，驱动退出后再释放会话。 |
| [真实 Web 答复](../../.tmp/sessions-1218/web/checked.json)、[回执](../../.tmp/sessions-1218/web/receipt-audit.json)和[生命周期](../../.tmp/sessions-1218/web/lifecycle.log) | 临时宿主插件只记录回调。东仓 731、西仓 286，各一次库存查询。两主两子 4 个会话各发布和释放一次，两个扩展共 24 次回调。12 次 MiniMax 请求，4 个角色的系统消息、工具定义与[前次验证](0111-projection-recovery.md)一致。 |

[源码差异](../../.tmp/sessions-1218/production.patch)涉及 8 个 Python 文件，增加 201 行、删除 56 行。移除线程本地登记。用同一部署内的实例表处理查询、线程归属和清理。调度器直接消费开场快照，`AgentRegistry` 增加一个指向会话服务的依赖。直接发起的轮次也会在最外层读取开场快照。没有吞吐量收益主张。

从仓库根使用虚拟环境运行[对照脚本](../../.tmp/sessions-1218/compare.py)、`scripts/check_layers.py`、`-m ruff check --select F401,F811,F821 src scripts`、`scripts/check_dev_spec.py` 及 `git diff --check`。未执行公开数据集发布验证。跨进程写权仍由原后端提供，此次覆盖同部署跨线程竞争。
