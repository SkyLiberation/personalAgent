# personalAgent 会话事件追加设计

**已实施 · 2026-12-05**

会话模型选择、输入、Turn 与 Goal 在保存各自权威事实后，通过 `session.append(change)` 记录变更引用。会话写事务统一确定变更的可见时点、提交顺序和通知作用域。

## 1. 为什么要收拢写入口

personalAgent 已具备持久的会话变更流。SQLite 在业务事务里写入 `session_change` 和关联索引，Web 从同一会话游标读取快照或增量。当前重复的是**把事务内的追加和事务外的通知配对**。Journal 在模型选择、输入受理、撤回、拒绝、轮次提交五处分别处理；Goal Store 另外接收通知函数，并用 `written` 标记判断是否唤醒读者。六处都必须认清最后一次可能回滚的位置。[Journal 写入](../../../src/personal_agent/infra/storage/sqlite_conversation_journal.py) · [Goal 事务](../../../src/personal_agent/infra/storage/sqlite_session_goal.py) · [现行会话契约](../../adr/0068-web-session-observation.md)

本地基线来自 personalAgent 提交 `904f364` 加开始本次改动前的工作树，其中包含模型请求恢复实现。已归档的两页账单和离线回放表明，原链路可以在断线后追上提交，并在索引写失败时整体回滚。本次解决同一项事务责任分散在六处的问题。[原行为与运行记录](../to_verify/session-observation.md#5-落地验证)

### 从 DeepSeek Harness 采用什么

| 问题 | DeepSeek Harness 的做法 | personalAgent 的选择 |
| --- | --- | --- |
| 谁说“发生了什么” | Todo 工具校验完整清单后追加 `todo/write`，Agent Loop 结束一步时追加 `step/end`。 | 领域写入口决定变更类型。比如工作计划仍由 Turn Journal 保存，步结束沿用带 `closed_steps` 和固定 Turn 修订的 `TurnChange`。 |
| 谁决定可见时点 | Session 接纳事件、分配序号，写入会话日志后通过 `session/event` 通知。持久化插件有独立的刷新边界。 | 本地的可见时点取 SQLite 成功提交。一次事务可以产生多项变化，读者一次看见整批。 |
| 谁消费变化 | 观察者能从事件取得当次数据，Todo 投影可据此恢复清单。 | 本地消费者按游标读取已提交变更。引用指向其权威记录，用户能看到的字段仍由对应读视图决定。 |

固定参考版本为 `841f76d3`。[Todo 写入](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/todo/tool-todo/src/index.ts#L230-L245) · [Step 结束](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/core/agent-loop/src/agent.ts#L372-L375) · [Session 提交通知](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/core/session/src/index.ts#L671-L684) · [持久化刷新](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/session/session-persistence-sqlite/src/sqlite.ts#L1425-L1431)

## 2. 调用契约和责任边界

`session.append(change: Change) -> None` 是事务内写接口。`session` 绑定当前写事务的主体和会话。业务入口取得它后追加已有不可变类型，如 `SessionModelChange`、`InputChange` 或 `TurnChange`。返回表示该项已加入有序批次。事务结束后该对象失效，再使用会报错。

| 需求 | 责任与行为 |
| --- | --- |
| R1　事实归属 | 业务入口负责授权、版本检查、重试识别和状态变化。工作计划的正文和版本保存在 Turn Journal，Goal 状态由 Goal Store 管理，工具执行由原回执和审计证明。追加已有的类型化引用即可。步骤与工具的因果关联使用其原始 ID。 |
| R2　提交与排序 | 最外层写事务按追加顺序收集同一作用域的变更。非空批次在同一 SQLite 事务写业务事实、一个 `seq` 及所有必要索引。批内按从零开始的 `ordinal` 定位。任一写入失败就回滚，空批次不占序号。同一会话的并发事务在取得写锁后分配序号。 |
| R3　监听与补读 | 数据库提交成功并释放写锁后，每个非空批次向其作用域发一次进程内提示。提示只唤醒读者，可合并或丢失。消费者从自己的游标顺序处理提交，处理完一批再推进位置，重连或重复投递按提交位置归并。 |
| R4　业务隔离 | 订阅按已授权主体和会话建立，回调只设置唤醒信号。查询、渲染和采集在读者自己的流程中执行。监听失败、撤权或页面关闭时，已提交的业务结果有效。审批决定、工具派发和任务恢复仍通过各自的合法入口。 |

**装配位置。** 在现有 SQLite 会话存储模块中封装事务生命周期和批次写入，复用原来的编号、轮次头、消息及任务索引。Journal 创建 Goal Store 时将同一事务写入能力交给它。Turn 内部的协作者沿用外层连接和同一个追加对象；只能取得追加能力的协作者不能提交事务。应用层继续拥有变更类型及用户可见变化的选择规则。Web 持有现有读接口，执行工具无需依赖 SQLite、Web 或监听器注册表。[存储与索引](../../../src/personal_agent/infra/storage/sqlite_session_observation.py) · [变更类型与读接口](../../../src/personal_agent/application/conversation/observation/session_observation.py) · [Turn 的变更选择](../../../src/personal_agent/application/conversation/observation/turn_updates.py)

## 3. 从业务动作到回调

以用户把模型从 A 切换为 B 为例，业务入口在绑定的 SQLite 写事务内保存选择并追加引用。

```python
scope = sqlite_session_inbox.scope_key(principal, session_id)
with self.observation.transaction(write=True) as tx:
    current = sqlite_session_model.read(tx.db, scope)
    if request.expected_revision != current.revision:
        return False
    check()
    if current.selection == request.selection:
        return True
    updated = SavedSessionModel(revision=current.revision + 1, selection=request.selection)
    sqlite_session_model.write(tx.db, scope, updated)
    tx.session(scope).append(SessionModelChange(revision=updated.revision))
```

离开事务时，成功和失败有不同的用户可见结果。

| 时点或结果 | 页面与监听者能看到什么 |
| --- | --- |
| 已调用 `append`，事务仍在进行 | 读者仍看到此前的选择。业务代码还可以失败或追加其他变更。 |
| 选择、会话变更和索引均已提交 | 已订阅页面收到唤醒信号，按原游标读到 `kind="model"`，再刷新会话模型视图。另一个标签页可以独立读到相同的提交。 |
| 索引写失败 | 模型选择也回滚。读者看到 A，序号与回调次数均不增加。 |
| 数据库提交后进程退出，来不及唤醒页面 | B 已生效。页面重连后使用原游标读到模型切换。确认成功与否以持久记录为准。 |

Web 的注册方式沿用 `subscribe_session(principal, session_id, hint)`。正式路由先订阅，再读首次快照或增量，后续按提示或定时复查水位。这里的回调没有业务载荷；关心步骤结束的消费者在读出的 `TurnChange.closed_steps` 中辨认步骤，关心模型切换的页面筛选 `kind="model"`。新增只读消费者只需接入这条读取链。[模型选择入口](../../../src/personal_agent/infra/storage/sqlite_conversation_journal.py#L154) · [Web 订阅顺序](../../../src/personal_agent/adapters/web/routes/conversation.py#L286) · [页面对模型变更的消费](../../../frontend/src/App.tsx#L266)

**同一事务含多个事件。** 以 Goal 自动开轮为例，开轮模块确认轮号并产生 `GoalChange`，Conversation 保存新轮修订并产生 `TurnChange`。二者由最外层事务按既有顺序追加，共用一次提交和一次唤醒。这样，页面不会在一个有效游标处只看到“Goal 已开轮”却读不到同次提交的新轮。重复受理由原请求身份或领域版本识别；按变更内容去重会误删后来再次出现的合法状态。[Goal 开轮与 Turn 插入](../../../src/personal_agent/infra/storage/sqlite_conversation_journal.py#L637)

## 4. 同版替换与删除

| 顺序 | 实施与删除 | 关联需求 |
| --- | --- | --- |
| 1 | 在现有存储模块实现绑定作用域的追加对象和事务退出处理。把底层批次 SQL 收为该实现的内部操作。先以模型选择跑通“有变化、无变化、修订冲突”三条路径。 | R1、R2 |
| 2 | 迁入输入受理、撤回、拒绝、Turn 提交与独立 Goal 写事务。Turn 内创建结果轮、绑定输入和接纳 Goal 轮时传递同一个追加对象。对照旧提交的条目顺序和原修订验证。 | R1、R2 |
| 3 | 同一变更中删除业务路径的直接批次写入和手工 `notify` 配对，删除 Goal Store 单独注入的通知函数及其仅用于通知的 `written` 标志。所有读者继续按现有游标消费。 | R2、R3、R4 |

内部写入口已经同版替换。继续使用 `session_change`、既有表结构和签名游标。通用消息总线会引入独立的查找和重放责任，原子提交仍由 SQLite 拥有。工作计划保留在原 Turn 修订。[工作计划的权威来源与恢复](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/completed/working-plan-context.md)

## 5. 验收与撤回条件

基线来自真实账单、双页面会话和计划审阅的归档。原离线回放覆盖提交回滚、重复受理、漏通知后的补读和跨主体隔离。[事务与补读](../../../.tmp/session-observation-20261203/offline-index.json) · [双页面账单](../../../.tmp/session-observation-20261203/two-view-main-ui/two-view.json) · [计划审阅](../../../.tmp/session-observation-20261203/observed-plan/checks.json)

| 需求 | 验收输入与通过条件 |
| --- | --- |
| R1　写入唯一 | 实施前后检索全部生产调用方。已核对的六处配对收敛为一个事务所有者负责批次写入和提交后唤醒。模型选择与原值相同、修订过期、重复输入受理时均无多余位置；合法撤回保留对应转换。 |
| R2　原子提交 | 对同一组来源修订比较新旧 `seq`、批内顺序、轮次修订与用户可见结果。接纳 Goal 开轮和写 Turn 只占一个提交。索引写失败时业务记录与索引一起回滚。同会话并发写入各得唯一有序位置，其他作用域独立计数。 |
| R3　补读一致 | 在“已提交、未通知”及“已读、未记游标”两个窗口中断，再从原游标读取。两个页面最终都显示十一月 240、十二月 360，各轮答复只出现一次。持续跟随和重连得到相同顺序。 |
| R4　观察隔离 | 观察者抛错或离线，其他订阅者仍可读取提交；跨主体读不到来源。计划审批只出现一次，只有用户的正式批准能推进执行。比对业务结果与工具调用次数，监听者数目不能改变两者。 |

若候选使读者看到半批数据、允许回滚后通知，或必须通过监听回调补写权威事实，则撤回该实现。架构收益以删除的重复入口和上述契约对照为依据。延迟和模型效果没有本次对照数据。

## 6. 实施约定

本次属于保持业务语义的存储层重构。`SqliteSessionObservation.transaction` 负责取得连接、SQLite 事务、批次与提交后提示。独立业务入口直接取得与已认证会话绑定的追加对象。由 Turn ID 承接后台工作时，先在同一事务解析原轮次或新轮次，再绑定本批次的会话。每个事务只能绑定一个会话，且读事务不能取得追加对象。

模型步骤绑定继续在同一事务读取会话模型选择和写入 Turn 修订。轮次写入、Goal 开轮、消息及任务索引保留原顺序。独立 Goal 写入口与 Turn 复用同一批次机制，接收追加对象的协作者无权提交事务。沿用读侧协议，验证以重构前后的可执行契约对照为准。

核对当前调用者后，Goal 的 `written` 还服务于 `SessionGoalService` 提交后更新本地激活状态。存储层移除它作为通知标志的角色，保留领域需要的 `recorded_view` 结果，Goal Service 仍在提交成功后更新激活状态。

## 7. 实际验收

| 需求 | 结果与证据 |
| --- | --- |
| R1 写入唯一 | 六处手工配对收敛为一个批次写入出口和一个提交后提示出口。正式 Web 的模型切换只新增一个位置和一次提示，原值、过期修订和其他作用域不产生额外提示。关闭后的写入对象和读事务不能追加。输入重复受理无新位置，撤回与拒绝保留独立状态变更。[模型接口回放](../../../.tmp/session-append-20261205/v4-web.json) · [存储回放](../../../.tmp/session-append-20261205/target-cut.json) |
| R2 原子提交 | 冻结的重构前工作树与当前实现使用同一阶段输入，结果 JSON 字节一致。并发六次提交取得 `seq=8–13`。Goal 开轮和 Turn 用一个批次，轮次头为 `seq=2, ordinal=1`。Turn 和模型索引故障均回滚业务事实与位置。成功提示中另开连接可立即取得 SQLite 写锁并读取已提交模型修订。[基线](../../../.tmp/session-append-20261205/baseline-cut.json) · [重构后](../../../.tmp/session-append-20261205/target-cut.json) |
| R3 补读一致 | 子进程在 SQLite 提交后、提示前退出，冷读者从原游标补到 `seq=14`。同游标回放取得同批，按新游标继续无重复帧。正式 Web 两个 Chromium 浏览器通过原游标追读同一账单任务，均只显示一次十一月 240 和十二月 360。[进程切点](../../../.tmp/session-append-20261205/target-cut.json) · [双页面实跑](../../../.tmp/session-append-20261205/two-view-verified-ui/two-view.json) |
| R4 观察隔离 | 复用同一份原始附件和四份已归档的模型响应，经正式 Web、SDK 和 PostgreSQL 工具审计回放。有 0 或 3 个监听者时，两组答复完全一致，各派发 4 次模型请求、每轮读取附件 1 次。一个监听者抛错时，三个监听者仍各收到 28 次提示。正式 Web 的计划审阅在批准前阻塞执行，旧版本决定被拒绝，重复批准返回原事实，批准后各轮交付 240、360、120。[监听者对照](../../../.tmp/session-append-20261205/r4-dispatch-final/result.json) · [正式计划批准](../../../.tmp/session-append-20261205/approval-final/checks.json) |

四个生产文件相对冻结工作树增加 160 行、减少 116 行。新增代码集中承担作用域绑定、批次生命周期和回滚失效。原提交序列比较使用 [SQLite 回放入口](../../../.tmp/session-append-20261205/replay.py)，Web 模型切换使用 [正式接口入口](../../../.tmp/session-append-20261205/run_model.sh)，账单与审批使用 [浏览器回放入口](../../../.tmp/session-append-20261205/live.sh)。旧版与当前版使用独立真实模型运行时工具选择可能有差别，账单一致性和提交事务的确定性证据分别记录。

工程检查通过 `ruff check --select F401,F811,F821 src scripts`、`python -m compileall -q src scripts`、`python scripts/check_layers.py`、`python scripts/check_dev_spec.py` 和 `git diff --check`。复跑模型等待停止用例，停止后仍仅有一次物理发送。[模型等待回归](../../../.tmp/model-request-recovery-20261205/browser-stop/0fd64ce6/result.json)
