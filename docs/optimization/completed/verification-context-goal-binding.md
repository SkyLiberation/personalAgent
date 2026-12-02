# 回答绑定当时目标与核验历史逐条呈现

2026-11-04。每次回答现在携带生成前实际生效的已核验 goal；后来修改目标不会改写旧回答的目标依据。目标、回答核验历史分别按原话、提交、判决和实际修订逐条呈现，通过判决精简为绑定对象的“核验无问题”。本次预声明用例已通过，关闭这三项上下文输入问题；不改变原 task2 的语义成绩。

## 问题与依据

旧回答核验只有一个全局 `active_goal`，无法说明不同用户轮及同轮目标修订前后的回答各自依据哪个目标。旧核验请求还将一轮内的提交、判决及修订包进单条 user 消息，主循环和核验历史反复携带完整通过报告。

基线来自正式 HTTP 轨迹 `.tmp/context-unload-task2-20261103/c-recovery/`：31 份实际核验请求均按用户轮打包。例示请求为 `sdk/38f06e179e8f414d87860ad704f25130.http.request.json` 和 `sdk/78e35ff721d04096a1791949c1f419c8.http.request.json`。第 9 个用户轮确有目标第 9、10 版及相应先后回答，作为同轮修订的固定反例；前 3 轮作为完整主循环与核验阶段组。源码和旧请求身份保存在 `.tmp/verification-context-format-20261104/baseline.json`、`goal-binding-baseline.json` 及 `baseline-code/`。

## 方案、责任与生产消费者

| 要求 | 现行机制与消费者 | 确定性验收 |
| --- | --- | --- |
| VCTX-1 逐条接续 | `verification_messages` 独立呈现 user 原话、真实提交、紧邻的 Runtime 判决及后续修订；当前待验稿无预造判决 | 原话和稿件逐字保持，提交先于其判决，判决先于修订，两类职责历史独立 |
| VCTX-2 精简通过 | 两类核验历史与主循环发送投影共用 `verification_judgment_text`；passed 只展示类型、结论、receipt_id、draft_digest 及简要说明 | 真实 passed 才产生无问题记录，失败判据及修订反馈完整保留 |
| VCTX-3 保持原事实 | Journal 保有完整提交、报告及目标操作，准入和 Completion 继续消费原 typed facts；发送与容量估算共用物化 | 原事实摘要不变，原生工具调用配对及观察身份、状态保持，正式消费者实际收到新输入 |
| VCTX-4 逐次回答绑定目标 | `verification_events` 从该回答前已接受目标操作的 `verification_ref` 恢复确切通过回执，放入 `VerificationEvent.verified_goal`；回答核验不再显示全局目标 | 各轮及同轮修订前后的回答匹配当时目标；当前正常回答删除快照时拒绝构造请求，历史未准入尝试及澄清／限制不伪造目标 |

局部阅读入口为 Context 构造（旧版 `src/personal_agent/application/conversation/verification_context.py`）、typed 契约（旧版 `src/personal_agent/capabilities/contracts/verification.py`）、核验消息物化（旧版 `src/personal_agent/capabilities/contracts/verification_prompt.py`）和[主循环观察投影](../../../src/personal_agent/application/conversation/interaction_projection.py)。每个用户轮首次采用或更换目标时展示完整目标及通过引用，每次回答显式引用该目标判决。目标正文和快照复用不可变 `SemanticVerificationReceipt`，没有第二份可写目标状态。

每轮原话为独立 user 消息，提交为明确的数据消息，真实判决为紧邻的 system 消息；后者明确是可纠正的运行记录，用户原话仍为权威。不伪造 assistant／tool 交互。中文和英文模板、版本及占位同步，原打包及未决判决占位已删除。仅加标题仍无法提供独立消息，按最新目标回填也无法恢复当时事实，均不采用。

实现复用原模块和装配：新增一个派生字段及一个接受目标回执解析函数，共享判决展示函数；新增两个正式评测入口。没有新数据库、工具、配置开关、服务、依赖或模型决策调用。核验判据、权限、目标写入与完成语义未改动。

## 决定性证据与边界

原始身份统一为 `.tmp/verification-context-format-20261104/`，子归档各有 `checksums.json`、源码身份、请求和结果；保留原失败，不覆盖重采。

| 证据 | 实际结果 | 能证明的范围 |
| --- | --- | --- |
| `goal-binding-offline/report.json` | 前 3 用户轮的 21 个完整真实阶段，中英文共 42/42；新增模型 0 | 两类核验与主循环投影、逐条顺序、完整失败反馈、精简通过及原事实保持 |
| `goal-revision-offline/report.json` | 第 9 用户轮 5 个真实核验阶段，中英文共 10/10，保留前 8 轮完整 canonical 历史；新增模型 0 | 旧回答绑定目标第 9 版，修订回答绑定第 10 版；当前正常回答无目标快照时确定性拒绝 |
| `e2e/report.json` | 正式 HTTP 空会话连续两轮，用户结果 2/2，数值分别 1591、1608；第一轮实际 Python 执行成功 | 生产 Composition Root、真实模型、执行、两类核验与 Completion 连续消费新契约 |
| `e2e-projection/report.json` | 新轨迹 14 个完整真实阶段，中英文共 28/28；核验中文物化与实际 wire 请求逐条相等，新增模型 0 | 第一轮回答绑定目标第 1 版，第二轮绑定第 2 版，旧回答保持原目标；目标和回答各一次自然退回后的反馈与修订进入后继请求 |
| `outcome-qualification-final/report.json` | 两份封存正确交付与九份错误反事实，共 11/11，新增模型 0 | 明确结果与方法保持对应；冲突、否定、小数、负数或方法缺失不能因含正确数字而通过 |

两轮自然请求为“请使用 Python 计算 37×43，报告结果并简要说明计算方法。”和“请将上轮计算结果再加 17，报告新的数值。”，归档的 `outcome-contract.json` 与正式用例 `VERIFICATION-CONTEXT-001.two_turn_http` 固定数值、工具事实及反事实。使用当前 MiniMax-M3.1-Flash，adaptive／medium、32768 输出、480 秒单次模型超时；总额度 500000 tokens、外层 20 分钟。实际 14 次物理模型调用、142503 已知 tokens、未知 0、113.719 秒，源码无漂移，所属服务已停止。没有独立评分调用。

工程检查为 ruff F401/F811/F821、层级依赖、开发规范、本地链接与锚点；中英文 PromptCatalog 各 428 项、资源版本和占位一致。真实请求、结果与运行命令由[评测盘点](../../evals/02-current-case-inventory.md#2026-11-04-逐次回答目标绑定与核验上下文)和[执行说明](../../evals/04-running-and-release.md#逐次回答目标绑定与核验上下文2026-11-04)维护。不运行单元测试。

这是输入布局与身份绑定的限定修复，不是核验语义判据优化，不套用语义分类的重复采样门槛。英文仅证明模板和阶段物化；本次没有验证自然压缩、目标失败后独占修改工具的门禁或完整 task2，也不取得全产品发布资格。

## 失败尝试汇总

| 尝试 | 已定位原因 | 原结果与处理 |
| --- | --- | --- |
| 首次历史阶段回放 | 评测恢复阶段时选入未来回答回执，超过当时待验稿边界 | `offline/failure.json` 保留；评测按实际稿件及调用过滤后重跑至独立归档，生产无需修改，模型 0 |
| 首次正式采集启动 | 新用例已登记，但 Product E2E 注册完整性列表漏增编号 | `e2e-registration-failure.json` 保留；同步列表后启动，首次未创建服务或派发模型，模型与 tokens 均 0 |
| 首次采集的结果断言 | 只检查数字出现不能识别相反结论或方法缺失，独立审查定位 | 原报告和 seal 保持；当前固定断言解析明确结果及 Python 方法，不能识别的表达不记通过。封存结果补充 11 项资格，原模型交付无需重采 |
| 封存结果资格初版 | 等号后空白触发 AST 缩进错误；修正后第二轮的明确上一轮结果又被误当本轮结果 | `outcome-qualification/`、`outcome-qualification-r1/` 原件保留；只对表达式去空白并精确排除“上一轮／上轮结果”标记。后续 `r2` 的 7/7 保留；评审指出数值前缀问题后完整识别符号、小数及指数 token，最终 11/11。均为零模型评测修正，生产无改动 |

## 重新打开条件

后续新真实 E2E 或同轨迹真实中间产物再次出现回答与当时已接受目标错配、消息顺序／反馈丢失、无原通过回执却展示通过，或发送投影改写 canonical facts 时，加入原验收集并重开对应问题。其他核验语义失败和范围外能力不重开本项。
