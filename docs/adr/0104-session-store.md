# ADR 0104　活跃会话与循环调度分离

2026-12-18。活跃登记和发布由 [ADR 0112](0112-session-lifecycle.md) 更新。调整 [ADR 0099](0099-session-services.md) 的活跃会话职责，沿用 [ADR 0103](0103-session-data.md) 的存储契约。替换内部接口，不保留旧实现，不改变外部协议、持久化格式、模型输入或恢复优先级。

## 问题与取舍

基线是 1701b38d 加[本次改动前的工作树](../../.tmp/store-1218/before/personal_agent/)。在 `src/personal_agent` 内执行 `rg -n 'host_services=.*SessionDrive|\*tail.messages' orchestration application/conversation`。会话插件注册了依赖 Agent、收件箱、Goal 和交互处理的调度器。普通续轮与后台结果轮分别拼接已交付历史。Session 对象持有读取器，作用域退出后仍能读，重新进入同名会话时没有区分两次进入的凭据。单独改装配位置会留下两份历史规则和过期对象。改前运行 `history.py history-old`，两仓的跨线程、异常退出后、同名重开后读取共 6 次均成功。约束只针对活跃句柄，未观察到线上数据泄漏。

## 采用依据

核对本地 DeepSeek Harness 的 `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。[基础配置](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L41)独立加载会话服务。[循环](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L397)在 Agent 发布前登记会话，恢复时[先打开数据再准备会话](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/index.ts#L588)。[SessionStore](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-store/src/index.ts#L656)按实例登记和移除，已脱离的对象不能作为后续同名实例使用。[消息派生](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-store/src/index.ts#L573)消费已提交记录。

personalAgent 已用数据库冻结前驱，用独立投影发布已提交变更。继续使用这两条路径，避免复制整份内存日志。同步写锁与线程绑定，登记范围限定到当前线程、认证主体和会话。跨线程读者使用独立的只读端口，跨进程排他由存储后端保证。现有 Agent 激活与观察服务继续负责通知，无额外的全局事件总线。

## 决定与验收

| 项目 | 决定与防护 | 验收 |
| --- | --- | --- |
| S1 生命周期 | 会话插件只装配 SessionStore。打开写入作用域后登记当前实例，最外层退出必定释放。同线程嵌套共享实例。退出、跨线程或同名重开后拒绝旧对象。 | 用真实双仓输入与运行中的 Runtime 核对嵌套、异常释放、跨线程读取与写入冲突。独立历史读取仍可用。 |
| S2 历史 | 活跃会话统一从同主体的尾轮与交付视图派生消息。用户、Goal 与后台回执复用这一规则。保留原有调用方的阻挡、等待、授权和交付校验。 | 对照真实双仓历史副本的下一轮请求。检查只包含本仓历史和已交付答复。 |
| S3 调度 | agent-loop 负责就绪工作仲裁，复用会话作用域，保持预设检查、未结束轮次、队首输入、后台结果和 Goal 的原有顺序。 | 重启后的排队请求与改前逐字节相同，观察快照、游标和事件摘要相同。真实 Web 委派核验东仓 731、西仓 286、工具隔离与退出清理。 |

改前及目标回放在[独立目录](../../.tmp/store-1218/)执行。离线请求在本地返回 HTTP 400，只检查实际请求和失败释放。若历史、权限、领取次序或事务发生偏差，定位最早责任并撤回不能保持语义的拆分。补充同一批真实排队输入的 steer 和 inject 回放。确认首步各领取一次，观察者借用的活跃句柄随外层释放，另一会话不能按轮次 ID 读到本轮。另运行分层、Ruff、文档与差异检查。

## Web 核验边界

首组西仓执行了两次库存查询，单次调用判据失败。核对原始响应、工具审计和下步实发历史，分别统计答案正确、每仓一次查询和每个模型调用标识只执行一次。首组分数保留。按同配置、同问题和同一脚本补一组独立样本，核对另一条委派轨迹的回送与清理。只采这一组，不改 Prompt、工具或生产策略。

## 实施与验证

以下命令从仓库根使用 `.venv/Scripts/python.exe` 执行，脚本名相对于[本地验证目录](../../.tmp/store-1218/)。基线优先加载该目录中的 `before/personal_agent`，目标加载当前源码。

| 证据 | 结果 |
| --- | --- |
| S1、S2　`history.py history-old` 与 `history.py history-new` | [真实 Web 历史](../../.tmp/data-1218/web/)副本的两仓续轮分别发送 10,413 和 9,001 字节，与各自改前请求相同。旧句柄的 6 次越界读取从全部可读变为全部拒绝。嵌套复用和异常释放通过。 |
| S1、S3　`sessions.py reference` 与 `sessions.py restart` | 两条重启请求逐字节一致。竞争写入被拒绝，独立读取可用。失败后可再次进入，失效模型修订和其他主体仍按原规则处理。 |
| S1、S3　`inbox.py inbox-old` 与 `inbox.py inbox-new` | 两条请求各 5,590 字节，逐字节一致。观察者在创建时提交的补充输入和注入事实在首步各接入一次，退出时句柄失效，跨会话读取被拒绝。 |
| S3　`replay.py original` 与 `replay.py frames` | 两份快照、70 个游标位置及 54 条生命周期事件摘要一致，读取前后库摘要一致。 |
| 复杂度 | 生产源码 6 个文件增加 170 行、删除 123 行，净增 47 行。历史拼接从两处收敛为一处。`SessionDrive._advance_locked` 从 77 行降至 25 行，新增三个直接协作者分别处理就绪结果、当前轮次和队首。会话插件只依赖数据服务。 |

### 真实 Web 委派

`baseline.py inventory-before` 采集四个改前预设。`current.py web` 通过正式 Web 入口使用 MiniMax-M3.1-Flash 和评测库存工具。[首组审计](../../.tmp/store-1218/web/receipt-audit.json)核对 13 次模型请求。两仓答案均正确，预设绑定和工具声明相符，各启动一个子会话，退出时均释放。两项附加检查存在偏差。

- 西仓子轮 `turn_adbb067603923531f5a3dbef` 第 2 次[出站请求](../../.tmp/store-1218/web/sdk/1e850086337640ec96347460546a201c.http.request.json)已包含第一次查询的 286。第 1、2 次模型响应分别发起 `call_01a2874d21d875ca88f7c381` 和 `call_01a2874d2c3770e3b8db750e`。工具审计各执行一次。此处能证明模型再次发起查询，无法据此确定其动机。
- 东仓主轮的[出站请求](../../.tmp/store-1218/web/sdk/26413a9c35444b3aa52507c461bad998.http.request.json)中出现了“西仓”字样。实际来源是东仓子会话总结时列举的未返回仓库，原文检查失败。核对激活标识、调用、回执与时序，该请求发生在西仓任务提交前。

第二组 `current.py second` 保持相同配置，12 次请求，两仓各查询一次，答案正确。[第二组审计](../../.tmp/store-1218/second/receipt-audit.json)与原 `audit.py second` 分开记录。原脚本仍在仓名检查处失败。西仓子会话列举未返回的仓库时提到“东仓”，随本轮的[后台结果](../../.tmp/store-1218/second/sdk/ae21ca5ced6a4eb2b390eeba311b6160.http.request.json)回到主会话。

两组共 4 个任务、25 次真实模型请求。库存结果 4/4 正确，单次查询 3/4 通过，系统消息未出现另一仓名称 2/4 通过。两组都未满足全部附加判据。补充运行 `receipts.py web` 和 `receipts.py second`，按原始响应、模型调用标识和执行审计关联。5 个查询调用标识各执行一次，4 个子会话均匹配各自预设，退出时资源已释放。9 个子会话实发请求均未出现另一仓名称，两次提及可分别追溯至子模型响应 `78a0f49332a24ed08008ab2a39ba851c` 与 `c9132a6b52e34c20974dc08c59e648f1`。这些轨迹没有显示会话复用导致回执串入或工具重放。保留原始失败，不调整评测或产品行为。

工程检查使用 `scripts/check_layers.py`、`-m ruff check --select F401,F811,F821 src scripts`、`scripts/check_dev_spec.py` 和 `git -c core.safecrlf=false diff --check`。未覆盖全部审批、Goal 和独立后台作业结果轮的真实组合，未执行公开数据集发布验证。
