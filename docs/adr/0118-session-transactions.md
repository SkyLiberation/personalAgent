# ADR 0118　会话提交格式与业务事务

2026-12-18。更新 [ADR 0110](0110-session-events.md) 的记录和后端契约。采用新的内部格式，只支持新建库。Web 接口、模型输入、权限和执行恢复依据保持不变。

## 问题与架构依据

在 `9598e71f` 的 [后端装配](../../src/personal_agent/plugins/session/sqlite_persistence.py) 中，存储插件提供 11 个字段，替换数据库还需要重写输入、规划、步骤和私有追加服务。在 `src/personal_agent/infra/storage` 检索下列规则有 14 行。观察和任务索引用 SQL 直接解释事件数组，改格式会影响多条读路径。

```powershell
rg -n 'choose_plan_mode|plan_at_step|initial_plan\(|\.reserve_main_step\(|ensure_steering_open\(|check_steering_commit\(|validate_revision\(|check_followup_claim\(|\.check_final\(' src/personal_agent/infra/storage
```

依据[核心插件对照](../architecture/dsh/core-plugins.md)，复核本地 DeepSeek Harness `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。

- [基础预设](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L142)选择 JSONL。[持久化服务](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-persistence/src/index.ts#L164)按访问方式打开句柄。[数据服务](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/session/session-data-persisted/src/index.ts#L66)负责验证和中断补尾，只读路径只在内存补齐。本工程采用相同的职责划分，保留现有轮次修订、队列和回执的原子事务。中断后按既有回执恢复，禁止推测外部执行结果。
- [会话追加](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-store/src/index.ts#L131)限制插件私有事件，数据层保存已验证的有序批次。本工程已有按提交序号分页与索引，保留该粒度。引入批次版本与私有载荷版本，防止新旧结构被误读。单纯移动工厂无法消除后端对业务策略的依赖。只存事件再全量重建执行状态会引入第二套恢复规则。

## 需求、实施与验收

| 需求 | 责任与删除项 | 验收条件 |
| --- | --- | --- |
| S1　按同一契约追加和读取 | `session-data` 负责单会话批次、顺序、版本和可忽略性。删除独立私有写后端和索引对事件 JSON 的解析。核心变更必须识别，私有记录仅在缺少声明且明确可忽略时跳过。索引按原始位置解析。私有事实不得授权、恢复命令或进入 Web | 用真实库存会话和回执验证同位置竞争、私有记录卸载与重装、越权、未知版本与损坏拒绝。失败时无新提交和通知 |
| S2　替换后端可复用业务事务 | 存储插件提供事务内的类型化事实操作、只读查询、锁、索引及原件。先迁移轮次和后台交付，再迁移输入、规划、模型选择和步骤，删除对应 SQLite 业务服务。领域规则复用原实现，存储端只在成功提交后通知 | 上述检索降到零。用真实请求阶段回放输入、重启、限流恢复、计划审阅和工具往返，比较模型请求、提交序号及类型与任务位置。触发事务内写失败，核对修订和事件一起回滚 |
| S3　验证装配与可见结果 | 将新事务服务接入原部署，保持只读连接、投影、任务查询和后端选择。更新源码地图和分层检查 | 从正式 Web 入口用库存插件分别查询东仓 A0 和西仓 A1，核对 731、286、预设隔离和实际查询次数。分层、导入、文档与差异检查通过 |

本轮只收敛会话主写链和事件格式。目标、沙箱等专用存储和投影注册继续按原契约提供。若相同输入产生不同恢复请求、越权、丢失记录或半提交，撤回受影响的设计并复审。

## 实施结果与使用边界

[部署入口](../../src/personal_agent/plugins/core/session_data/plugin.py)从 `SessionBackend.storage` 取得[存储契约](../../src/personal_agent/plugins/core/session_data/storage.py)。[轮次事务](../../src/personal_agent/plugins/core/session_data/transactions.py)对外提供 `TurnJournal`。写入必须经过该事务或对应的[输入](../../src/personal_agent/plugins/core/session_data/inputs.py)、[步骤](../../src/personal_agent/plugins/core/session_data/steps.py)与[私有记录](../../src/personal_agent/plugins/core/session_data/records.py)服务。后端实现只在提交成功后更新修订缓存和发出通知。[SQLite 事实操作](../../src/personal_agent/infra/storage/sqlite_session_facts.py)的生命周期限于一次事务。

[提交格式](../../src/personal_agent/plugins/core/session_data/commits.py)是版本为 1 的非空批次。核心事件类型未知、批次版本不匹配或已安装插件的记录版本不匹配时，解码失败。插件通过 `PluginRecord.version` 声明正整数版本，默认值为 1。版本随声明进入投影缓存身份。私有记录按[原有命名与授权规则](0110-session-events.md#插件接入)追加，预期位置和会话存在性在写事务内检查。Web 读取 `SessionCommit.public_items`，只有私有记录的提交也保留序号。任务和轮次索引以存储批次的原始下标取值。

存储后端的装配字段从 11 个减到 7 个。上述检索从 14 行降至 0 行。生产代码和分层检查共改动 25 个文件，增加 1458 行、删除 952 行。净增 506 行，主要用于显式存储契约、SQLite 事实操作和提交校验。事务契约仍需支持轮次、输入、步骤和上下文的专用操作，未验证其他数据库。

| 判据 | 本地证据和结论 |
| --- | --- |
| S1 | [记录回放](../../.tmp/session-facts-1218/records-final.log)使用真实东仓回执。两个写者竞争同一序号，一次成功、一次冲突，只发出一次通知。卸载、重装、越权、过期句柄以及 8 组批次或记录损坏检查通过 |
| S2 | [改前与最终对照](../../.tmp/session-facts-1218/check_pairs.py)覆盖会话、限流重启、计划审阅和工具往返。13 对模型请求逐字节一致。58 次提交按主体、会话、序号、事件类型、修订、状态、接续步骤及原因核对一致。18 个任务条目的索引位置一致。未对随机身份和所有载荷做全量比较 |
| S2 | [计划审阅故障回放](../../.tmp/session-facts-1218/rollback-final.log)在副本的事件插入点中止事务。轮次、索引和事件一起回滚，订阅无通知。移除故障并重复同一决定，只增加一次修订与一次提交。[会话副本](../../.tmp/session-facts-1218/fields-final.log)验证规划、目标、沙箱、上下文、输入重放与撤回，两个任务各 5 条分页和整页结果一致 |
| S3 | [真实 Web 回执](../../.tmp/session-facts-1218/web/receipt-audit.json)覆盖 MiniMax-M3.1-Flash 的 12 次请求。东仓 A0 为 731，西仓 A1 为 286，各执行一次库存查询，四个预设的工具隔离符合预期。真实运行后调整了端口命名、缓存归属与读取实现，最终代码由上述离线回放复核。未执行公开数据集发布评测 |

从仓库根使用本地 `.venv` 的 Python 运行 `.tmp/session-facts-1218/check_pairs.py final` 可复核对照。回放材料只在本地保留。工程检查使用 `scripts/check_layers.py`、`-m ruff check --select F401,F811,F821 src scripts`、`scripts/check_dev_spec.py` 和 `git diff --check`。
