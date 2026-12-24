# ADR 0123　会话的模型消息视图

## 问题与范围

在 `9598e71f` 加本地工作树上执行 `rg -n "fold_history|history_reader=|fold.nodes\[|message_sources" src/personal_agent`。压缩器与默认读取器分别选择历史，准备与超窗重建允许传入整个读取函数。诊断代码向折叠结果写入后台任务的引用。请求构造与摘要插件还要同步两个并行数组。直接公开这个可变对象会允许一个读取方改写其他读取方的依据。

本次重构统一主循环模型历史的读取和替换规则。保留 [ADR 0104](0104-session-store.md) 的交付历史、授权范围、冻结修订、模型协议与工具配对。删除旧内部接口，无兼容分支和数据迁移。未发现需要改变模型语义的证据。

## 源码对照与决定

参考本地 DeepSeek Harness 提交 `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。

| 需求 | DSH 实现 | personalAgent 决定与防护 |
| --- | --- | --- |
| S1 会话提供只读视图 | [基础预设](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L41) 装配会话存储。[契约](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session/src/surface.ts#L252) 公开有序节点，[会话存储](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-store/src/index.ts#L263) 持有回放状态 | `plugins/core/session/surface.py` 定义 `SessionSurface`。活跃 `Session.surface` 校验租约与归属，`session_store/surface.py` 从冻结分支生成只读快照。有效序列与全部来源索引分开。按请求重建，沿用轮次修订和替换摘要，避免维护第二份可写日志或缓存。 |
| S2 统一消息派生 | [请求构造](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L709) 读取 [派生消息](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-store/src/index.ts#L573) | 主驱动与子驱动共用会话入口。系统提示来自本步提示装配或恢复的提示布局，与用户消息和来源一起进入类型化消息序列。历史节点只引用已登记的历史事实。由会话视图统一选择对话消息及来源。每个位置引用冻结的消息对象和来源，后台原始请求同时绑定独立的修订坐标。派生消息时只接收系统提示和已授权的附件说明。原生交换插入、重复答复省略和摘要替换共用同一组答复位置。删除三处分别从历史长度推算消息位置的调用。保留原生交换的单独传输和插入位置。压缩插件只投影摘要及恢复提示，统一派生消息与来源绑定。 |
| S3 预览、提交与诊断隔离 | [替换校验](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/session-store/src/surface.ts#L185) 先检查目标与来源，[摘要](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/compaction/compaction-basic/src/region.ts#L512) 追加替换记录 | 保留显式替换目标，支持部分轮次与非连续来源。候选仅参与本次测量。通过后仍由原事务提交。冻结请求按绑定修订回放，后台来源可参与消息派生和来源查询，不能仅凭这项引用成为替换目标。过期前驱、无效目标或来源越界均拒绝。 |

## 验收

在仓库根使用本地虚拟环境。S1、S3 用已有真实 Web 轮次及其冻结修订回放，对照有效顺序、来源、替换摘要和原生工具配对，检查跨会话、过期租约与预览隔离。S2 用本地离线接收端对照重构前后真实任务的请求字节，包含工具声明、角色和顺序。以工作树副本固定基线，任何未解释的请求差异均阻断行为保持结论。复查上述检索、层级和导入检查及文档链接。只声明已经覆盖的边界。

## 实施与验证

已删除旧历史折叠模块和替换历史读取器的参数。会话契约在 [session](../../src/personal_agent/plugins/core/session/surface.py)，[session-store](../../src/personal_agent/plugins/core/session_store/surface.py) 私有地完成回放。[步骤构造](../../src/personal_agent/plugins/core/agent_loop/decision_request.py)取得当前活跃会话，在[主模型历史投影](../../src/personal_agent/application/conversation/model_history.py)中使用同一快照。背景任务的来源先由原服务校验。[冻结诊断](../../src/personal_agent/application/conversation/observation/frozen_request.py)只读取已授权修订。

相对于改前工作树，16 个生产文件合计净增 87 行，分层检查增加 9 行。额外成本是显式的只读契约、消息位置和预览类型。问题段的检索从 30 行降至 4 行，剩余写入均位于回放器私有状态。压缩器减少 49 行，步骤构造器减少 10 行。层级检查禁止请求构造器直连回放实现，也禁止回放器依赖压缩策略和驱动。

离线材料在[本地回放目录](../../.tmp/surface-1223/)。基线取改动前工作树副本。使用归档任务的输入和已有响应片段，本地接收端按场景回送，收集目标请求后以 HTTP 400 结束。超窗和摘要响应由离线脚本提供。对照的是本次重构前后的请求，历史归档本身使用的提示和工具版本不同。

| 检查 | 结果 |
| --- | --- |
| S1、S3　`archive.py` 回放中英文 Web 归档、工具和续轮样本，按同一修订比较改前与改后 | 35 次冻结调用的节点顺序、替换摘要、请求区块来源和诊断输出一致，含 21 个原生结果区块。两个续轮会话均拒绝取另一个会话的视图，跨线程、过期、同名重开后复用旧句柄共 6 次均拒绝。 |
| S2　`paired-local.py` 与 `history-local.py` | 主驱动和子驱动共 6 份请求，重启后两个独立会话各 1 份续轮请求。消息角色、工具定义、配对和请求字节一致。 |
| S3　`overflow-local.py` | 两次超窗产生 2 份初始请求和 2 份摘要请求。短答复的候选没有减少输入，未提交也未重发。长答复提交一次替换并产生 1 份缩减请求。5 份请求字节一致。 |

运行 `.\.venv\Scripts\python.exe .tmp/surface-1223/compare.py` 比较上述 13 份请求和冻结诊断。请求共 84,429 字节，逐字节一致。另运行 `scripts/check_layers.py` 及 `ruff check --select F401,F811,F821 src scripts`，两项检查均通过。文档规范检查通过，另外核对了改动行的 60 个本地链接。上述离线对照不验证真实模型的摘要质量。本轮未单独触发大回执裁剪和后台结果续轮，未执行产品发布评测。

## 工具回执裁剪与 DSH 对齐

按用户要求只采用 DSH 原生策略。已撤回 `canvas-grade-equity-excel-word-gcal` 的两种提前裁剪实验。原题 96 次实发请求中，46,039 字符的预览随历史出现 18 次。未达压时保留原文符合本次目标。先前的 [逐步实验](../../.tmp/receipt-20261223/offline.json) 和 [合并实验](../../.tmp/receipt-20261223/batch.json) 及其模型回放仅代表撤回方案，不作为当前效果。

依据 `9e7a095561` 的 [压力阈值](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/compaction/compaction-basic/src/config.ts#L153)、[调用时机](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/compaction/compaction-basic/src/index.ts#L322)、[默认配置](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/compaction/compaction-tool-result-pruner/src/config.ts)与[当前结果替换](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/compaction/compaction-tool-result-pruner/src/index.ts#L136)，删除提前触发、等待读取结束、最近步骤保护、原件可读性和预览头部特判。由历史服务判断触发条件，插件只按文本长度替换中间部分。借用现有 Journal 记录来源与替换，保留原始工具事实。规则见[上下文管理](../context/context-management.md#1-历史压缩)。这里调整工具回执裁剪，摘要选区和工具落盘仍由各自的实现负责。

对照同一归档的 96 份原始请求以及达压、超窗时的真实回执正文。未达压时不触发，触发后逐条与 DSH 原生裁剪函数比较，包括新结果、无原件结果及短文本。核对重开后替换及调用配对。若触发或文本不一致，先修正差异。本次目标为行为一致，不以缩短某题输入为通过条件。

压力对照取原题首次收到两条成绩预览的完整请求。在副本上只收窄本地容量窗口，另走一次超窗恢复入口，核对原窗口不裁剪、达压时裁剪两条、禁用插件时不裁剪、同一短版可重读。用同一 MiniMax 模型回放达压后的完整阶段输入一次，仅检查请求可接受、下一步可发出合法工具调用，不执行后续工具或推断整题得分。

### 本地验证结果

- [原始请求与源码比对](../../.tmp/dsh-prune-1223/report.json)覆盖 7 个轮次、96 份真实请求。逐份对照 DSH 的 `resolveCompactSpec`，阈值一致，全部未达压。另将相同的 1,330 条工具消息分别交给两边裁剪函数，输出逐字一致。536 条满足长度条件，其中 140 条在最近两步，22 条没有 `tool-output/` 路径。其余 794 条原样保留。这是裁剪函数的直接比对，实际未达压的请求不会触发这些替换。
- [触发条件](../../.tmp/dsh-prune-1223/triggers.json)使用同一条输入估算为 29,382 tokens 的请求。原阈值为 800,000，不提交替换。缩小本地窗口使阈值为 20,000 后，替换两条并重测为 6,639。不开启插件则保留 29,382。单独调用超窗恢复入口得到同样的短版，未制造服务方拒绝。另在[存储副本](../../.tmp/dsh-prune-1223/reopen.py)上对第 19 步直接回放替换，修订从 332 到 333，重开后 34 项替换保持一致，原始 80 项输入未变。
- [真实阶段回放](../../.tmp/dsh-prune-1223/live.json)中 MiniMax-M3.1-Flash 返回 `tool_bash` 调用，参数通过原请求 JSON Schema 校验，实测输入 6,627 tokens。没有执行该命令。另通过 [MS-Eval 预检](../../.tmp/dsh-prune-1223/preflight/report.json)。未重新跑整题。

本轮收回额外策略，5 个生产文件相对改前工作树净减 80 行。默认参数、标记、裁剪输出和压力阈值对照限于上述文本回执。没有验证其他模型、图像块或完整摘要生成路径。
