# 模型与工具的运行指标

`CONVERSATION-RUNTIME-METRICS-001` 已关闭。原 HTTP 诊断与完整响应各自生成尝试 ID，工具审计仅存重试次数和调用总耗时，用量字段由多个消费者分别解释。现行实现可以从 Turn 下钻至一次模型派发或工具执行，并在相同授权范围内离线复算。切换使用空库和新原件目录。[现行契约](../../topics/observability-governance.md#13-按模型步骤查看工具调用) · [ADR 0065](../../adr/0065-conversation-runtime-metrics.md)

## 采用的设计

对照 DeepSeek Harness 固定提交 `841f76d3c519`。上游在一次助手流的开始、增量和结束之间传递同一尝试身份，由注册的投影从步骤与工具事件计算统计量。personalAgent 沿用这个读写分工，并把物理尝试身份与不可变原件持久绑定，以便在进程退出后找回迟到费用。[上游流生命周期](../../../evals/agents/deepseek-harness/packages/core/agent-loop/src/assistant-stream.ts) · [上游统计投影](../../../evals/agents/deepseek-harness/packages/session/session-stats/src/projection.ts)

Conversation Journal 在事务内登记模型收件及费用。工具网关登记每次进入和退出执行器，以及调用方超时。查询先授权并固定 Journal 修订，再批读允许查看的审计。Web、CLI、LongDS 使用同一组指标函数。删除了重复用量包装器、未被订阅的上下文计数器、旧的步骤工具接口和脚本。已封存的快照可按原范围重算。[读取入口](../../../src/personal_agent/application/conversation/observation/runtime_metrics.py) · [指标定义](../../../src/personal_agent/application/conversation/observation/metric_definitions.py)

## 决定性证据

| 验收项 | 结果及边界 |
| --- | --- |
| M1 调用与物理尝试 | 归档邮件步骤经正式 Web 回放，三个原生工具调用分别关联到下一请求，普通用户读取网关审计零次。独立工具回放核对了进入、退出、两次重试执行、前置拒绝、排队超时、慢审计及迟到退出。[邮件回放](../../../.tmp/conversation-runtime-metrics-20261202/email-cd5ef1c/summary.json) · [工具记录](../../../.tmp/runtime-metrics-20261202/tool/evidence.json) |
| M2 用量、计时与窗口 | 邮件原件 34/34 通过校验。整轮缓存读取 737,292 / 954,018，第 5 步为 384 / 16,761。去掉一个缓存字段后，命中率仅采用剩余 33 份。模型回放区分首字节、首末有效增量和终帧，非流式 TTFT、单块输出速度均为空。三个历史请求的窗口占比与发送前容量记录一致。[用量](../../../.tmp/conversation-runtime-metrics-20261202/usage/report.json) · [容量](../../../.tmp/conversation-runtime-metrics-20261202/usage/capacity-replay.json) · [13 个模型场景](../../../.tmp/runtime-metrics-model-20261202/92a8e037a69d4218bfb824aec70da583/report.json) |
| M2、M3 正式入口与复算 | 中文数量题经真实模型和核验返回 20 箱。另一组两轮真实对话中，第二轮用量 11,433，压缩与主步骤分别为 6,011 和 5,422。重新装配应用后，Web、CLI 和 LongDS 对两轮轨迹的 28 项指标逐项一致，原件摘要、费用及修订号保持一致。[数量题](../../../.tmp/conversation-runtime-metrics-20261202/live-20a6f6d/summary.json) · [压缩原件](../../../.tmp/conversation-runtime-metrics-20261202/compaction-b460b25/summary.json) · [三端复算](../../../.tmp/conversation-runtime-metrics-20261202/final-read-71e888b/summary.json) |
| M3、M4 扩展、隔离与恢复 | 按工具名计调用方超时只需增加读取公式。公式报错只影响本项，重复刷新无派发。模型 A 超时、重试 B 完成、A 的原件写入后中断，重启后的恢复和重复提交均只补记 A 的 4,512 token，采用的答复与执行记录保持一致。LongDS 正式采集进程也能关联一次 503 后的成功重试。[工具及缺件回放](../../../.tmp/conversation-runtime-metrics-20261202/email-cd5ef1c/summary.json) · [重启记录](../../../.tmp/runtime-metrics-model-20261202/b60e88cd4c434c2ea893f3042b3dea51/web-restart.json) · [SDK 采集](../../../.tmp/conversation-runtime-metrics-20261202/capture-4630731/summary.json) |

初次验证发现，用审计写入完成时间判断超时会把及时返回的工具误判为超时，按物理尝试计超时会漏掉排队中的调用。现以执行器结束时刻判断是否按时，以逻辑调用计调用方超时。只在运行中的 Turn 对账还会漏掉已完成 Turn 的孤立原件，现由恢复、重复提交及后续模型预算检查对账。一次真实压缩未缩短上下文，容量检查按原契约拒绝发送。[容量拒绝响应](../../../.tmp/conversation-runtime-metrics-20261202/compaction-c29bb5a/turn-02.response.json)

本次证据覆盖定向真实对话、历史原件及故障回放。后续真实用例若出现错步归属、漏计或重复计费、越权取数，或查询改变业务执行，按对应验收项重开。[指标证据的使用边界](../../interview/06-evidence-and-release.md#6-历史性能画像的使用边界)

## 与 DeepSeek Harness 的逐项复核

原先的 28 项一致性验证只说明三个本地读端得到相同结果。固定版本的 `sessionStats` 还有主步骤关闭、时间边界及配对工具等待等约束。复核时将同一批采集到的事件边界交给上游投影，再与本地指标逐项比较。[上游源码](../../../evals/agents/deepseek-harness/packages/session/session-stats/src/projection.ts) · [字段及统计范围](../../topics/observability-governance.md#14-会话步骤与尝试的统计口径)

| 验收范围 | 复核结果 |
| --- | --- |
| 主步骤与重试 | 单块、多块、收到首增量前重试、收到首增量后重试共涉及 6 次 SDK 派发。上游与本地的轮数、步数、模型用时、首 token 累计等待和样本数、解码用时和输出 token 均一致。六步邮件轨迹另核对了步骤间隙与首末步跨度。[上游函数对照](../../../.tmp/metrics-parity-20261202/steps/after.json) · [步骤间隔](../../../.tmp/metrics-parity-20261202/steps/gaps.json) |
| 会话查询 | 两轮中文数量题经真实模型返回 20 箱、25 箱。两个主步骤均采到首 token。逐次校验提供方原件后合计 9,363 token。Web、反序传入快照的 CLI、LongDS 逐轮及会话聚合结果一致。普通用户查询整段会话读取工具审计零次。浏览器回放覆盖展开、步骤、刷新和切换会话。[真实对话](../../../.tmp/metrics-parity-20261202/live-a3a6a94/summary.json) · [重开与离线复算](../../../.tmp/metrics-parity-20261202/read-c63061f/summary.json) · [浏览器](../../../.tmp/metrics-parity-20261202/ui-result.json) |
| 工具耗时 | 邮件回放第 5 步的 3 个并行工具累计等待 381.843 ms，与上游 `toolMs` 一致。区间并集为 128.686 ms，执行器累计 75.708 ms，下一请求收到 2,591 个 UTF-16 单元。排队超时与迟到执行另按调用方和实际执行分别验收。[同一批工具事件](../../../.tmp/metrics-parity-20261202/tools/email-8868ed6-admin-step-fold.json) · [可复算快照](../../../.tmp/metrics-parity-20261202/tools/email-8868ed6/admin-step.json) · [权限与缺件](../../../.tmp/metrics-parity-20261202/tools/archive-report.json) |
| 收件、用量与容量 | 原件写入失败的 SDK 回放中，传输已结束一次、完整响应已收到一次、传输错误零次，用量未知。另以 170 个完整响应及一个缺失响应核对计费口径。容量样本中的实测输入占窗 0.4264%，发送前含预留的预算占窗 4.418%。历史轨迹回放只提取当时的观测事实。[收件反事实](../../../.tmp/metrics-parity-20261202/receipt-after.json) · [用量复算](../../../.tmp/metrics-parity-20261202/usage/result.json) |
| 评测归档 | 两份 LongDS 归档的 278 个主尝试逐轮复算一致。Marathon 212 轮合计 259,950,844 token，其中一笔 629,348 token 来自独立压缩。评测回放按实际计费范围纳入此笔。上游默认主循环用量的范围另有标注。[归档与反事实](../../../.tmp/metrics-parity-20261202/usage/harness_result.json) · [用量字段和实际消费路径](../../../.tmp/metrics-parity-20261202/usage/acceptance.md) |

独立复核用同一邮件轨迹定位到三次提前拒绝，其配对错误结果已经交回模型，逻辑计时原先只覆盖整轮七次调用中的四次。补采拒绝区间后，整轮七次均可配对，累计等待 355.111 ms，与上游投影一致。另用混合批次确认拒绝在同批工具开始执行前结束。对第五步的三份工具结果，用实际下一请求核对得到 2,591 个 UTF-16 单元；请求可读且明确未纳入时得到零，下一请求缺件时为未知。[七次调用的上游对照](../../../.tmp/metrics-parity-20261202/tools/email-87cf605-admin-turn-fold.json) · [邮件与混合批次回放](../../../.tmp/metrics-parity-20261202/tools/report.json)

同一邮件的三个区间重复提交后仍为三个，改写已封存的结束时间会被拒绝。工作区样本记录了一个子调用，SQLite 重启后完成确认并再读同一回执，起止时间保持一致。多子调用工作区提案尚无真实归档样本。[重复提交及恢复](../../../.tmp/metrics-parity-20261202/tools/archive-report.json)
