# 装配层业务规则归位

问题编号：`RUNTIME-BUSINESS-RULES-OWNERSHIP-001`。2026-12-04 完成。实现前在候选正文固定范围、预声明验收和基线，实现后固化于本文并删除候选正文。

## 问题与结论

`AgentRuntime.__init__` 以闭包形式承载五项业务规则：父轮是否开放、后台作业能否执行、谁能操作作业、子会话额度及其预留结算、父轮与子激活的工具可见性。读者只能从 380 行的构造过程里找到它们，而 [ARC §5](../../devSpec/architecture-ownership.md#5-依赖方向与模块职责)要求 Governance／Runtime 不创造业务规则。

结论：规则移入具名协作者或具名绑定函数，组合根只构造与注入。运行时行为不变。

## 方案与责任主体

| 新增或修改 | 内容 | 责任主体 |
| --- | --- | --- |
| 新增 `application/conversation/deferred_authorization.py`（58 行） | `DeferredWorkAuthorization`：`parent_closed`、`bash_parent_closed`、`authorize_job` | Conversation 延迟工作 |
| 新增 `application/conversation/child_budget.py`（42 行） | `ChildWorkBudget`：`policy`、`reserve`、`settle` | Conversation 延迟额度 |
| 修改 `orchestration/conversation_tools.py`（47 → 87 行） | 新增 `bind_parent_tool_access`、`bind_child_tool_access` | 组合层 |
| 修改 `orchestration/runtime.py`（933 → 893 行） | 构造并注入上述协作者；`build_child` 保留在组合根 | 组合根 |

`build_child` 不移入 Application：它装配 `ConversationService`，依赖 `orchestration` 的 `bind_tool_step_handlers`，Application 不得反向依赖编排层。

## 接入状态与生产消费者

| 规则 | 消费者 |
| --- | --- |
| `DeferredWorkAuthorization.parent_closed` | `LocalChildAgent`、`ContinuableAgents` |
| `DeferredWorkAuthorization.bash_parent_closed`、`authorize_job` | `BashExecutionService` |
| `ChildWorkBudget.policy` | 子会话 `ConversationService` 的预算 |
| `ChildWorkBudget.reserve`、`settle` | `ContinuableAgents` |
| `bind_parent_tool_access` | 父会话 `ConversationService.tool_access` |
| `bind_child_tool_access` | 子会话 `ConversationService.tool_access` |

## 验收结果

| 编号 | 预声明验收 | 实际结果 |
| --- | --- | --- |
| RBO-1 | 三个方法体与原闭包逐语句相同 | 规范化重命名后文本一致 |
| RBO-2 | `policy`、`reserve`、`settle` 与原闭包逐语句相同 | `reserve`、`settle` 与子额度 `update` 字典一致 |
| RBO-3 | 两个绑定函数体与原闭包逐语句相同 | 规范化重命名后文本一致 |
| RBO-4 | 分层、静态检查与导入通过，构造关键字不变 | `check_layers.py` 为 13 个包、35 条边、无违反；`ruff check --no-cache --select F401,F811,F821 src scripts` 通过；导入 291 个模块失败 0；`BashExecutionService`、`LocalChildAgent`、`ContinuableAgents`、两处 `ConversationService`、`SessionDrive` 的关键字集合与实现前相同 |
| RBO-5 | 文档与实现一致 | 代码地图两行与 `background-jobs.md` 的作业授权链接已同步；`check_dev_spec.py` 通过；`git diff --check` 通过 |

## 规模与复杂度

- `runtime.py` 减少 40 行，`conversation_tools.py` 增加 40 行，新增两个模块共 100 行。生产 Python 净增加 100 行。
- 不新增依赖、状态、模型调用、持久化或契约。新增行是类型标注、协议声明和文档字符串，规则语句没有增加。

## 边界与未执行

- 没有运行业务流程、真实模型、产品 E2E 或封存轨迹离线回放。行为保持的依据是规则语句逐句相同、注入关键字不变和全模块导入通过。
- `AgentService` 与 `AgentRuntime` 两层外观及无调用方的 Procedure／执行回放方法未处理。
- 主循环 `_run_locked` 未拆分。
- 工作区 `.tmp` 目录在本次会话不可写，实现前基线未单独封存；两个被修改文件的 SHA-256 记录在本次会话中。

## 重新打开条件

- 后续正式入口或真实 E2E 出现与本次移动相关的授权、额度、工具可见性或装配回归时，封存证据后重新打开。
