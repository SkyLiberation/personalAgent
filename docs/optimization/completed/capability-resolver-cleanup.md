# 无消费者能力解析器清理

问题编号：`CAPABILITY-RESOLVER-CLEANUP-001`。2026-12-04 完成。实现前在候选正文固定范围、预声明验收和基线，实现后固化于本文并删除候选正文。

## 问题与结论

`capabilities` 包内的能力解析器及其协作者没有生产、评测或工程脚本消费者，代码地图仍把它列为该包的阅读入口。第一个生产消费者 `orchestration_nodes/_executive.py` 于 2026-07-26（`91ea7de`）删除，最后一个 `orchestration/ask/stages.py` 于 2026-08-12（`61ffadb`）删除。此后只剩单元测试引用，2026-11-09（`73a125c`）随自建用例清理删除。

结论：删除已确认无消费者的解析器、校验器、排序器、组合表及其契约，保留仍有消费者的能力定义、需求、覆盖和 MCP 能力登记。运行时行为不变。

## 方案与责任主体

**删除文件（共 1,016 行）**

| 文件 | 行数 | 内容 |
| --- | --- | --- |
| `capabilities/resolver.py` | 557 | `CapabilityResolver`、`default_capability_policy` |
| `capabilities/admission.py` | 94 | `ResolutionValidator` |
| `capabilities/outcomes.py` | 143 | `CapabilityOutcomeStore`、`CapabilityRanker`、`OutcomeAwareCapabilityRanker` |
| `capabilities/portfolio.py` | 136 | `CapabilityPortfolio`、`MCPCapabilityPortfolio`、可用性观测类型 |
| `capabilities/contracts/acquisition.py` | 43 | 能力获取请求、结果与投影 |
| `capabilities/contracts/outcomes.py` | 43 | 执行与效果事件 |

**修改文件**

| 文件 | 修改 | 行数变化 |
| --- | --- | --- |
| `capabilities/contracts/execution.py` | 删除解析请求、决定、结果、拒绝、升级提示、解析事件与投影等类型；保留 `CapabilityRequirement`、`CapabilityCoverage`、`Capability`、`MCPCapability` | 417 → 208 |
| `kernel/contracts/derivation.py` | 删除 `DerivationRecord`、`DerivationInvariantResults`；保留 `canonical_digest` | 58 → 20 |
| `tools/mcp_capability.py` | 删除组合表构造与子 Agent 能力投影；保留 `mcp_capability_from_tool`、`capability_from_tool` | 205 → 83 |
| `tools/__init__.py` | 移除被删函数的导入与导出 | 55 → 47 |
| `capabilities/__init__.py`、`capabilities/contracts/__init__.py` | 包说明改为现行内容 | 不变 |
| `docs/architecture/code-map.md` | `capabilities` 行改为运行时能力清单、模型准入与契约 | 不变 |
| `docs/interviewExercise/2026-11-26.md` | MCP 能力登记的代码锚点改为保留函数 | 不变 |

**保留的消费者**

- `CapabilityRequirement`：`execution/contracts/invocation.py`、`capabilities/contracts/procedure.py`。
- `CapabilityCoverage`：`runtime/contracts/task.py`。
- 2026-12-04：`CapabilityRequirement`、`CapabilityCoverage` 及其上述消费者随 Procedure 与执行回放管理接口一并删除，见[删除记录](procedure-replay-admin-removal.md)。
- `Capability`、`MCPCapability` 的当前调用方见 [MCP 客户端插件](../../architecture/code-map.md#mcp-客户端插件)与[能力盘点](../../../src/personal_agent/orchestration/capability_inventory.py)。

责任主体不变：能力契约归 `capabilities`，远端工具映射归 `plugins/mcp/client/tools.py`，本地能力投影归 `tools/capability.py`，派生摘要归 `kernel/contracts/derivation.py`。

## 验收结果

| 编号 | 预声明验收 | 实际结果 |
| --- | --- | --- |
| CRC-1 | 全库对被删符号的引用为 0 | `src` 扫描 0 命中；`evals`、`scripts` 扫描 0 命中 |
| CRC-2 | 保留符号的现有消费者全部可导入 | 导入 `personal_agent` 全部 282 个模块，失败 0；本地工具与 MCP 工具的能力投影抽查结果与原实现一致 |
| CRC-3 | 分层、静态检查与导入和实现前一致 | `check_layers.py` 为 13 个包、35 条边、无违反；`ruff check --no-cache --select F401,F811,F821 src scripts` 通过；保留的 9 个函数与类同 HEAD 的 AST 相同，仅 `CapabilityRequirement` 的说明文字改写 |
| CRC-4 | 文档与实现一致 | 代码地图、两个包说明和一处代码锚点已同步；`check_dev_spec.py` 通过；`git diff --check` 通过 |

## 规模与复杂度

- 生产 Python 净减少 1,393 行：删除 6 个文件 1,016 行，`execution.py` 减 209 行，`mcp_capability.py` 减 122 行，`derivation.py` 减 38 行，`tools/__init__.py` 减 8 行。
- 不新增依赖、状态、模型调用、契约或层。`capabilities` 包从 7 个模块减为 3 个模块加契约目录。

## 代码身份

被删除和被修改的 Python 文件在实现前与提交 `6e8569aa6ceeb6ea28eb65d056def841315735dc` 一致，原内容可由该提交恢复。`docs/architecture/code-map.md` 在实现前有未提交改动，其 SHA-256 为 `120BF03093310A47496A1601C4DB28AE061E470FCB1ADC1917D8855C3BDD52CE`。

## 边界与未执行

- 没有运行业务流程、真实模型或产品 E2E。本次不改变任何运行时行为，收益限于减少无消费者代码和文档偏差。
- `tests/` 只读保留：`test_capability_scoping.py`、`test_mcp_tools.py`、`test_runtime_model_cohesion.py` 导入被删符号后失效；该目录已有其他文件导入不存在的 `capabilities.contracts.verification`。
- `kernel/contracts/resource.py` 的 `match_resource_contract` 与 `ResourceMatchResult` 失去最后消费者；同文件的 `mutating_operations`、`side_effect_requires_write_set` 此前已无消费者。属于 kernel 层既有问题，未在本次删除。
- `execution/contracts/journal.py` 没有消费者，与本次删除无关。
- 工作区 `.tmp` 目录在当前会话不可写，实现前基线未单独封存。

## 2026-12-17 能力元数据字段清理

旧解析器退役后，本地和 MCP 工具的元数据仍保留 `metadata_confidence`、`selectable`、`selectable_only_in_actions`、`definition_revision` 和 `lifecycle`。仓库搜索和调用链核对未发现读取方，已在[能力契约](../../../src/personal_agent/capabilities/contracts/execution.py)删除这五个字段及相应导入。

通过生产工具注册与清单投影，对比本地 `web_search` 和使用 GAIA2 归档发现 Schema 的 MCP 读取工具。对无序集合排序后，两次生成的注册元数据、Web 清单和剩余字段逐字节一致。`Capability` 的字段数从 28 减为 23，`MCPCapability` 从 30 减为 25。验证覆盖本地注册与投影，未发起 MCP 调用或端到端评测。

## 重新打开条件

- 后续正式入口或真实 E2E 出现与本次删除相关的导入、装配或能力清单回归时，封存证据后重新打开。
- 将来固定流程需要能力解析时，按当时需求重新设计并准入，不恢复旧实现。
