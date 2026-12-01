# 公开数据集评测问题与处理现状

截至 2026-11-30，personalAgent 已在公开题上复验 MCP 写入恢复和同轮补充指令。LongDS 解决了大原件进入执行环境的阻塞，技能重载修复已通过真实阶段回放。长程分析口径、检索收敛、缺证答复和 Marathon 的预算终态接续还有未闭合的用例。以下以现有运行和工作树为准，基线为 `4328e0b`，11 月 28 日以来部分证据来自后续工作树。运行身份以各自归档为准。[评测入口](../evals/README.md) · [面试案例](../interviewExercise/cases/public-eval-case-studies.md)

## LongDS 长程数据分析

11 月 28 日 Lite 原批次计划 24 个任务、每方 777 个用户轮。personalAgent 提交 486 轮、交付 482 轮，472 轮获有效评分。随后 13 个未完成任务按新预算从空会话复跑，personalAgent 提交 189 轮、交付 179 轮，148 轮获得双方成对评分。复跑新增了交付证据，也留下 5 个没有成对评分的任务。两批的预算和执行版本各自保留。[原批次](../../.tmp/longds-lite-minimax-20261128/comparison.json) · [复跑报告](../../.tmp/longds-sandbox-retry-20261128/comparison.json) · [任务归档索引](../../.tmp/longds-sandbox-retry-20261128/combined.json)

11 月 29–30 日复跑 10 个未完整交付的任务，每方计划 317 轮。双方均使用 MiniMax M3.1 Flash medium，以新会话、关闭 Goal 和运行时核验、每轮 80 次主决策和工具调用及每题 120M token 的配置运行。全部 10 项均有终态。t12、t16、t18 完成全轮配对评分，t19 双方完成全轮交付并取得前 28 轮成对分数。124 个共同有效轮中，personalAgent 通过 61 轮，DeepSeek Harness 通过 72 轮。三批运行与预算按各自身份归档。 [本次计划](../../.tmp/ld-rerun-1129/plan.md) · [本次评分](../../.tmp/ld-rerun-1129/comparison.json) · [24 题结果索引](../../.tmp/ld-rerun-1129/combined.json)

11 月 30 日定时复跑计划覆盖 6 题、每方 191 轮，复用上一批封存代码和配置。t08 完成 30 轮配对评分，personalAgent 通过 26 轮，DeepSeek Harness 通过 20 轮。t06 和 t19 从原答案补齐全部缺分，补齐后同题双方分别通过 2/30 与 4/30、20/30 与 16/30。t09 双方交付 27 轮，personalAgent 的独立评分首轮请求超时，随后用封存答案补齐同一配对的 27 轮，双方分别通过 0/27 和 5/27。定时批次内 MiniMax 再报 429/2056，t11、t20、t22 留下部分交付，t23 未派发。 [定时批次报告](../../.tmp/ld-rerun-1130-scheduled/comparison.json) · [t09 补评](../../.tmp/ld-t09-grade-1130/report.json)

同日午间对 4 题按 Agent 补跑。t20 的 personalAgent 复跑通过 28/37 轮，DeepSeek Harness 用定时批次的封存答案补评，通过 15/37 轮。t23 的 personalAgent 复跑通过 1/32 轮，DeepSeek Harness 沿用此前的 3/32 轮。两题双侧均有完整评分，各自保留运行身份。t11 的 personalAgent 通过 20/30 轮，DeepSeek Harness 首轮因 2 GiB 容器内存耗尽，以 137 退出。t22 的 DeepSeek Harness 沿用此前的 2/35 轮，personalAgent 封存了 14/35 轮答复，第 15 轮遇到 MiniMax 429/2056，当批未评分。 [午间批次报告](../../.tmp/ld-rem-1130/report.json) · [t11 容器事件](../../.tmp/ld-rem-1130/t11/container-events.jsonl)

晚间只复跑 t11 的 DeepSeek Harness 和 t22 的 personalAgent。t11 的 Harness 在 4 GiB 容器中交付并评完 30 轮，通过 19 轮。首轮交付后的容器采样记录了 3 次内存不足导致的进程终止。t22 的 personalAgent 交付并评完 35 轮，通过 2 轮。两题已完成的一侧沿用原结果。Lite 24 题现均有双侧全轮评分，其中 20 题有同批配对，4 题保留各侧独立运行身份。 [晚间批次报告](../../.tmp/ld-close-1130/report.json) · [t11 内存记录](../../.tmp/ld-close-1130/t11/cgroup-observation.json) · [24 题结果索引](../../.tmp/ld-close-1130/combined.json)

| 问题 | 处理与验证现状 |
| --- | --- |
| **原件进不了执行链。** 原批次 8 个任务在首轮前收到上传 HTTP 400。HTTP 暂存盘为 64 MiB，Bash 另有 64 MiB 输入总量限制。 | 评测部署换成磁盘暂存，Artifact 分块保存和校验，Bash 只读挂载授权原件并复用已校验文件。Kiva CSV、March Madness ZIP 通过入链预检，原来上传失败的 8 项复跑均到达首轮提交。Kiva 和 March Madness 分别交付 17、26 轮后仍受限。[实现与边界](../adr/0056-bash-workspace.md#大原件的只读挂载) · [预检](../../.tmp/longds-sandbox-retry-20261128/preflight/result.json) |
| **重载技能让持久 Bash 丢失可用性。** t08、t09、t20、t23 重读同一技能后，脚本字节和路径相同，Artifact 引用却换了。工作区拒绝复用，4 轮耗尽 80 次主决策才停。 | 在同一已授权任务分支，核对脚本版本和 Artifact 主体、大小及摘要后复用引用。4 份真实阶段回放均恢复工作区准入，重读新增 Artifact 为 0。定时批次中，t08 和 t09 的 personalAgent 分别交付 30、27 轮，越过原工作区阻塞点。t20 第 16 轮先遇到模型额度错误，t23 未派发。 [原因、修复与反例](../adr/0058-skill-script-resources.md#同任务重读复用脚本引用) · [修复后回放](../../.tmp/longds-skill-reload-20261129/target/report.json) |
| **MiniMax Token Plan 达到用量上限。** 11 月 29–30 日的 Harness 轨迹出现 HTTP 429 和供应商代码 2056。 | 首次遇到 2056 时，t11、t08 分别交付 13、24 轮后中断，t09、t20、t23、t22 双方首轮均未交付。定时批次初始探测成功，随后再次达到额度上限。该批 t11 的 personalAgent 交付 25 轮，t20 两方交付 15、37 轮，t22 的 Harness 交付 11 轮。晚间复跑期间未再收到额度拒绝。 [前次阻塞](../../.tmp/ld-rerun-1129/verification.json) · [定时批次终态](../../.tmp/ld-rerun-1130-scheduled/status.json) · [晚间批次终态](../../.tmp/ld-close-1130/status.json) |
| **Python 分析状态和容器限制会中断多轮任务。** 独立命令难以接续内核。Netflix Task 2 在 1 GiB 配对中第 29 轮 OOM，后续还观察到 OpenBLAS 线程创建失败。 | 在获准的任务级 Bash 内持有同一 Python 内核。2 GiB、单线程 OpenBLAS 的定向配对双方均交付并评分 34 轮，当次未记录线程创建失败。交付恢复后，分析准确率仍需单独判断。[任务级 Bash](../adr/0056-bash-workspace.md#longds-任务级持久-bash) · [配对结果](../evals/04-running-and-release.md#大原件与失败任务复跑) |
| **分析范围错了，代码照样能运行。** Netflix Task 2 区分合格池、最多 8 个跨轮候选、本轮展示前 5。第 2 轮有轨迹用两侧前 5 求差。第 20 轮又把全量合格池用于成员比较，后续沿用了错误基线。 | 每种范围用独立中间表或变量保存，核验针对真正参与计算的集合，并用正确差集与两种错误差集做对照。现有核验候选仍放过错误，保留为评测诊断；应用这一方法后的整题改善待验证。[逐轮问题归因](longDS.md#1-候选名单与展示范围混用) · [核验回放](../context/data-analysis-verifier.md#2026-11-27-生产内候选的历史回放) |

Netflix Task 2 的三次 34 轮配对中，personalAgent 分别通过 4、3、7 轮，DeepSeek Harness 分别通过 0、3、8 轮。三组分别采用 MiniMax medium、MiniMax high、`deepseek-flash`，每组每方一次。已交付全轮的这三组仍存在明显正确率缺口，组间分差只描述各自轨迹。[MiniMax medium](../../.tmp/longds-task2-skill-pair-20261128/comparison.json) · [MiniMax high](../../.tmp/longds-task2-high-pair-20261128/comparison.json) · [deepseek-flash](../../.tmp/longds-task2-deepseek-flash-pair-20261128/comparison.json)

## 其他公开套件

| 套件 | 遇到的问题 | 处理办法和证据范围 |
| --- | --- | --- |
| **Agent Durability Lab** | `ambiguous-effect` 已写入，Web 在回执前中断。恢复时 Runtime 在发新模型请求前重发原写入，实际生效 2 次。 | 派发前持久化调用身份，恢复时向原调用配对 `unknown`，由模型向目标端只读对账。定向复验只生效一次，交付原回执。[失败与修复原件](Agent-Durability-Lab/ambiguous-effect.md#修复复验) |
| **DynaRev** | 用户在原轮补充要求时，普通入口返回 409。改接同轮提交后，还要处理 Agent 提前收尾的时点。 | `steer` 入队、下一步按用户角色消费，终态提交前由 Journal 处理竞争。邮轮按上游补发策略满足 5/5 约束。关闭 Goal 的定向试次中，Apple 换型号通过，AKC 三条补充都进入实发请求，仍因累计预算结束而无终答。[邮轮复验](DynaRev/cruise-steering.md#2026-11-24-personalagent-提前收尾补发验证) · [Apple 与 AKC 请求审计](../../.tmp/dynarev-goal-decouple-20261126-180637-151/request-and-archive-audit.json) |
| **BrowseComp-Plus** | 原五题交付并通过 4 题。`773` 首搜已命中金标，连续搜索后触发 40 次工具上限。 | 先回放确认解除工具上限有效，再对齐双方实际预算复跑。800 万 token 同预算下，personalAgent 在 46 步、90 次工具调用后仍无终答，对照方交付并通过。单方 1,000 万 token 诊断仍无终答。下一步可用同题验证从片段转全文、提取证据和保留交付额度的策略。[原五题](BrowseComp-Plus/2026-11-26-five-questions.md#第-773-题) · [同预算复跑](BrowseComp-Plus/2026-11-26-matched-budget-773.md) · [单方诊断](../../.tmp/browsecomp-plus-2026-11-26/personal-10m-773-r1/grade/summary.json) |
| **LongMemEval-S** | 五题交付 4 题、通过 3 题。衣物题已找到三项行程，将新旧两双靴子并作一件；缺证题搜读 35 次后耗尽 16 步，无正式答复。 | 建议保留每项独立证据及对应实体，再按问题单位计数。缺证题须验证合理搜索后能明确回答证据不足。五题使用共用只读历史检索工具，两个缺口暂无修复复验。[逐题结果](../../evals/LongMemEval-S/README.md#2026-11-27-五题结果) |
| **Marathon** | 计划 212 轮，实际交付 141 轮。第 143 轮先遇到 Bash 挂载历史原件超限，后在预算终止时留下无结果或拒绝记录的工具调用。第 144 轮在发模型请求前返回 409。 | 共享工作区只额外挂载显式附件和技能脚本。第 143 轮的两条真实命令回放成功，覆盖挂载问题。预算终止应把未派发调用的执行状态记录成可配对的结果，再验证第 144 轮接续；目前只查到旧错误回放和局部挂载复验。[原运行](marathon/marathon-0.md#运行结果) · [挂载复验](../optimization/to_verify/python-data-analysis-tool.md#共享工作区的命令输入) |
| **Skill-Use-Bench** | PDF 基线缺少技能目录。接入技能后仍出现把文件列举顺序当作用户排序要求的轨迹；上游轨迹得分和独立 PDF 页序检查也曾给出不同判断。 | 先验证模型实际收到技能，再按页检查产物。默认产品配置的一次复跑确认生成按字母排序的 926 页 PDF，工程级技能试次仍出现排序偏差。按用例分别报告技能遵循、轨迹得分和实际产物。[运行与作用域记录](Skill-Use-Bench/SF03_t1_merge_unordered.md) · [默认配置独立文件校验](../../.tmp/skill-use-bench-20261123-grade-product-native-receipts/grade.json) |
| **Toolathlon** | 同批次可见三类失败。任务环境缺权限、依赖或工具，业务执行误读原件，产物或答复没有交齐。`travel-exchange` 已按 `Amount_EUR` 算出正确结果，后续自行改按 TRY，导致两项失分。 | 共用镜像和 MCP 清单并预检原件、网络和依赖。`verl-dataset`、`yahoo-analysis` 的同环境复跑通过；`travel-exchange` 的同工具盲测仍失败，待验证能否以原始列头和工具计算结果约束后续修订。历史三方共同有效的 77 题中，personalAgent 通过 43 题，结果按各题实际工具与预算解读。[盲测和环境结果](toolathlon/agent-comparison.md) · [问题清单](toolathlon/research-loop-problems.md) |

Open RAGBench、MultiHopRAG、Galileo RAGBench 的现行入口评估检索组件。Open 和 Galileo 的历史报告记录过重排改善与召回损失并存。本次未取得这三套检索入口的当前 Conversation 产品结果，继续按离线组件证据解读。[公开入口索引](../evals/README.md#公开数据集评测) · [历史检索报告](../evals/retrieval-benchmark-20260709.md#历史结论与复用边界)

## 复验时先看什么

1. **没有有效答复时先看终态。** 按原件上传、实际模型请求、工具派发、终态和独立评分的顺序找最早失败。预算耗尽、环境阻塞、评分无效和语义答错各自计数。
2. **答错时定位第一份错误产物。** 回看真实用户约束、实际工具参数、返回值和最终结果。先确定是要求进错了请求、计算用错了口径，还是后续覆盖了正确结果。
3. **修复后用原失败条件验证。** 确定性变更先围绕真实阶段回放及反例验收。声明全轮交付或质量改善时，补正式入口和同口径评分。双方对照使用同一题目、可见原件、评分规则及实际预算。[测试限制](../../evals/TEST_LIMITS.md) · [运行和发布判据](../evals/04-running-and-release.md#正式发布验证)
