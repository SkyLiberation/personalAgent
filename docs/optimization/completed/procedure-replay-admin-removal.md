# Procedure 与执行回放管理接口删除

问题编号：`PROCEDURE-REPLAY-ADMIN-REMOVAL-001`。2026-12-04 完成。实现前在候选正文固定范围、预声明验收和基线，实现后固化于本文并删除候选正文。

## 问题与结论

`AgentService` 与 `AgentRuntime` 暴露 15 个固定流程（Procedure）与执行回放管理方法。11 个在 `src`、`evals`、`scripts` 中没有调用方，其余 4 个只被 CLI 的三个命令调用。支撑它们的两个 PostgreSQL 存储、流程目录与校验器、步骤投影校验器，以及流程、执行调用和任务契约只被这组接口使用，`PROCEDURE_CATALOG` 为空。

结论：整组管理接口、CLI 命令、存储、目录、校验器与契约已删除。运行时行为不变。

## 外部对照：DeepSeek Harness

固定源码：`evals/agents/deepseek-harness`，提交 `841f76d3c51966375ebed9b25512ebce4ac02079`（2026-11-28 19:40:37 +0800，detached HEAD，工作区干净）。

检索范围：`packages/**/*.ts`、`packages/workflow/**/*.md`、`packages/experimental/tool-ralph/**/*.md`、`packages/spill/**/*.md`、`packages/session/session-telemetry/**/*.md`、`packages/deliverables/**/*.md`、`packages/jobs/**/*.md`、`packages/runtime-diagnostics/**/*.md`、`docs/**`。

| 问题与机制 | DeepSeek Harness 怎样做 | 本工程如何处理 |
| --- | --- | --- |
| 固定流程目录、版本部署、评测门禁与试运行 | 没有。`workflow` 是每次调用由模型提交的编排脚本，只有一个引擎实现，策略按工具注册固定；`tool-ralph` 的循环是部署侧固定脚本 | 删除 Procedure 管理接口、目录、校验器、存储与契约 |
| 按运行保存执行产物、脱敏、清理、回放列表、投影重建与调试包 | 没有。`replay` 指从追加式会话日志确定性重建模型可见状态；`listArtifacts` 只列会话日志代际头；`spill` 只提供 `saveText`；遥测脱敏只作用于出站副本 | 删除执行回放管理接口与存储 |

依据：`docs/subsystems/workflow.md` L5-13；`packages/workflow/tool-workflow/README.md` L172；`packages/experimental/tool-ralph/README.md` L61；`packages/session/session-persistence-jsonl/src/index.ts` L1225-1271；`packages/spill/spill/README.md` L12、L83；`packages/session/session-telemetry/README.md` L50-54。未找到不等于不存在，结论限于该提交与检索范围。外部对照只说明同类 harness 没有这组管理面；删除的必要性仍由本工程的无消费者事实决定。

## 方案与责任主体

**删除文件（共 2,345 行）**

| 文件 | 行数 | 内容 |
| --- | --- | --- |
| `infra/storage/postgres_procedure_definition_store.py` | 570 | 流程定义、部署、评测记录与门禁存储 |
| `infra/storage/postgres_execution_replay_store.py` | 522 | 执行产物、回放运行、投影与调试包存储 |
| `runtime/procedure_runtime.py` | 152 | `ProcedureCatalog`、`ProcedureSpecValidator`、`ProcedureApplicabilityResolver`、空目录 |
| `runtime/contracts/task.py` | 568 | 任务、目标与运行投影契约 |
| `runtime/contracts/__init__.py` | 2 | 只剩说明的子包标记 |
| `planning/step_projection_validator.py` | 169 | 步骤投影校验器 |
| `planning/__init__.py` | 1 | 只剩说明的包标记 |
| `execution/contracts/invocation.py` | 202 | 执行调用契约 |
| `capabilities/contracts/procedure.py` | 159 | 流程定义、节点、候选与目录契约 |

**修改文件**

| 文件 | 修改 | 行数变化 |
| --- | --- | --- |
| `orchestration/runtime.py` | 删除两个存储与校验器的导入和构造、流程目录同步、校验器属性、8 个 Procedure 方法与 5 个执行回放方法 | 893 → 723 |
| `orchestration/service.py` | 删除 15 个转发方法 | 217 → 168 |
| `adapters/cli/main.py` | 删除 `procedure-eval-record`、`procedure-deploy`、`procedure-dry-run` | 269 → 188 |
| `capabilities/contracts/execution.py` | 删除 `CapabilityRequirement`、`CapabilityCoverage`：两者的消费者只有本次删除的流程、执行调用与任务契约 | 208 → 103 |
| `infra/storage/__init__.py` | 移除两个存储及其记录类型的导入与导出 | 25 → 9 |
| `orchestration/__init__.py` | 移除 `ExecutableInvocation`、`PROCEDURE_CATALOG`、`ProcedureApplicabilityResolver` 的惰性导出 | 28 → 23 |
| `scripts/check_layers.py` | `ALLOWED_DEPENDENCIES` 移除已不存在的 `planning` 包 | 197 → 196 |

## 验收结果

| 编号 | 预声明验收 | 实际结果 |
| --- | --- | --- |
| PRA-1 | 管理方法名与命令名的引用为 0 | `src`、`evals`、`scripts` 扫描 0 命中 |
| PRA-2 | 被删模块引用为 0，全模块导入通过 | 扫描 0 命中；导入 282 个模块失败 0 |
| PRA-3 | 相邻结构的消费者不受影响 | `runtime/run_manager.py`、`execution/contracts/journal.py`、`capabilities/contracts/grants.py` 所在模块导入通过 |
| PRA-4 | 分层、静态检查与入口导入通过 | `check_layers.py` 为 12 个包、28 条边、无违反；`ruff check --no-cache --select F401,F811,F821 src scripts` 通过；CLI `--help` 只剩 `web` 与 `entry` |
| PRA-5 | 文档与实现一致 | 代码地图、`topics/entry.md`、`topics/runtime.md`、`research-experiment-protocol.md`、`capability-resolver-cleanup.md` 已同步；`check_dev_spec.py` 通过；`git diff --check` 通过 |

## 规模与复杂度

- 生产 Python 净减少 2,772 行：删除 9 个文件 2,345 行，`runtime.py` 减 170 行，`execution.py` 减 105 行，`cli/main.py` 减 81 行，`service.py` 减 49 行，其余 22 行。
- 包数从 13 减到 12，`planning` 不再存在；允许的直接依赖边从 35 减到 28。
- 不新增依赖、状态、模型调用或契约。

## 边界与未执行

- 没有运行业务流程、真实模型、产品 E2E 或封存轨迹离线回放。
- 未删除且仍无调用方：`runtime/run_manager.py`、`runtime/__init__.py` 的 `DurableRunManager`、`infra/storage/postgres_run_repository.py`、`execution/contracts/journal.py`。
- 未删除：`capabilities/contracts/grants.py` 的 `ProcedureGrant`、`ProcedureNodeGrant`，前者没有构造点，后者仍被治理网关的类型标注引用。
- `kernel/contracts/resource.py` 的 `ProviderConstraint` 在本次删除后失去最后消费者，与同文件其他无消费者辅助函数一并另行处理。
- `AgentService` 与 `AgentRuntime` 两层外观本身未处理。
- 工作区 `.tmp` 目录在本次会话不可写，实现前基线未单独封存。

## 2026-12-21 遗留授权类型清理

删除了 [`grants.py`](../../../src/personal_agent/capabilities/contracts/grants.py) 中的 `ProcedureGrant` 及 `ExecutionGrant` 联合类型。仓库扫描显示，删除前两者的代码引用仅在该文件内部，退役的 Procedure 启动授权没有构造点，联合类型也没有解析入口。保留网关实际签名中的 `AtomicCapabilityGrant`、`ProcedureNodeGrant` 和外部委派使用的 `DelegationGrant`，沿用现有字段、默认值和校验规则。生产代码减少 27 行。

按预定验收，被删符号的生产、评测和工程引用为 0。五个保留模型的 AST 与 Pydantic JSON Schema 摘要前后一致，工具网关、外部智能体网关和外部委派工厂可导入，授权类型签名一致。分层检查（10 个包、28 条边）及 Ruff 通过。发现现行消费者或契约差异时撤回本次删除。未进行实际派发、远端委派或 Product E2E。

## 重新打开条件

- 后续正式入口或真实 E2E 出现与本次删除相关的导入、装配或能力清单回归时，封存证据后重新打开。
- 将来需要固定流程或执行回放时，按当时需求重新设计并准入，不恢复旧实现。
