# MS-Eval 评测结果

## 整体表现

截至 2026 年 12 月 24 日，**personalAgent 原生工具通过 129/166 题（77.71%），DSH 专家预设通过 116/166 题（69.88%）**。双方都有有效评分的 149 题中，personalAgent 通过 122 题，DSH 专家预设通过 115 题。缺分单列。每题采用各自最近一次实际运行，这两列最近更新的是 [DSH 原生 Bash 复验的 3 题](#dsh-原生-bash-三题复验)和 [personalAgent 会话存储变更后复验的 8 题](#personalagent-jsonl-会话存储八题复验)。

[DSH Agent Team](#dsh-agent-team-营养研究题复验) 关闭了专业预设，只复验剩余组中的营养研究题，另外 165 题未运行。[Deep Agents](#deep-agents-营养研究题与文件冲突诊断) 已运行 2 题，另 164 题未运行。[personalAgent PTC](#personalagent-ptc-四题复验) 复验了 4 道原生工具超时题，另外 162 题未运行。这三列独立统计，不参与前两列的配对比较。表中“—”表示无适用样本。

| 指标 | DSH 专家预设 | personalAgent 原生工具 | DSH Agent Team | Deep Agents | personalAgent PTC |
| --- | ---: | ---: | ---: | ---: | ---: |
| 已运行／计划题数 | 166/166 | 166/166 | 1/1 | 2/2 | 4/4 |
| **通过／全部题目** | **116/166（69.88%）** | **129/166（77.71%）** | **0/1（缺分）** | **0/2** | **3/4（75.00%）** |
| 有效零分 | 37 | 31 | 0 | 1 | 1 |
| 缺分 | 13 | 6 | 1 | 1 | 0 |
| [本轮 8 题复验](#personalagent-jsonl-会话存储八题复验)带来的变化（通过／有效零分／缺分） | — | **+3／+1／−4** | — | — | — |
| 通过／有效评分 | 116/153（75.82%） | 129/160（80.63%） | — | 0/1 | 3/4 |
| 通过且有终答／有效评分 | 113/153（73.86%） | 126/160（78.75%） | — | 0/1 | 3/4 |
| 原组 50 题（通过／零分／缺分） | 36／14／0 | 40／7／3 | — | 0／0／1 | 1／1／0 |
| 新组 50 题（通过／零分／缺分） | 34／12／4 | 40／10／0 | — | — | — |
| 剩余组 66 题（通过／零分／缺分） | 46／11／9 | 49／14／3 | 0／0／1 | 0／1／0 | 2／0／0 |
| **双方均有评分的 149 题** | **115/149（77.18%）** | **122/149（81.88%）** | — | — | — |
| 仅本方通过、对方为零分 | 10 | 17 | — | — | — |
| 共同评分题的已知 Token | 861,037,807 | 506,866,705 | — | — | — |
| 共同评分题的单题耗时中位数 | 174.52 秒 | 216.95 秒 | — | — | — |
| **各自有效评分题数** | **153** | **160** | **0** | **1** | **4** |
| 有终答的题数 | 137 | 155 | — | 0 | 4 |
| 有委派的题数 | 113 | 43 | — | 0 | 2 |
| 通过角色与工具装配核验的子会话 | 300/300 个预设子会话 | 90/149 个动态子会话 | — | — | 2/2 个动态子会话 |
| 已知输入与输出 Token 合计 | 921,128,007 | 612,128,161 | — | 8,115,140 | 5,832,079 |
| 输入／输出 Token | 909,608,648／11,519,359 | 605,838,754／6,289,407 | — | 7,969,721／145,419 | 5,709,773／122,306 |
| 缓存读取／输入 Token | 862,415,886（94.81%） | 564,719,835（93.21%） | — | 7,831,680（98.27%） | 5,267,712（92.26%） |
| 单题采集时长中位数 | 189.91 秒 | 222.67 秒 | — | 1,008.55 秒 | 292.77 秒 |
| 各题采集时长之和 | 16.0853 小时 | 16.8810 小时 | — | 0.2802 小时 | 0.4213 小时 |
| 模型活动记录 | 11,466 个模型步骤 | 7,780 个 HTTP 请求 | — | 85 个 HTTP 请求 | 144 个 HTTP 请求 |
| **全部已运行题目的已知 Token，含缺分题** | **1,390,187,695** | **856,149,480** | **120,606,093** | **15,846,429** | **5,832,079** |
| 全部已运行题目中缺少用量的记录 | 19 条 | 34 条 | 0 条 | 7 条 | 0 条 |

**前两列的共同评分与单方评分。** 149 道共同评分题中，105 题双方都通过，17 题双方都得零分，10 题仅 DSH 通过，17 题仅 personalAgent 通过。另有 4 题只有 DSH 取得评分，其中 1 题通过。11 题只有 personalAgent 取得评分，其中 7 题通过。剩下 2 题双方都缺分。

**缺分原因。** personalAgent 在 JSONL 会话存储复验中有 4 题等待 30 分钟后超时。历史记录中，`canvas-course-feedback` 因模型额度耗尽缺分，`terminal-sf-wc-yf-excel-ppt` 因模型服务中断缺分。DSH 专家预设有 10 题等待超时，另 3 题复验时因模型服务限流或额度耗尽中断。

**汇总范围。** DSH 专家预设采用[原组 50 题](#dsh-50-题扩展组)和 [MS-23 的 116 题](#dsh-未运行的-116-题)，其中 3 道超时题更新为本次原生 Bash 复验记录。personalAgent 采用 [MS-20](#personalagent-30-分钟全量复测)、[MS-21](#personalagent-新题验证) 和 [MS-22](#personalagent-剩余-66-题)，其中 MS-21 的 12 道阻塞题取[修复后补跑结果](#外部工具翻译错误修复后复测)。下文各批次保留运行时的原始统计。

**复验合并。** 动态角色指导更新后，[工单合规题](../../../.tmp/ms-pa-sla-role-1221/run/sf-ticket-sla-compliance/evaluation.log)通过，[行业轮动题](../../../.tmp/ms-pa-role-four-1221/fresh/yf-sector-rotation-dashboard/evaluation.log)和[研究归档题](../../../.tmp/ms-pa-role-four-1221/remaining/research-data-archival-compliance/evaluation.log)均得 0 分。接入 Bash 与文件工具并调整 Playwright 后，[另两道超时题](#personalagent-两道超时题复测)均通过。[17 道读取超时题](#personalagent-17-道读取超时题复验)新增 5 题通过和 5 题有效零分。

在[此前 116 题通过的汇总](../../../.tmp/ms-oracle166-latest-1222/cases.csv)上，[11 道缺分题补跑](../../../.tmp/ms-pa-early11-1222/results.csv)取得 9 题通过、2 题有效零分，累计通过 125 题。写锁复验再增加 1 题通过。两批重叠的 `canvas-grade-equity-excel-word-gcal` 由零分更新为超时缺分。

本轮用 [8 题最新成绩](../../../.tmp/ms-jsonl8-1224/paired.csv)替换了[上轮总表](../../../.tmp/ms-sandbox8-1224/cases.csv)中对应的 8 条缺分记录，另外 158 题沿用原结果。personalAgent 总通过率由 126/166（75.90%）升至 129/166（77.71%）。仍超时的 4 题保留为缺分。

**可比范围。** 已按题号核对题面、预处理、评分器、任务配置与服务清单。DSH 原组启用了 160 步和 800 万 Token 的整树预算，其余入表批次未启用预算插件。代码版本、工具环境、委派方式和运行时间也有差异。这些数据描述各批次的实际表现，不能据此归因于单项改动。模型步骤和 HTTP 请求的统计单位不同。上游发布的[八个专家模式逐题结果](../../../.tmp/ms-sqlite10-1223/official-paired.csv)另列，两列 DSH 均只统计本地运行。

**用量与时长。** 每题只累计入表记录的主子会话用量，包括仍缺分题的最新记录。personalAgent 在共同评分题中有 5 条记录缺少用量，在全部有效评分题中有 7 条。DSH 在这两个范围内均无缺失。采集时长取逐题报告的 `seconds`，含宿主启停，排除独立评分。并行任务分别计时。

[166 题并排明细](../../../.tmp/ms-jsonl8-1224/cases.csv) · [统计结果及来源摘要](../../../.tmp/ms-jsonl8-1224/combined.json) · [校验清单](../../../.tmp/ms-jsonl8-1224/checksums.sha256) · [DSH 原始明细](../../../.tmp/ms-dsh-116/coverage166.csv) · [personalAgent 补跑前明细](../../../.tmp/ms-remaining-66/coverage166.csv) · [配置与验收](../../../evals/MS-Eval/README.md) · [评测索引](../../evals/README.md#公开数据集评测)

## personalAgent PTC 四题复验

2026 年 12 月 24 日，原先超时的四题在 1,800 秒内均有终答并获评分，**3 题通过，1 题零分**。配置见 [ADR 0125](../../adr/0125-ptc.md)。两组的源码、模型与插件相同，工作树补丁摘要为 `cc638e46`。沿用 MiniMax-M3.1-Flash、动态角色与原始英文题面，关闭累计预算，每组并行两题。与旧配置存在工具协议、运行时和模型轨迹差异，四题不能代表全量表现或单项收益。

| 题号 | 上游成绩 | 采集秒数 | 模型 HTTP 请求 | run_code 次数 | MCP 子调用 | 单程序最多调用 | 审计大结果落盘 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| canvas-grade-summary | 通过 | 98.56 | 13 | 11 | 357 | 338 | 0 |
| canvas-late-submission-gcal | 零分 | 832.70 | 71 | 65 | 1,450 | 632 | 899 |
| canvas-grade-equity-excel-word-gcal | 通过 | 443.83 | 42 | 20 | 925 | 634 | 908 |
| canvas-at-risk-intervention | 通过 | 141.70 | 18 | 14 | 380 | 340 | 27 |
| 合计 | 3/4 | 1,516.79 | 144 | 110 | 3,112 | 634 | 1,834 |

**迟交名单的统计口径。** [上游判分](../../../.tmp/ms-pa-ptc4-1224/final-original/canvas-late-submission-gcal/evaluation.log)通过 20 项，失败 3 项，均为前十名单中未出现参考表的前三个姓名。[复算](../../../.tmp/ms-pa-ptc4-1224/recount.json)以父会话实际回执按提交 ID 去重，22 门课共 49,318 条迟交。按课程和学生 ID 计数，最高 12 次，前十与交付表一致。按课程和姓名合并，参考表十行计数均能复现。其前三名分别合并 4、5、4 个 ID，第一名 30 次由 9、8、7、6 次相加得到。两份工作簿的课程汇总表完全一致。保留官方零分，未改评分器。

**委派和权限。** 成绩公平性分析的子会话只获得 Bash 和文件读取。迟交题的父会话要求子会话写共享文件，只分配了 9 个 Canvas 操作。后者反复尝试写文件未获权限，父会话随后自行取数并交付。两次委派共 59 个子会话请求，角色与实际工具匹配。程序调用数含仅做计算或报错的程序。68 次程序实际派发 MCP，所有派发均可追溯到当次模型请求的目录。1,834 个审计引用均能读回并解析，最大 1,538,389 字节。先前[首版两题](../../../.tmp/ms-pa-ptc4-1224/run-original/report.json)为一通过、一零分，未计入修订版总表。

[原组](../../../.tmp/ms-pa-ptc4-1224/final-original/report.json) · [剩余组](../../../.tmp/ms-pa-ptc4-1224/run-remaining/report.json) · [逐题用量与时间](../../../.tmp/ms-pa-ptc4-1224/final-metrics.json) · [子调用与引用](../../../.tmp/ms-pa-ptc4-1224/audit.json) · [委派与文件核对](../../../.tmp/ms-pa-ptc4-1224/verify.json) · [校验清单](../../../.tmp/ms-pa-ptc4-1224/checksums.sha256)

## personalAgent JSONL 会话存储八题复验

2026 年 12 月 24 日，重跑[共享沙箱复验](#personalagent-共享沙箱八题复验)的 8 道缺分题。**3 题通过，1 题有效零分，4 题达到 1,800 秒上限，未取得有效评分。** 上次 8 题全部缺分，两轮均有评分的题数为 0。下表的 Bash 成功按原生工具回执 `succeeded` 统计，整题成绩按上游评分器判定。

| 题号 | 整题成绩 | Bash 成功／调用（前→后） | 本轮 Bash 耗时中位数 | 本轮 Bash 超时 |
| --- | --- | ---: | ---: | ---: |
| canvas-grade-distribution-gform | 通过 | 24/51 → 51/51 | 3.36 秒 | 0 |
| canvas-grades-gsheet-pdf-email | 通过 | 未调用 → 210/214 | 1.40 秒 | 0 |
| terminal-yf-canvas-excel-gcal-email | 通过 | 32/37 → 22/24 | 0.64 秒 | 0 |
| terminal-canvas-howtocook-gsheet-notion-email | 有效零分 | 32/33 → 159/173 | 2.19 秒 | 0 |
| canvas-grade-summary | 超时 | 91/98 → 172/177 | 2.07 秒 | 0 |
| canvas-grade-equity-excel-word-gcal | 超时 | 40/46 → 191/201 | 2.60 秒 | 3 |
| canvas-late-submission-gcal | 超时 | 54/57 → 160/175 | 12.30 秒 | 2 |
| canvas-at-risk-intervention | 超时 | 27/30 → 260/272 | 2.58 秒 | 0 |
| **合计** | **3 题通过** | **300/352 → 1,225/1,287** | **2.41 秒** | **5** |

**评分差异。** [金融课程题](../../../.tmp/ms-jsonl8-1224/retry/remaining/terminal-yf-canvas-excel-gcal-email/terminal-yf-canvas-excel-gcal-email/evaluation.log)通过 44/53 项，达到[该题的 80% 门槛](../../../.tmp/ms-jsonl8-1224/retry/remaining/terminal-yf-canvas-excel-gcal-email/terminal-yf-canvas-excel-gcal-email/fixture/evaluation/main.py#L627)。[营养研究题](../../../.tmp/ms-jsonl8-1224/retry/remaining/terminal-canvas-howtocook-gsheet-notion-email/terminal-canvas-howtocook-gsheet-notion-email/evaluation.log)通过 64/65 项，`meal_recommendations.json` 顶层为对象，评分器要求数组，未满足[全部通过的条件](../../../.tmp/ms-jsonl8-1224/retry/remaining/terminal-canvas-howtocook-gsheet-notion-email/terminal-canvas-howtocook-gsheet-notion-email/fixture/evaluation/main.py#L784)。

**工具耗时与超时。** Bash 成功率从 85.23% 升至 95.18%，中位耗时从 38.80 秒降至 2.41 秒。子会话发起 1,167 次，成功 1,117 次。两轮均未见沙箱占用拒绝。本轮 378 次原生文件写入中有 373 次成功，未见工作区占用拒绝。7 题观察到跨会话派发区间重叠。62 次 Bash 未成功中有 55 次执行失败、2 次输出无效和 5 次超时。

[超时明细](../../../.tmp/ms-jsonl8-1224/deadlines.csv)中有 4 次进程已启动，退出码为 137。启动前超时由上轮 20 次降至 1 次。迟交统计题的 [`ls` 调用](../../../.tmp/ms-jsonl8-1224/retry/original/canvas-late-submission-gcal/canvas-late-submission-gcal/web.log#L5235)绑定了 653 个输入，写入命令快照时约剩 60 秒，约 72 秒后才记录超时结果。文件时间戳精度为秒，不能据此拆分输入准备、授权复查和等待的耗时。4 道整题超时中有 2 道未发生 Bash 超时。按[请求区间并集](../../../.tmp/ms-jsonl8-1224/runtime.csv)计算，4 题各有约 1,516 至 1,779 秒存在模型请求在途，期间可并行执行工具。

**运行条件。** 运行 `evals.MS-Eval.run --agent personal --no-budget --jobs 4`，两组分别收集和预检。沿用相同英文原题、评分器、MiniMax-M3.1-Flash、动态角色和 8 个活跃子会话上限。正式计划中代码和会话存储插件有变化。首批最多 4 题并发，[6 题中断](../../../.tmp/ms-jsonl8-1224/first/paired.csv)，其中 2 题被限流，4 题耗尽套餐额度。切换凭据后先并行运行 2 道未派发题，再串行补跑 6 道中断题。8 道最新试次均使用 JSONL 存储，未出现 HTTP 429。风险干预题记录了 4 次 HTTP 529。工作树、并发、模型调用和观察窗口有差异，无法据此确定单一改动的贡献或还原历史持锁时长。

**用量和归档。** 最新 8 次试次有 2,336 次模型 HTTP 请求，已知输入 342,108,954 Token、输出 3,482,339 Token，共 345,591,293 Token。缓存读取 303,274,647 Token，占已知输入的 88.65%。有 22 条候选响应缺少用量。含中断的 14 次尝试共 3,297 次请求，已知 427,427,277 Token，151 条候选响应缺少用量。Windows 普通路径遗漏部分深层文件，保留原始清单，另用扩展路径补记 [8,456 个文件的校验和](../../../.tmp/ms-jsonl8-1224/long-paths.sha256)。总表采用扩展路径复核后的剩余组汇总。复核恢复了 3 题的子会话记录，未改变评分或用量。4 道有效评分题中，动态角色和工具装配核验通过 43/90 个子会话。未通过该项核验不能单独证明越权。

[计划](../../../.tmp/ms-jsonl8-1224/plan.md) · [接续条件](../../../.tmp/ms-jsonl8-1224/continuation.md) · [逐题对照](../../../.tmp/ms-jsonl8-1224/paired.csv) · [命令时间线](../../../.tmp/ms-jsonl8-1224/timing.csv) · [工具与配置核对](../../../.tmp/ms-jsonl8-1224/checks.json) · [原组汇总](../../../.tmp/ms-jsonl8-1224/original-final-summary.json) · [剩余组汇总](../../../.tmp/ms-jsonl8-1224/remaining-extended-summary.json)

## personalAgent 共享沙箱八题复验

2026 年 12 月 24 日，重跑[写锁复验](#personalagent-sqlite-写锁十题复验)中超时的全部 8 题。**未再观察到沙箱占用拒绝，8 题仍无有效评分。** 前 4 题达到 1,800 秒上限。后 4 题在提交后 996 至 1,051 秒因 MiniMax 返回 429、套餐额度耗尽（2056）中断，保留评分器对残留产物给出的 0 分，按缺分统计。没有题目提交终答。

沿用英文原题、原评分器和 MiniMax-M3.1-Flash。使用 `evals.MS-Eval.run --agent personal --no-budget --jobs 4`，两组分别收集、预检，每题正式执行一次。动态角色最多同时活跃 8 个，工具并发为 1。与上次相比，正式运行计划仅代码身份不同。所有首轮工具名称和参数一致，5 题的 MCP 终端说明存在可用命令顺序差异。此次运行包含工作树其他改动，模型调用轨迹和实际观察时长有变化。

| 题号 | Bash 占用／调用（前→后） | 写入占用／调用（前→后） | 本轮 Bash 超时 | 本轮终态 |
| --- | ---: | ---: | ---: | --- |
| canvas-grade-equity-excel-word-gcal | 2/28 → 0/46 | 2/6 → 0/1 | 1 | 超时 |
| canvas-grade-summary | 17/78 → 0/98 | 未调用 → 未调用 | 0 | 超时 |
| canvas-grades-gsheet-pdf-email | 15/40 → 未调用 | 11/30 → 0/25 | 0 | 超时 |
| canvas-grade-distribution-gform | 3/23 → 0/51 | 0/2 → 未调用 | 25 | 超时 |
| terminal-yf-canvas-excel-gcal-email | 18/58 → 0/37 | 未调用 → 0/3 | 3 | 额度耗尽 |
| canvas-at-risk-intervention | 9/39 → 0/30 | 0/3 → 0/33 | 0 | 额度耗尽 |
| terminal-canvas-howtocook-gsheet-notion-email | 45/93 → 0/33 | 2/9 → 0/1 | 0 | 额度耗尽 |
| canvas-late-submission-gcal | 20/51 → 0/57 | 6/17 → 未调用 | 0 | 额度耗尽 |
| **合计** | **129/410 → 0/352** | **21/67 → 0/63** | **29** | **8 题缺分** |

**执行边界。** 352 次原生 Bash 中子级发起 294 次，共 300 次成功。63 次原生写入全部成功。6 题观察到不同会话的 Bash 派发区间重叠。以归档命令文件的下一整秒至结果文件记录的整秒保守估计，计入输入准备、进程执行和落盘。该区间不能确定子进程实际同时运行的时长。8 个会话库通过完整性与外键检查，均未发现 SQLite 写锁异常。

**仍需区分的失败。** Bash 回执中 `deadline` 从 9 次增至 29 次，25 次集中在成绩分布题。两次都用满 30 分钟的 4 题，Bash 工具耗时中位数从 37.78 秒变为 39.27 秒。不能由占用消失推断整题提速。另有 1 次子级调用返回 [`sandbox_policy_changed`](../../../.tmp/ms-sandbox8-1224/remaining/terminal-yf-canvas-excel-gcal-email/terminal-yf-canvas-excel-gcal-email/web.log#L1093)，回执在首次额度错误后出现，执行耗时为 0，未发现启动记录。现有回执无法区分授权失效与策略快照变化。

**用量。** 8 题共 855 次模型 HTTP 请求，已知输入 72,768,919 Token、输出 1,020,237 Token，共 73,789,156 Token。缓存读取 62,437,800 Token，占已知输入的 85.80%。正式汇总按候选响应计有 24 条缺用量。上次同题共 748 次请求、68,097,106 个已知 Token。整题有效评分配对数为 0。

[复验计划](../../../.tmp/ms-sandbox8-1224/plan.md) · [逐题对照](../../../.tmp/ms-sandbox8-1224/paired.csv) · [Bash 回执明细](../../../.tmp/ms-sandbox8-1224/current-bash.csv) · [工具与终态核对](../../../.tmp/ms-sandbox8-1224/checks.json) · [运行时长](../../../.tmp/ms-sandbox8-1224/runtime.csv) · [原组汇总](../../../.tmp/ms-sandbox8-1224/original-summary.json) · [剩余组汇总](../../../.tmp/ms-sandbox8-1224/remaining-summary.json)

## Deep Agents 营养研究题与文件冲突诊断

2026 年 12 月 24 日，LangChain Deep Agents 0.7.53 在 `terminal-canvas-howtocook-gsheet-notion-email` 上取得**有效零分**。达到 Token 停止阈值后没有终答，[上游检查](../../../.tmp/ms-da-nutrition-1224/run/terminal-canvas-howtocook-gsheet-notion-email/evaluation.log)通过 0/8 项。工作区缺少 Excel、两份 JSON 和研究摘要，评分器也没有找到指定的 Google Sheet、Notion 数据库和两封邮件。独立双成员诊断保留了两份同名交付，但没有观察到两个计时进程同时运行。

**正式题。** 复用 [MS-11 评测入口](../../../evals/MS-Eval/README.md#deep-agents-单题诊断)，使用 `evals.MS-Eval.run --agent deepagents --cohort remaining --jobs 1`，按题号收集、预检和正式运行一次。与 DSH Agent Team 复验的题面、预处理、服务名、题目配置及评分器摘要一致。模型为 MiniMax-M3.1-Flash。执行图并发参数为 2，单次最多输出 32,768 Token，整树最多 160 次请求，达到 800 万已报 Token 后停止新请求，限时 1,800 秒。实跑 1,008.55 秒，85 个 HTTP 请求中有 1 次读取超时，已知用量为 8,115,140 Token。预算、文件系统和终端入口与其他配置有差异。

**文件访问。** [85 次实发请求](../../../.tmp/ms-da-nutrition-1224/run-audit.json)都声明了 `task`，模型没有委派。61 次 MCP 终端调用未见 `sandbox_busy`。内置文件工具使用内存草稿，MCP 工具访问交付卷。模型先用内置工具读取 3 份题目材料失败，随后通过 [MCP 读取成功](../../../.tmp/ms-da-nutrition-1224/run/terminal-canvas-howtocook-gsheet-notion-email/sdk/0006.http.request.json)。反过来，内置工具报告已写入 `_env_check.py`，但[终端找不到该脚本](../../../.tmp/ms-da-nutrition-1224/run/terminal-canvas-howtocook-gsheet-notion-email/sdk/0011.http.request.json)。Canvas 的大结果被转存至 `/large_tool_results/` 后，[内置读取成功](../../../.tmp/ms-da-nutrition-1224/run/terminal-canvas-howtocook-gsheet-notion-email/sdk/0045.http.request.json)，[通过 MCP 移动到交付卷被拒](../../../.tmp/ms-da-nutrition-1224/run/terminal-canvas-howtocook-gsheet-notion-email/sdk/0050.http.request.json)。模型多次检查目录、尝试转移数据，预算耗尽时仍未生成所需文件。该轨迹无法验证并发冲突恢复。

**独立双成员诊断。** 另用[同一适配器与真实模型](../../../.tmp/ms-da-nutrition-1224/probe.py)，只开放 Gym 的文件和终端服务。在新工作区明确要求两个成员并行追加署名、保留同名文件的两个版本并各做一次计时作业。两个 `task` 的[调用区间重叠 86.37 秒](../../../.tmp/ms-da-nutrition-1224/probe-audit.json)。BETA [独占创建](../../../.tmp/ms-da-nutrition-1224/probe/tools.jsonl#L49)了 `summary.txt`。ALPHA 的[脚本](../../../.tmp/ms-da-nutrition-1224/probe/tools.jsonl#L75)捕获 `FileExistsError`，改写到 `summary_ALPHA.txt`，[回执](../../../.tmp/ms-da-nutrition-1224/probe/sdk/0029.http.request.json)与[归档文件](../../../.tmp/ms-da-nutrition-1224/probe/observations.json)一致。原文和两条署名均保留。两个计时作业相隔 17.27 秒。诊断另耗 287,829 Token，不计入正式题。

**适用范围。** 保留两份结果依赖模型选择独占创建和改名。Deep Agents 的[默认内存后端](../../../.tmp/ms-deepagents-1217/venv/Lib/site-packages/deepagents/backends/state.py#L206)允许覆盖，[同键合并](../../../.tmp/ms-deepagents-1217/venv/Lib/site-packages/deepagents/middleware/filesystem.py#L1401)也会采用后写值。交付卷走另一条路径，Gym 的[终端服务](../../../.tmp/ms-pa-1217-2109/upstream/toolathlon_gym/local_servers/cli-mcp-server/src/cli_mcp_server/server.py#L591)在异步处理函数内同步执行命令。不能据此认定框架能自动防止覆盖或解决 personalAgent 的共享沙箱争用。

总表还计入同配置的[课程成绩汇总题最近一次运行](../../../.tmp/ms-deepagents-1217/retry/canvas-grade-summary/report.json)，该题因模型请求超时缺分。两题取各自所属组的镜像和运行版本。

[计划](../../../.tmp/ms-da-nutrition-1224/plan.md) · [正式汇总](../../../.tmp/ms-da-nutrition-1224/summary.json) · [两题统计](../../../.tmp/ms-da-nutrition-1224/coverage.json) · [诊断题面](../../../.tmp/ms-da-nutrition-1224/probe/question.txt) · [源码摘要](../../../.tmp/ms-da-nutrition-1224/source-digests.json) · [校验清单](../../../.tmp/ms-da-nutrition-1224/checksums.sha256)

## DSH Agent Team 营养研究题复验

2026 年 12 月 23 日，`terminal-canvas-howtocook-gsheet-notion-email` **因模型套餐额度耗尽而缺分**。第 29 分钟起出现 [HTTP 429，错误码 2056](../../../.tmp/ms-dsh-team-1223/run/terminal-canvas-howtocook-gsheet-notion-email/events.jsonl#L3313)。最后一个子会话的 [600 秒等待](../../../.tmp/ms-dsh-team-1223/run/terminal-canvas-howtocook-gsheet-notion-email/events.jsonl#L3229)结束后，Lead 再次收到 [429](../../../.tmp/ms-dsh-team-1223/run/terminal-canvas-howtocook-gsheet-notion-email/events.jsonl#L3407)，没有终答。采集共 2,293.27 秒，未触及 90 分钟上限。[同配置复查](../../../.tmp/ms-dsh-team-1223/availability-after.json)仍返回 429，未追加试次。

**交付检查。** [原评分器](../../../.tmp/ms-dsh-team-1223/run/terminal-canvas-howtocook-gsheet-notion-email/evaluation.log#L24)检查中断时的交付物，65 项通过 63 项，原始二元分为 0。[汇总](../../../.tmp/ms-dsh-team-1223/summary.json)将异常终止记为无有效评分。两处失败都在 Excel 的 `Meal_Plans.Recommended_Meals`。生成脚本按中、低参与度分别选了早餐和早午餐，写入单元格时只拼接了菜名。[评分器](../../../.tmp/ms-pa-1217-2109/upstream/toolathlon_gym/tasks/finalpool/terminal-canvas-howtocook-gsheet-notion-email/evaluation/main.py#L415)要求中档出现 `breakfast` 或“早餐”，低档出现 `lunch` 或“午餐”。Google Sheet、Notion 和两封邮件的检查均通过。

**协作。** [会话核验](../../../.tmp/ms-dsh-team-1223/run/terminal-canvas-howtocook-gsheet-notion-email/role-audit.json)确认开启 Agent Team，Lead 与 11 个子会话均无专业预设。11 个子会话都有 `send_message`。6 个成员向 Lead 发送 9 条消息，Lead 向成员发送 3 条，成员间发送 1 条，[13 条均匹配送达回执和接收事件](../../../.tmp/ms-dsh-team-1223/messages.csv)。例如 `lms-data` 遇到子会话深度限制后[请求增派成员](../../../.tmp/ms-dsh-team-1223/run/terminal-canvas-howtocook-gsheet-notion-email/events.jsonl#L498)，Lead [收到消息](../../../.tmp/ms-dsh-team-1223/run/terminal-canvas-howtocook-gsheet-notion-email/events.jsonl#L509)后启动 5 个同级成员并[回复分工](../../../.tmp/ms-dsh-team-1223/run/terminal-canvas-howtocook-gsheet-notion-email/events.jsonl#L609)。[共享任务板](../../../.tmp/ms-dsh-team-1223/board-events.csv)最终有 4 项完成、1 项进行中、9 项待办。任务板更新有 1 次版本过期、2 次任务 ID 错误。

**并发与资源。** [83 次原生 Bash 调用](../../../.tmp/ms-dsh-team-1223/shell-results.csv)中，Lead 8 次，子会话 75 次，未出现 `sandbox_busy`。5 对跨会话调用的时间区间重叠，其中 2 对有[两组 Bash 进程同时运行的快照](../../../.tmp/ms-dsh-team-1223/run-overlap.jsonl)。另 3 对中，新调用均因 [`bwrap EAGAIN`](../../../.tmp/ms-dsh-team-1223/run/terminal-canvas-howtocook-gsheet-notion-email/events.jsonl#L1183) 未能启动。还观察到 2 次 [Bash 派生进程遇阻](../../../.tmp/ms-dsh-team-1223/run/terminal-canvas-howtocook-gsheet-notion-email/events.jsonl#L1220)、24 次 [bwrap 无法派生进程](../../../.tmp/ms-dsh-team-1223/run/terminal-canvas-howtocook-gsheet-notion-email/events.jsonl#L1230)和 5 次提权请求被拒。随后 Lead 和 8 个成员通过 MCP 终端取得过退出码 0。已记录的文件写入未发现跨会话同路径覆盖，无法排除命令内部写入。

[6 次容器采样](../../../.tmp/ms-dsh-team-1223/docker-stats.jsonl)均显示进程与线程合计 62，[上限为 64](../../../evals/deepseek_runtime.py#L117)，未见 OOM。采样晚于首次失败，尚不能确定出错瞬间的计数或资源占用来源。原生 Bash 在后续尝试中没有恢复。工具层的资源不足与最终模型额度中断分别记录。

**运行范围。** 采用[隔离评测副本](../../../.tmp/ms-dsh-team-1223/interface.patch)，以 `launch.py check` 和 `launch.py formal` 收集、预检并运行 1 次。沿用上次同题的题面、评分器、DSH SDK `9e7a0955`、镜像 `659d087d4810` 和 MiniMax-M3.1-Flash，单题串行。全树共 530 个模型步骤，输入 119,862,970 Token（含缓存读取 116,137,306），输出 743,123 Token。两次均因额度中断，不能据此判断两种模式的通过率差异。

[复验计划](../../../.tmp/ms-dsh-team-1223/plan.md) · [实验入口](../../../.tmp/ms-dsh-team-1223/launch.py) · [事件统计](../../../.tmp/ms-dsh-team-1223/audit.json) · [评分状态](../../../.tmp/ms-dsh-team-1223/run/terminal-canvas-howtocook-gsheet-notion-email/report.json) · [校验清单](../../../.tmp/ms-dsh-team-1223/checksums.sha256)

## DSH 原生 Bash 三题复验

2026 年 12 月 23 日，在[此前两端均超时的 3 题](../../../.tmp/ms-dsh-bash3-1223/cases.json)上，DSH 实际调用原生 Bash 43 次，均有回执，未见 `sandbox_busy`。**正式题未观察到不同会话的 Bash 调用时间重叠。** 独立诊断证实两个子会话能并发执行 Bash，写同一路径时发生了覆盖。正式题还出现了原生写入后 MCP 无权读取的问题。

使用 `evals.MS-Eval.run --agent deepseek --cohort remaining --jobs 3`，按题号收集、预检、各运行一次。采用 [MS-26 原生工具](../../../evals/MS-Eval/README.md#ms-26-bash-与文件读写)，DSH 0.2.3-alpha.4，SDK `9e7a0955`，镜像 `659d087d4810`，英文原题与 MiniMax-M3.1-Flash。单题等待上限从历史 30 分钟调整为当前 90 分钟，3 题都在前 30 分钟内因模型服务返回 429 中断。评分器对残留产物给出的 0 分保留在原报告，均按缺分统计。套餐额度未恢复，未追加正式试次。本批共 500 个模型步骤、84,132,089 个已知 Token。

| 题目 | 主会话 Bash | 子会话 Bash | 调用耗时中位数 | 采集秒数 | 最终中断 |
| --- | ---: | ---: | ---: | ---: | --- |
| [课程成绩与 Google Sheet](../../../.tmp/ms-dsh-bash3-1223/run/canvas-grades-gsheet-pdf-email/events.jsonl#L1358) | 13 | 12 | 95 毫秒 | 287.92 | 速率限制 |
| [学业风险干预](../../../.tmp/ms-dsh-bash3-1223/run/canvas-at-risk-intervention/events.jsonl#L1053) | 7 | 0 | 202 毫秒 | 1,042.25 | 套餐额度耗尽 |
| [营养与学业研究](../../../.tmp/ms-dsh-bash3-1223/run/terminal-canvas-howtocook-gsheet-notion-email/events.jsonl#L1743) | 11 | 0 | 96 毫秒 | 1,011.45 | 套餐额度耗尽 |

**正式运行。** 42 个子会话中，40 个为数据分析角色，1 个为网页研究角色，只有 1 个使用了具备 Bash 权限的 `office-report-builder`。按会话和调用 ID 匹配 `tool/call` 至 `tool/result`，中位数 102 毫秒，最长 1.411 秒。一次列目录返回[退出码 2](../../../.tmp/ms-dsh-bash3-1223/run/canvas-grades-gsheet-pdf-email/events.jsonl#L112)，其余没有非零退出码标记。工具授权、调用负载和计时边界与 personalAgent 不同，不能按耗时比值推断性能优势。

**文件权限。** 营养研究题的主会话用原生 `write` [写入 CSV](../../../.tmp/ms-dsh-bash3-1223/run/terminal-canvas-howtocook-gsheet-notion-email/events.jsonl#L738)。3 个子会话通过 MCP 读取 5 个 CSV，共收到 6 次 [`EACCES`](../../../.tmp/ms-dsh-bash3-1223/run/terminal-canvas-howtocook-gsheet-notion-email/events.jsonl#L1356)。归档中这 5 个文件的属主均为 UID 65534，权限为 `0600`。原生工具与 MCP 文件服务[使用不同身份](../../../evals/MS-Eval/gym.py#L127)。5 个文件随后均有原生 `read` 成功记录，其中 4 个由[同一子会话切换工具后读到](../../../.tmp/ms-dsh-bash3-1223/run/terminal-canvas-howtocook-gsheet-notion-email/events.jsonl#L1385)。中断终因仍为模型服务错误。

**独立并发诊断。** 在新工作区使用同一镜像和角色配置，由[本地固定响应](../../../.tmp/ms-dsh-bash3-1223/diagnostic.py)驱动两个真实 `office-report-builder` 子会话。两个 Bash 命令内的 Python 进程按单调时钟测得约 618 毫秒重叠。各写独立文件时两份内容均保留。两边先读取同一文件的初始空状态，再依次整文件写入，两次命令都成功，最终[只留下后写的内容](../../../.tmp/ms-dsh-bash3-1223/probe/diagnostic.json)。另一次受控失败的[下一次模型请求](../../../.tmp/ms-dsh-bash3-1223/probe/wire-8.json)包含标准错误和退出码 7。该诊断只验证工具执行与反馈，未计入成绩，不能据此判定正式题发生了同名覆盖。

[复验计划](../../../.tmp/ms-dsh-bash3-1223/plan.md) · [正式汇总](../../../.tmp/ms-dsh-bash3-1223/summary.json) · [Bash 明细](../../../.tmp/ms-dsh-bash3-1223/bash.csv) · [文件与中断证据](../../../.tmp/ms-dsh-bash3-1223/file-audit.json) · [并发诊断事件](../../../.tmp/ms-dsh-bash3-1223/probe/events.jsonl#L42)

## personalAgent SQLite 写锁十题复验

2026 年 12 月 23 日，按[事先选定的 10 题](../../../.tmp/ms-sqlite10-1223/plan.md)各跑一次。**此前 10 题共 186 行 `database is locked`，本轮 0 行。** 逐题读取含 WAL 的会话库副本，10 个库的完整性与外键检查全部通过。8 题实际启动子会话，其中 7 题有多个子会话的模型请求在时间上重叠。两道取得评分的题均未委派，不能单独证明并发写入已恢复。

本轮 **1 题通过、1 题有效零分、8 题超时缺分**。上次 7 题超时中，6 题仍超时，财务审计题取得零分。上次 3 题零分中，测验表现题通过，成绩公平性和学业风险干预两题超时。表中“回传”统计主会话收到成功通知的激活数与已接受激活数。“沙箱忙”只计 Bash 回执中的 `sandbox_busy`。

| 题目 | 上次 | 本轮 | 写锁日志行（前→后） | 回传 | 沙箱忙 | 交付与阻塞 |
| --- | --- | --- | ---: | ---: | ---: | --- |
| [canvas-quiz-performance-excel](../../../.tmp/ms-sqlite10-1223/original/canvas-quiz-performance-excel/canvas-quiz-performance-excel/evaluation.log) | 零分 | 通过 | 17→0 | 无委派 | 0 | 39/39 项通过，工作簿、邮件和终答均已提交，本轮未委派 |
| [financial-audit-cross-system-reconciliation](../../../.tmp/ms-sqlite10-1223/remaining/financial-audit-cross-system-reconciliation/financial-audit-cross-system-reconciliation/evaluation.log) | 超时 | 零分 | 2→0 | 无委派 | 0 | 6/10 项通过。评分器只查根目录，未识别 audit/ 下两份报告 |
| [canvas-grade-equity-excel-word-gcal](../../../.tmp/ms-sqlite10-1223/remaining/canvas-grade-equity-excel-word-gcal/canvas-grade-equity-excel-word-gcal/report.json) | 零分 | 超时 | 4→0 | 0/6 | 2 | 6 次已接受激活未见成功回传，2 次写入遇工作区忙。未见 Excel、Word 或创建会议的成功回执 |
| [canvas-at-risk-intervention](../../../.tmp/ms-sqlite10-1223/remaining/canvas-at-risk-intervention/canvas-at-risk-intervention/report.json) | 零分 | 超时 | 5→0 | 0/8 | 9 | 仅留 3 份选课数据 TSV，6 次 Bash 超时，未见 `At_Risk_Report.xlsx` 或发信成功回执 |
| [canvas-grade-summary](../../../.tmp/ms-sqlite10-1223/original/canvas-grade-summary/canvas-grade-summary/report.json) | 超时 | 超时 | 12→0 | 2/10 | 17 | 仅留 3 份课程统计 JSON 及部分分数，未见 `Canvas_Grade_Summary.xlsx` |
| [canvas-grade-distribution-gform](../../../.tmp/ms-sqlite10-1223/original/canvas-grade-distribution-gform/canvas-grade-distribution-gform/report.json) | 超时 | 超时 | 36→0 | 0/6 | 3 | 2 次启动角色、1 次等待和 3 次发消息超时。表单与邮件有成功回执，未见 `Grade_Distribution_Report.xlsx` |
| [canvas-grades-gsheet-pdf-email](../../../.tmp/ms-sqlite10-1223/remaining/canvas-grades-gsheet-pdf-email/canvas-grades-gsheet-pdf-email/report.json) | 超时 | 超时 | 23→0 | 4/11 | 15 | 97 次读取课程成绩成功，11 次写入遇工作区忙。建表成功，未见 `grade_report.json` 或发信成功回执 |
| [canvas-late-submission-gcal](../../../.tmp/ms-sqlite10-1223/original/canvas-late-submission-gcal/canvas-late-submission-gcal/report.json) | 超时 | 超时 | 24→0 | 0/8 | 20 | 185 次按作业读取提交成功，仅留扫描脚本和局部 JSON，未见 `Late_Submissions.xlsx`、创建会议或发信的成功回执 |
| [terminal-canvas-howtocook-gsheet-notion-email](../../../.tmp/ms-sqlite10-1223/remaining/terminal-canvas-howtocook-gsheet-notion-email/terminal-canvas-howtocook-gsheet-notion-email/report.json) | 超时 | 超时 | 33→0 | 3/9 | 45 | 65 次读取学生提交成功，45 次 Bash 返回沙箱忙。留有分段 CSV，未见完整工作簿或发信成功回执 |
| [terminal-yf-canvas-excel-gcal-email](../../../.tmp/ms-sqlite10-1223/remaining/terminal-yf-canvas-excel-gcal-email/terminal-yf-canvas-excel-gcal-email/report.json) | 超时 | 超时 | 30→0 | 1/9 | 18 | 33 次读取学生提交成功，留有三只股票的数据和局部课程探查结果。未见要求的学生分类脚本、市场事件文件和讲义 |

**沙箱占用与反馈。** 8 道超时题的 410 次 Bash 调用中，129 次因沙箱忙未启动，工具调用耗时中位数 41.35 秒，104 次超过 30 秒。另有 21 次文件写入返回工作区忙。当时子会话[使用父会话的工作区身份](../../../src/personal_agent/plugins/sandbox/bash_sandbox/access.py)，并发操作争用同一把独占锁。后续[共享目录并行回放](../../optimization/completed/session-sandbox-policy.md#共享目录并行派发)只验证派发互斥。按调用 ID 匹配到后续请求的 114 次沙箱忙，模型收到的工具消息都显示 `[failed]`，未显示沙箱忙的原因和重试提示。另 15 次没有匹配到后续请求。可核对[一条执行回执](../../../.tmp/ms-sqlite10-1223/remaining/terminal-canvas-howtocook-gsheet-notion-email/terminal-canvas-howtocook-gsheet-notion-email/web.log#L360)、[下一请求的第 13 条消息](../../../.tmp/ms-sqlite10-1223/remaining/terminal-canvas-howtocook-gsheet-notion-email/terminal-canvas-howtocook-gsheet-notion-email/sdk/ee33fb067b574e8eacfe216ca4ad7f20.http.request.json)和 [Bash 回执文本生成逻辑](../../../src/personal_agent/application/bash_execution/models.py#L566)。

**委派与交付。** 主会话接受 67 次激活，从归档中观察到 10 次成功回传。5 题有 42 条[子会话正在处理另一激活](../../../src/personal_agent/orchestration/deferred_tool_access.py#L140)异常，涉及 11 个不同轮次。成绩分布题另有 6 次委派工具超时。迟交统计、营养研究和金融课程三题未见激活冲突，也在采集或整理数据期间用满 30 分钟。未观察到回传的激活无法一概判为执行失败。

**时间边界。** 按模型 HTTP 请求区间取并集，8 道超时题各有约 720 至 1,208 秒未观察到模型请求在途。该时段包含工具执行、调度和等待。日志未单独记录 SQLite 写队列耗时，无法量化其占比。[写锁修复](../../adr/0118-session-transactions.md)后，这些轨迹未复现原异常，仍需分开排查沙箱争用、失败反馈和重复激活。

**财务审计的评分差异。** 原题未限定报告必须放在根目录。上游评分器只在根目录查找 [Excel](../../../.tmp/ms-sqlite10-1223/remaining/financial-audit-cross-system-reconciliation/financial-audit-cross-system-reconciliation/fixture/evaluation/main.py#L64) 和 [Word](../../../.tmp/ms-sqlite10-1223/remaining/financial-audit-cross-system-reconciliation/financial-audit-cross-system-reconciliation/fixture/evaluation/main.py#L138)，选中初始表格 `q1_manual_tracking.xlsx`，漏掉 `audit/` 下的两份报告。原评分中文件检查 4/8，邮件和会议 2/2。[离线复核](../../../.tmp/ms-sqlite10-1223/finance-offline.json)在同一镜像中只将两份原文件的副本放到根目录，触发额外的 Word 内容检查，文件检查 11/11 通过。没有重评外部操作，正式成绩保留 0 分。

**运行记录。** 使用 `1b38372e` 加[当时的工作树差异](../../../.tmp/ms-sqlite10-1223/code.zip)（补丁摘要 `9013e89a`），上游版本 `4c1bbd3d`。运行 `evals.MS-Eval.run --agent personal --no-budget --jobs 4`，逐题指定分组和题号。英文原题、MiniMax-M3.1-Flash、动态角色、工具并发 1、最多 8 个同时活动的子会话、单题 1,800 秒。按 `evals.MS-Eval.summary` 汇总，820 次 HTTP 请求共记录 77,650,525 个已知 Token，另有 8 条用量缺失。此次只复验这 10 题，未做单变量消融。

[逐题前后对照](../../../.tmp/ms-sqlite10-1223/comparison.csv) · [原组 4 题](../../../.tmp/ms-sqlite10-1223/original-summary.json) · [剩余组 6 题](../../../.tmp/ms-sqlite10-1223/remaining-summary.json) · [会话与工具审计](../../../.tmp/ms-sqlite10-1223/audit/) · [Bash 耗时](../../../.tmp/ms-sqlite10-1223/bash-latency.csv) · [请求时间统计](../../../.tmp/ms-sqlite10-1223/runtime.csv)

## personalAgent 17 道读取超时题复验

[17 题首轮复验](../../../.tmp/ms-pa-read17-1222/README.md)取得 5 题通过、4 题有效零分、8 题会话等待超时。4 题因模型额度耗尽换密钥重跑，共执行 21 次。随后电商市场题又单独运行两次，均得 0 分。下表采用最后一次结果，**17 题合计 5 题通过、5 题有效零分、7 题超时**。DSH 沿用历史成绩。题号链接指向 personalAgent 的评分日志或超时报告。

| 题目 | DSH | personalAgent | 终答 | 采集秒数 | HTTP 请求 | 已知 Token | 子会话 |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: |
| [arxiv-survey-presentation](../../../.tmp/ms-pa-read17-1222/original/arxiv-survey-presentation/arxiv-survey-presentation/evaluation.log) | 通过 | 通过 | 是 | 611.50 | 54 | 1,173,595 | 2 |
| [sf-hr-compensation-pdf-notion](../../../.tmp/ms-pa-read17-1222/original/sf-hr-compensation-pdf-notion/sf-hr-compensation-pdf-notion/evaluation.log) | 有效零分 | 通过 | 是 | 292.44 | 24 | 736,959 | 0 |
| [canvas-grade-summary](../../../.tmp/ms-pa-read17-1222/original/canvas-grade-summary-retry1/canvas-grade-summary/report.json) | 有效零分 | 超时 | 否 | — | 119 | 6,125,146 | 未核验 |
| [canvas-grade-distribution-gform](../../../.tmp/ms-pa-read17-1222/original/canvas-grade-distribution-gform/canvas-grade-distribution-gform/report.json) | 有效零分 | 超时 | 否 | — | 83 | 7,884,646 | 8 |
| [canvas-quiz-performance-excel](../../../.tmp/ms-pa-read17-1222/original/canvas-quiz-performance-excel/canvas-quiz-performance-excel/evaluation.log) | 有效零分 | 有效零分 | 否 | 628.70 | 46 | 2,624,440 | 8 |
| [canvas-late-submission-gcal](../../../.tmp/ms-pa-read17-1222/original/canvas-late-submission-gcal/canvas-late-submission-gcal/report.json) | 有效零分 | 超时 | 否 | — | 88 | 6,404,783 | 11 |
| [wc-inventory-gold-repricing](../../../.tmp/ms-pa-read17-1222/fresh/wc-inventory-gold-repricing/wc-inventory-gold-repricing/evaluation.log) | 通过 | 通过 | 是 | 736.09 | 69 | 3,466,169 | 4 |
| [arxiv-reading-plan-excel-gcal-email](../../../.tmp/ms-pa-read17-1222/fresh/arxiv-reading-plan-excel-gcal-email/arxiv-reading-plan-excel-gcal-email/evaluation.log) | 有效零分 | 通过 | 否 | 117.42 | 16 | 438,383 | 0 |
| [ecommerce-market-benchmark](../../../.tmp/ms-pa-market-1222-2152/run/ecommerce-market-benchmark/evaluation.log) | 有效零分 | 有效零分 | 是 | 140.75 | 15 | 1,199,443 | 0 |
| [terminal-yf-canvas-excel-gcal-email](../../../.tmp/ms-pa-read17-1222/remaining/terminal-yf-canvas-excel-gcal-email-retry1/terminal-yf-canvas-excel-gcal-email/report.json) | 通过 | 超时 | 否 | — | 58 | 5,411,219 | 5 |
| [yf-stock-volatility-terminal](../../../.tmp/ms-pa-read17-1222/remaining/yf-stock-volatility-terminal/yf-stock-volatility-terminal/evaluation.log) | 通过 | 有效零分 | 是 | 322.81 | 24 | 2,741,295 | 0 |
| [terminal-canvas-howtocook-gsheet-notion-email](../../../.tmp/ms-pa-read17-1222/remaining/terminal-canvas-howtocook-gsheet-notion-email-retry1/terminal-canvas-howtocook-gsheet-notion-email/report.json) | 缺分 | 超时 | 否 | — | 87 | 6,912,340 | 12 |
| [canvas-grades-gsheet-pdf-email](../../../.tmp/ms-pa-read17-1222/remaining/canvas-grades-gsheet-pdf-email/canvas-grades-gsheet-pdf-email/report.json) | 缺分 | 超时 | 否 | — | 108 | 5,812,238 | 18 |
| [terminal-canvas-gform-gcal-excel-email](../../../.tmp/ms-pa-read17-1222/remaining/terminal-canvas-gform-gcal-excel-email/terminal-canvas-gform-gcal-excel-email/evaluation.log) | 缺分 | 有效零分 | 否 | 708.58 | 37 | 8,196,160 | 5 |
| [yf-portfolio-stress-test-excel-word-gcal](../../../.tmp/ms-pa-read17-1222/remaining/yf-portfolio-stress-test-excel-word-gcal/yf-portfolio-stress-test-excel-word-gcal/evaluation.log) | 通过 | 通过 | 是 | 368.44 | 25 | 4,360,553 | 0 |
| [financial-audit-cross-system-reconciliation](../../../.tmp/ms-pa-read17-1222/remaining/financial-audit-cross-system-reconciliation/financial-audit-cross-system-reconciliation/report.json) | 有效零分 | 超时 | 否 | — | 63 | 7,563,498 | 2 |
| [canvas-at-risk-intervention](../../../.tmp/ms-pa-read17-1222/remaining/canvas-at-risk-intervention/canvas-at-risk-intervention/evaluation.log) | 缺分 | 有效零分 | 否 | 1363.59 | 94 | 8,433,740 | 9 |

**电商市场题的评分差异。** `ecommerce-market-benchmark` 的[前一次单题复验](../../../.tmp/ms-pa-market-1222-2057/summary.json)采集耗时 1,514.89 秒，发出 56 次请求，创建 1 个子会话。[最新一次](../../../.tmp/ms-pa-market-1222-2152/summary.json)由主会话独立生成 [Excel 工作簿](../../../.tmp/ms-pa-market-1222-2152/Market_Benchmark_Report.xlsx)，提交至终答约 116.37 秒，采集耗时 140.75 秒。两次成绩均保留在原归档，总表只计最新一次。

[题面](../../../.tmp/ms-pa-market-1222-2152/run/ecommerce-market-benchmark/question.txt#L5)要求按上海时区归月。[独立复算](../../../.tmp/ms-pa-market-1222-2152/timezone-audit.json)核对了 150 笔订单，其中 72 笔已完成。工作簿的 12 个月订单数和营收均符合题面。订单 `#50` 的 150.92 美元按上海时间归入 12 月，[评分器](../../../.tmp/ms-pa-market-1222-2152/run/ecommerce-market-benchmark/fixture/evaluation/main.py#L44)的期望值则与按 UTC 归入 11 月一致。行情和汇总检查通过，月营收检查未通过，按上游规则计有效零分。

**委派与用量核验。** 新增有效评分题共创建 28 个动态子会话，原审计确认 1 个的角色与工具装配一致。其余 27 个未通过该项核验，不能仅据此判定发生越权调用。超时题 `canvas-grade-summary` 的[会话数据库完整性检查失败](../../../.tmp/ms-pa-read17-1222/original-summary.log)，仅按运行报告和请求记录计入超时及已知用量，子会话数留空。17 题最新记录合计 79,484,607 个已知 Token，另有 34 条响应缺少用量。

[复验计划](../../../.tmp/ms-pa-read17-1222/plan.md) · [原组 5 题核验](../../../.tmp/ms-pa-read17-1222/original-verified-summary.json) · [新组 3 题核验](../../../.tmp/ms-pa-read17-1222/fresh-summary.json) · [剩余组 8 题核验](../../../.tmp/ms-pa-read17-1222/remaining-summary.json) · [电商题最新复验计划](../../../.tmp/ms-pa-market-1222-2152/plan.md)

## personalAgent 两道超时题复测

[上次四题复跑](../../../.tmp/ms-pa-role-four-1221/results.csv)中仍超时的两题本次均返回终答且通过评分。两题的 DSH 历史记录仍缺分，因此共同评分题数保持 128。按[运行计划](../../../.tmp/ms-pa-native-two-1222/plan.md)，只重跑 personalAgent，沿用 MiniMax-M3.1-Flash、30 分钟观察窗和无预算插件配置。两题各运行一次，未做单项消融。

| 题目与上游评分 | 检查通过 | 提交至终答 | 采集耗时 | 模型请求 | 已知 Token | 子会话 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [canvas-quiz-performance-gcal-gform](../../../.tmp/ms-pa-native-two-1222/fresh/canvas-quiz-performance-gcal-gform/evaluation.log) | 59/59 | 172.82 秒 | 206.16 秒 | 25 | 2,145,731 | 0 |
| [pw-wc-review-analysis-excel-notion](../../../.tmp/ms-pa-native-two-1222/remaining/pw-wc-review-analysis-excel-notion/evaluation.log) | 55/55 | 482.44 秒 | 514.03 秒 | 41 | 3,497,893 | 1 |

Canvas 题由主会话通过 Bash 读取 CSV 并计算统计值。环境缺少 `openpyxl`，Bash 直接覆盖 Excel 工具生成的文件时也遇到权限拒绝。主会话最终用 Python 标准库重新生成工作簿，表单、日历和邮件均通过检查。商品评论题[首次导航回执](../../../.tmp/ms-pa-native-two-1222/remaining/pw-wc-review-analysis-excel-notion/sdk/fc0346bf97694b4d89609acc3bdab193.http.request.json)覆盖 8 件商品，全程导航 1 次。子会话查询 WooCommerce 并成功回传，主会话用 Bash 写入并执行 `review_analyzer.py`。

提交至终答按提交记录和会话空闲回执的落盘时间估算。采集耗时沿用总表口径，含宿主启停。模型请求和用量包含子会话。[新组复测](../../../.tmp/ms-pa-native-two-1222/fresh-summary.json) · [剩余组复测](../../../.tmp/ms-pa-native-two-1222/remaining-summary.json) · [逐题调用及委派](../../../.tmp/ms-pa-native-two-1222/outcome.json)

## DSH 未运行的 116 题

MS-23 共 80 题通过，23 题有效零分，13 题等待超时。按全部 116 题计算，通过率为 68.97%。按取得有效评分的 103 题计算，通过率为 77.67%。

MS-23 依据[历史清单与本轮选题](../../../.tmp/ms-dsh-116/selection.json)排除已运行的 50 个题号，保留新组 50 题和剩余组 66 题。只运行 DSH，未重跑 personalAgent。使用与 MS-22 相同的工具环境代码，按题组选择镜像，工作区、模拟服务与上游评分均逐题隔离。

[运行计划](../../../.tmp/ms-dsh-116/plan.md)沿用 MiniMax-M3.1-Flash、DSH 运行镜像 `0.2.3-alpha.4` 和七种预设。独立评测快照将 DSH 的 SDK 等待时间设为 1,800 秒，未改主工作区的 90 分钟默认值。最多同时运行 3 题，每个会话的工具并发上限为 1。保留原生子会话并发和单次输出设置，不加载整树预算插件。

- **13 题缺分。** 新组 4 题、剩余组 9 题的 `session/wait` 达到 30 分钟上限，均未取得有效评分。题号见[超时清单](../../../.tmp/ms-dsh-116/audit.json)。
- **79 题通过且有终答。** 103 道有效评分题中 102 题提交终答。另 1 题 [howtocook-scholarly-health-study](../../../.tmp/ms-dsh-116/fresh1/howtocook-scholarly-health-study/report.json) 以 `max-tokens` 结束，交付物通过评分，主会话没有终答。
- **22 题因模型服务中断而补跑。** 共 138 次尝试。仅补跑受额度、限流或服务过载影响的题，每题补跑一次，保留所有有效零分和等待超时。最终没有因服务中断而缺分的题。

从北京时间 2026 年 12 月 20 日 22:49 至 21 日 15:51，含等待额度恢复共约 17 小时 2 分钟。按每题最后一次记录汇总，共 12,849 个模型步骤、1,266,260,887 个已知 Token。计入全部尝试共 14,566 个模型步骤，已知输入 1,573,469,367、输出 20,217,497 Token，合计 1,593,686,864 Token，其中缓存读取 1,490,314,258 Token。另有 30 条记录缺少用量，实际费用未知。

[逐题结果](../../../.tmp/ms-dsh-116/cases.csv) · [新组汇总](../../../.tmp/ms-dsh-116/fresh-summary.json) · [剩余组汇总](../../../.tmp/ms-dsh-116/remaining-summary.json) · [隔离检查](../../../.tmp/ms-dsh-116/isolation.json) · [归档校验](../../../.tmp/ms-dsh-116/final.sha256)

## personalAgent 剩余 66 题

[MS-22 运行方案](../../../evals/MS-Eval/README.md#ms-22-剩余-66-题)排除原组和新组的 100 个题号。2 道不依赖终端的题各有 1 题通过、1 题零分。64 道声明终端的题中 40 题通过、7 题零分、17 题缺分。题目要求与环境同时变化，无法从分组成绩推断终端对通过率的影响。

| 上游标签 | 计划 | 有委派 | 有效评分 | 通过 | 零分 | 缺分 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 需要子智能体 | 45 | 22 | 33 | 26 | 7 | 12 |
| 无需子智能体 | 21 | 6 | 16 | 15 | 1 | 5 |
| 合计 | 66 | 28 | 49 | 41 | 8 | 17 |

- **16 题用满观察窗。** 从 Web 提交到停止信号相隔 1,800 至 1,802 秒。报告中 2 题为 `TimeoutError`、10 题为 `ReadTimeout`、4 题为退出时未正常关闭。这些题没有有效评分，未因超时重跑。
- **1 题模型服务中断。** `terminal-sf-wc-yf-excel-ppt` 首次遇到 TLS 连接错误，后两次均收到 `Internal server error`。评分器给中断后遗留的文件记了 0 分，运行没有正常结束，因此保留原分并列为缺分。
- **2 题取得评分但没有终答。** `wc-tax-compliance-excel-gcal-gform` 通过，`canvas-scholarly-curriculum-review` 零分。两题均以 `limitation` 结束。其余 47 道有效评分题均有终答。

本批使用移除翻译限制后的 personalAgent 快照、英文 Web 入口、默认子会话并发上限 8、工具并发 1，无预算插件。66 题首个模型请求均使用 MiniMax-M3.1-Flash、adaptive 和 medium，未显式设置单次输出上限。单题观察窗为 30 分钟，峰值并发 4 题。2026 年 12 月 20 日北京时间 14:04 至 21:06，含中断和恢复共约 7 小时 2 分钟。

66 题各取最后一次记录，共 5,381 个 HTTP 请求，已知用量 568,563,776 Token。计入中断及补跑共 74 次尝试、6,148 个 HTTP 请求，已知输入 692,218,967、输出 8,073,566 Token，合计 700,292,533 Token，其中缓存读取 653,346,400 Token。另有 44 条记录缺少用量，实际费用未知。

首批服务连接中断后，7 道技术失败题重新运行，其中 1 道又因服务内部错误补跑一次。第二批第 18 题达到观察上限后，Windows 无法读取其工作区的 Linux 符号链接，批次归档中断。[恢复记录](../../../.tmp/ms-remaining-66/recovered/provenance.json)保留 8 份原始逐题报告的摘要，原件仍在 `run2`。第 18 题的 20 个链接按原样打包。从第 26 题起使用独立 Docker 卷和 `workspace.tar` 保存终端工作区，产品源码和评分器保持不变。

[题目清单](../../../.tmp/ms-remaining-66/selection.json) · [逐题结果](../../../.tmp/ms-remaining-66/cases.csv) · [正式汇总](../../../.tmp/ms-remaining-66/summary.json) · [覆盖与配置核对](../../../.tmp/ms-remaining-66/audit.json) · [归档校验](../../../.tmp/ms-remaining-66/final.sha256)

## personalAgent 新题验证

[MS-21 抽样与验收](../../../evals/MS-Eval/README.md#ms-21-未验证的-50-题)固定了 [50 道新题](../../../.tmp/ms-fresh-50/selection.json)。在 oracle166 中排除历史 50 题和需要终端的 64 道未测题，对其余 52 题按题号的 SHA-256 升序取前 50 题。未根据结果换题。本次只运行 personalAgent，覆盖 23 类服务，不含终端任务。

沿用 MS-20 产品快照、英文 Web 入口、MiniMax-M3.1-Flash、默认子会话并发上限 8、工具并发 1，无预算插件。Web 观察窗和子任务截止均为 1,800 秒，实际同时最多 4 题。38 题发出了模型请求，首请求均使用 adaptive 和 medium，未显式指定输出上限。总历时约 3 小时 38 分钟，含首题环境故障和清理。

| 上游标签 | 计划 | 有委派 | 有效评分 | 通过 | 零分 | 缺分 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 需委派 | 24 | 10 | 14 | 12 | 2 | 10 |
| 无需委派 | 26 | 4 | 16 | 11 | 5 | 10 |
| 合计 | 50 | 14 | 30 | 23 | 7 | 20 |

### 新题缺分的两个阶段

- **12 题在请求前中断。** 5 题首先在 [12306 的日期描述](../../../.tmp/ms-fresh-50/run2/12306-howtocook-team-trip-catering-excel-gcal/web.log)报错，7 题首先在 [HowToCook 的菜谱描述](../../../.tmp/ms-fresh-50/run5/howtocook-scholarly-health-study/web.log)报错。Web 已登记工具，构造模型请求时 `project_tool_action` 对上游中文描述调用 `localize_metadata`，抛出 `Missing en schema metadata translation`。直到观察窗结束仍未发出模型请求。这 12 题占缺分的 60%。
- **8 题已发出请求。** 每题 30 至 139 次，共 799 次。第 9、18、31、35、48 题最终记录为读取超时，第 6、14、50 题记录为 Web 进程未正常关闭。提交至退出约 1,806 至 1,953 秒，包含清理。3 道网页题均收到本地页面回执。上述退出状态不能单独解释耗时原因。

### 外部工具翻译错误修复后复测

[移除外部工具翻译限制](../../adr/0120-tool-declarations.md#td-4-外部工具原文)后，原先阻塞的 12 题全部提交终答并取得有效评分，**11 题通过（91.67%），1 题零分**。首轮第 2、7 题均通过。本次补跑其余 10 题，9 题通过，耗时约 9 分 30 秒。两次运行除题目清单外，代码、模型、镜像与配置一致。保留每题 30 分钟的观察窗，四路并行，无预算插件。原 MS-21 成绩保持不变。

[逐题审计](../../../.tmp/ms-mcp-rerun-1220/audit.json)确认 12 题的首请求都收到 HTTP 200，工具集与各自授权清单一致。13 项不同的中文工具说明和输入参数均保留原文，未复现翻译异常。两次合计 453 次模型请求，已知输入 29,628,126、输出 247,562 Token，1 条候选响应缺少用量。其中本次补跑 289 次模型请求，已知用量 19,197,258 Token。

唯一零分为第 36 题 `12306-yf-investor-roadshow-excel-ppt-email`。[官方评分](../../../.tmp/ms-mcp-rerun-1220/run1/12306-yf-investor-roadshow-excel-ppt-email/evaluation.log)通过 42/44 项检查。[评分器](../../../.tmp/ms-mcp-rerun-1220/run1/12306-yf-investor-roadshow-excel-ppt-email/fixture/evaluation/main.py#L576)按指标名与年份匹配。提交表在 `Financial_Highlights` 使用 `Total Revenue`，参考表使用 `Revenue`，导致 2024、2025 年的两行未能匹配。

[补跑计划](../../../.tmp/ms-mcp-rerun-1220/run1/plan.json) · [12 题汇总](../../../.tmp/ms-mcp-rerun-1220/summary.json) · [逐题结果](../../../.tmp/ms-mcp-rerun-1220/cases.csv) · [封存清单](../../../.tmp/ms-mcp-rerun-1220/final.sha256)

### 新题有效零分的评分依据

题号顺序见[逐题清单](../../../.tmp/ms-fresh-50/cases.csv)。下表列出每题至少一项未通过的上游检查，完整判断见各行评分日志。

| 序号 | 任务及评分日志 | 未通过的检查 |
| ---: | --- | --- |
| 3 | [视频技术报告](../../../.tmp/ms-fresh-50/run2/yt-fireship-tech-report-excel-notion/evaluation.log) | `Topic_Summary` 应为 5 行，实际 6 行。 |
| 12 | [歌曲分析](../../../.tmp/ms-fresh-50/run6/yt-transcript-notion-song-report-gcal-email/evaluation.log) | 没有找到包含全部指定内容的 Notion 分析页。 |
| 20 | [库存预警](../../../.tmp/ms-fresh-50/run6/wc-inventory-alert-gcal/evaluation.log) | 评分器未能从首列解析 5 个商品 ID，无法匹配 SKU、类别与顺序。 |
| 22 | [财务健康报告](../../../.tmp/ms-fresh-50/run6/yf-financial-health-excel-notion/evaluation.log) | 未找到标题为 `financial health dashboard` 的 Notion 页面。 |
| 30 | [视频调查与排名](../../../.tmp/ms-fresh-50/run6/yt-fireship-gform-survey-excel-gcal/evaluation.log) | `Top_Videos` 缺少指定视频，部分名次不符。 |
| 38 | [热门视频汇总](../../../.tmp/ms-fresh-50/run6/yt-top-videos-excel-gcal/evaluation.log) | 平均时长为 6.6 分钟，判据要求 6.5 分钟。 |
| 46 | [歌曲与艺人汇总](../../../.tmp/ms-fresh-50/run6/yt-transcript-afrobeat-song-list-excel-email/evaluation.log) | `Artist_Summary` 至少需要 12 行，实际 11 行。 |

### 新题归档与消耗

[首题首次尝试](../../../.tmp/ms-fresh-50/run1/report.json)中，WooCommerce 工具清单正常，但官方 REST 服务未启动，查询失败。停止该次 Web 进程后报告记录了 HTTP 502。按上游入口补齐服务和商品只读探测后，在新环境[重跑首题](../../../.tmp/ms-fresh-50/run3/report.json)并通过。其余 49 题各执行一次。评分使用每题最后一次记录，保留全部尝试的用量。

50 道题最后一次记录共 1,817 次模型请求，已知输入与输出合计 168,083,851 Token，含已发请求但缺分的 107,959,798 Token。计入首次故障共 51 次尝试、1,890 次模型请求，均收到 HTTP 200，已知用量 169,454,447 Token。5 条候选响应缺少用量，实际费用未知。

[运行计划](../../../.tmp/ms-fresh-50/run6/plan.json) · [初始补丁](../../../.tmp/ms-fresh-50/tree.patch) · [补齐服务后的补丁](../../../.tmp/ms-fresh-50/wc.patch) · [未跟踪文件快照](../../../.tmp/ms-fresh-50/snapshot/) · [正式汇总](../../../.tmp/ms-fresh-50/summary.json) · [逐题结果](../../../.tmp/ms-fresh-50/cases.csv) · [封存清单](../../../.tmp/ms-fresh-50/final.sha256)

## personalAgent 30 分钟全量复测

原组的 MS-10、MS-12 合计通过 36 题，7 题有效零分，7 题缺分。MS-20 有 2 题从零分转为通过，3 题从通过转为零分，另有 2 道原通过题未取得有效评分。此前缺分的 7 题在 MS-20 仍缺分。两轮运行的代码、模型调用配置和并发上限有差异，不能把分数变化归因于工具声明调整。

[MS-20 配置与判据](../../../evals/MS-Eval/README.md#personalagent-30-分钟全量复测)沿用原 50 题与上游评分器。首轮预检遇到工作区正在修改的会话模块导入冲突，未提交题目。随后从 `9598e71f`、[工作树补丁](../../../.tmp/ms-pa-1219-30m/tree.patch)和[未跟踪文件快照](../../../.tmp/ms-pa-1219-30m/snapshot/)还原隔离版本。[预检](../../../.tmp/ms-pa-1219-30m/check/report.json)通过后，50 题各运行一次，实际并发峰值 4，总历时约 2 小时 4 分钟。未使用历史分数补齐缺项。

[运行计划](../../../.tmp/ms-pa-1219-30m/run1/plan.json)记录英文 Web 评测使用的模型与原题身份。Web 等待和子任务截止均为 1,800 秒，工具并发 1，子会话并发上限 8，无预算插件。核对 50 题首请求，均使用 MiniMax-M3.1-Flash、adaptive 和 medium，未显式设置单次输出上限。共声明 5,180 个 MCP 工具（逐题计数），系统消息与动态角色描述没有重复工具清单，角色参数枚举与对应工具集一致。

| 上游标签 | 计划 | 有委派 | 有效评分 | 通过 | 零分 | 缺分 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 需委派 | 20 | 8 | 13 | 11 | 2 | 7 |
| 无需委派 | 30 | 7 | 27 | 22 | 5 | 3 |
| 合计 | 50 | 15 | 40 | 33 | 7 | 10 |

含技术中断共 3,213 次模型 HTTP 请求。已知输入 359,523,045、输出 6,859,085，合计 366,382,130 Token，24 条候选响应缺少用量。10 道缺分题占已知用量的 78.32%。有效题缺 1 条用量。实际费用未知。

### 没有有效评分的 10 题

下表用提交记录到本题报告结束的时间核对等待边界，包含退出清理，不能当作模型调用时长。论文题的两份文件分别有独立子会话写入，缺少终答和上游评分。

| 题目与原始报告 | HTTP 请求 | 提交至结束（秒） | 记录 |
| --- | ---: | ---: | --- |
| [arxiv-survey-presentation](../../../.tmp/ms-pa-1219-30m/run1/arxiv-survey-presentation/report.json) | 124 | 1,805 | Web 轮询等待超时 |
| [sf-hr-compensation-pdf-notion](../../../.tmp/ms-pa-1219-30m/run1/sf-hr-compensation-pdf-notion/report.json) | 80 | 1,806 | Web 轮询等待超时 |
| [canvas-grade-summary](../../../.tmp/ms-pa-1219-30m/run1/canvas-grade-summary/report.json) | 397 | 1,805 | Web 轮询等待超时 |
| [gform-snowflake-feedback](../../../.tmp/ms-pa-1219-30m/run1/gform-snowflake-feedback/report.json) | 176 | 1,952 | 观察窗后服务未在 150 秒内正常关闭，最终异常为关闭失败 |
| [canvas-quiz-analysis-ppt](../../../.tmp/ms-pa-1219-30m/run1/canvas-quiz-analysis-ppt/report.json) | 52 | 1,803 | Web 观察到期 |
| [canvas-grade-distribution-gform](../../../.tmp/ms-pa-1219-30m/run1/canvas-grade-distribution-gform/report.json) | 372 | 1,809 | Web 轮询等待超时 |
| [sf-ticket-sla-compliance](../../../.tmp/ms-pa-1219-30m/run1/sf-ticket-sla-compliance/report.json) | 142 | 1,823 | Web 轮询等待超时 |
| [canvas-quiz-performance-excel](../../../.tmp/ms-pa-1219-30m/run1/canvas-quiz-performance-excel/report.json) | 302 | 1,809 | Web 轮询等待超时 |
| [canvas-late-submission-gcal](../../../.tmp/ms-pa-1219-30m/run1/canvas-late-submission-gcal/report.json) | 42 | 1,806 | Web 轮询等待超时 |
| [canvas-course-feedback](../../../.tmp/ms-pa-1219-30m/run1/canvas-course-feedback/report.json) | 110 | 618 | 模型服务返回 429，套餐额度耗尽，未交付 |

额度耗尽题的[主会话记录](../../../.tmp/ms-pa-1219-30m/run1/canvas-course-feedback/turn-trace.json)显示 `provider_quota_exhausted`，未提供恢复时间。评分器对残留产物给出 0 分。原分保留在报告中，按技术中断处理，未计入有效零分。上轮通过、本轮缺分的是 `gform-snowflake-feedback` 和 `sf-ticket-sla-compliance`。

### 7 道有效零分题的评分依据

| 题目与评分日志 | 未通过项 |
| --- | --- |
| [sf-hr-satisfaction-analysis](../../../.tmp/ms-pa-1219-30m/run1/sf-hr-satisfaction-analysis/evaluation.log) | 缺少总体满意度、工作生活平衡及最高和最低满意度部门四行。 |
| [sf-hr-education-notion](../../../.tmp/ms-pa-1219-30m/run1/sf-hr-education-notion/evaluation.log) | Excel 通过，未找到标题完全匹配的 Notion 页面。 |
| [sf-sales-customer-loyalty](../../../.tmp/ms-pa-1219-30m/run1/sf-sales-customer-loyalty/evaluation.log) | 多个分组的平均客户终身价值与参考值不符。 |
| [canvas-pdf-grade-gsheet](../../../.tmp/ms-pa-1219-30m/run1/canvas-pdf-grade-gsheet/evaluation.log) | EEE-2014B 的邮件正文缺少均分 78.80。 |
| [canvas-enrollment-notion](../../../.tmp/ms-pa-1219-30m/run1/canvas-enrollment-notion/evaluation.log) | 22 个页面的学生人数检查均未通过。 |
| [canvas-enrollment-overview](../../../.tmp/ms-pa-1219-30m/run1/canvas-enrollment-overview/evaluation.log) | 最小课程写为 EEE-2014B，评分器要求 AAA-2014J。 |
| [sf-sales-product-ranking-ppt](../../../.tmp/ms-pa-1219-30m/run1/sf-sales-product-ranking-ppt/evaluation.log) | PPTX 未通过销售第一名商品名称检查，另 88 项通过。 |

### 子会话审计与证据

有效评分题的 6 个动态子会话均通过工具范围和角色提示核对。全部 50 题共 39 个动态子会话，原审计通过 32 个。[异常复核](../../../.tmp/ms-pa-1219-30m/role-details.json)发现，成绩汇总和测验表现两题的 6 个子会话各有一次历史压缩请求，只声明摘要用的 `structured_output`，触发了按普通工具请求执行的审计。这些记录不能证明调用了越权业务工具。另有一个子会话无可核对的成功请求。未修改原审计判据和得分。

[全量报告](../../../.tmp/ms-pa-1219-30m/run1/report.json) · [正式汇总](../../../.tmp/ms-pa-1219-30m/summary.json) · [逐题结果与用量](../../../.tmp/ms-pa-1219-30m/cases.csv) · [请求核对](../../../.tmp/ms-pa-1219-30m/audit.json) · [封存清单](../../../.tmp/ms-pa-1219-30m/final.sha256)

## 子会话清单构建定向验证

[运行归档](../../../.tmp/child-tools-1217/target/report.json)和[汇总](../../../.tmp/child-tools-1217/summary.json)覆盖两题，各运行一次。沿用移除预算插件配置，两个独立 Web 会话并行。主流程优化已生效，随后通信和任务板的父预设读取调整只做了[阶段回放](../../adr/0092-child-tool-access.md#阶段验证)。

- `canvas-ta-workload-excel-email` 未委派，264.83 秒完成并通过评分。
- `canvas-grade-summary` 的 Web 轮询在 1,800 秒观察窗口末尾发生 `ReadTimeout`。未生成 `Canvas_Grade_Summary.xlsx`，没有上游分数。日志中的主轮终态为 `limitation`。已提交的委派配置中，步数和 token 上限均为空，生效的是[委派截止时间](../../../src/personal_agent/application/conversation/execution_resources.py)。该题另有 158 个 HTTP 请求，3 条用量未知，未计入该次定向验证的有效题用量。

成绩汇总题共启动 14 个动态成员。119 次请求的角色上下文和工具范围均通过审计，成员仅取得查询成绩和写文件两项工具。父轮收到 10 次成功回传，2 个成员受限，2 个成员在模型请求发出后响应超时。[首步到派发](../../../.tmp/child-tools-1217/timing.json)为 0.59 至 3.78 秒，中位数 1.75 秒。全部 115 个已派发模型步骤的最高值也是 3.78 秒。历史慢例使用普通成员，工具数量和任务拆分均不同，不能用两轮首步时差估算代码的独立收益。

## 移除预算插件复测

本节记录 MS-10 和 MS-12 的历史结果。原组后续无预算插件的 50 题记录见 [MS-20](#personalagent-30-分钟全量复测)。

### 配置与评分范围

[MS-10](../../../evals/MS-Eval/README.md#移除预算插件复测)使用 `1701b38d` 的正式 Web 入口。[MS-12](../../../evals/MS-Eval/README.md#流式等待超时复测)基于同一提交及[工作树差异](../../../.tmp/ms-idle-1218/tree.patch)和[新增源码](../../../.tmp/ms-idle-1218/snapshot/src/personal_agent/infra/model_timeout.py)。复测每题各一次，结果按题覆盖，包括缺分。40 道未复测题保留[原始身份](../../../.tmp/ms-pa-1217-2109/run2/plan.json)。两次均用 `--agent personal --no-budget --jobs 4` 和 `MiniMax-M3.1-Flash`。题面、配置、预处理和评分脚本摘要与 [DSH 题单](../../../.tmp/ms50/run1/plan.json)一致。

[运行计划](../../../.tmp/ms-idle-1218/target/plan.json)的 `max_active_agents` 和 [DSH 当时的 `maxActiveSubagents`](../../../.tmp/ms50/run1/canvas-grade-summary/profile/cordis.json) 均为 2。成员结算后可复用名额。普通委派和动态角色均启用，未加载 `budget`。主任务无累计步数、token 和激活次数上限。当时单次子激活仍限 64 步和 300 万 token，模型单次输出上限为 32,768 token，每题观察 1,800 秒。DSH 历史运行保留整树预算，两组独立报告。

### 同题结果

| 上游标签 | 计划题数 | 实际委派题数 | 创建动态角色题数 | 有效评分题数 | 通过／有效评分 | 技术中断 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 需委派 | 20 | 12 | 7 | 15 | 13/15（86.67%） | 5 |
| 无需委派 | 30 | 2 | 1 | 28 | 23/28（82.14%） | 2 |
| 合计 | 50 | 14 | 8 | 43 | 36/43（83.72%） | 7 |

### 流式等待超时复测

[复测报告](../../../.tmp/ms-idle-1218/target/report.json)覆盖首轮或补跑出现过超时的全部 10 题，包括后来曾有有效评分的员工满意度题。主会话未因模型超时结束。前 4 题有 3 题通过，薪酬题和 6 道 Canvas 题耗尽 Web 观察时间，没有上游分数。采集命令返回 1，暂停派发时已启动全部题目，没有跳题或补采。

| 题目与原始记录 | HTTP 请求 | 超过 60 秒且解码成功 | 子会话运行截止中止 | 最近结果 |
| --- | ---: | ---: | ---: | --- |
| [销售趋势](../../../.tmp/ms-idle-1218/target/sf-sales-trend-word-pdf/evaluation.log) | 48 | 1 | 0 | 通过，440.38 秒 |
| [员工满意度](../../../.tmp/ms-idle-1218/target/sf-hr-satisfaction-analysis/evaluation.log) | 118 | 4 | 0 | 通过，1,564.66 秒 |
| [管理层演示文稿](../../../.tmp/ms-idle-1218/target/ppt-snowflake-executive/evaluation.log) | 99 | 3 | 0 | 通过，1,716.88 秒 |
| [员工薪酬](../../../.tmp/ms-idle-1218/target/sf-hr-compensation-pdf-notion/report.json) | 71 | 12 | 0 | 观察超时 |
| [成绩汇总](../../../.tmp/ms-idle-1218/target/canvas-grade-summary/report.json) | 138 | 4 | 2 | 观察超时 |
| [测验分析演示文稿](../../../.tmp/ms-idle-1218/target/canvas-quiz-analysis-ppt/report.json) | 161 | 1 | 1 | 观察超时 |
| [成绩分布表单](../../../.tmp/ms-idle-1218/target/canvas-grade-distribution-gform/report.json) | 95 | 0 | 1 | 观察超时 |
| [测验成绩工作簿](../../../.tmp/ms-idle-1218/target/canvas-quiz-performance-excel/report.json) | 97 | 11 | 0 | 观察超时 |
| [迟交日历](../../../.tmp/ms-idle-1218/target/canvas-late-submission-gcal/report.json) | 134 | 1 | 2 | 观察超时 |
| [课程反馈](../../../.tmp/ms-idle-1218/target/canvas-course-feedback/report.json) | 95 | 7 | 0 | 观察超时 |

按 Journal 派发至响应的耗时核对，[44 次成功解码](../../../.tmp/ms-idle-1218/long.json)都在 60 秒前收到有效增量、60 秒后仍有输出，主会话 19 次、子会话 25 次。另有 [18 次长响应](../../../.tmp/ms-idle-1218/invalid.json)因 `finish_reason=length` 未通过解码。最长的一次约 237 秒。实跑未触发 300 秒流式空闲超时。[6 次请求中止](../../../.tmp/ms-idle-1218/failures.json)均为子会话运行截止，未继续重试。模型流持续输出时可以跨过旧时限，整题交付仍受观察窗口约束。未控制模型采样和服务负载，不据此估算改动的独立提分幅度。

### 7 道有效零分题

| 用例与上游评分日志 | 未通过的检查 |
| --- | --- |
| [论文调查与演示文稿](../../../.tmp/ms-pa-1217-2109/run2/arxiv-survey-presentation/evaluation.log) | 两个文件分别由唯一子会话写入，均成功回传，主会话已答复。37 项检查通过 36 项，论文 `2404.00004` 的方法栏未命中评分器要求的 `self-consistency`。 |
| [员工晋升](../../../.tmp/ms-pa-1217-2109/run2/sf-hr-promotion-review/evaluation.log) | 候选人数为 9,665，参考值为 9,814。部门人数、平均工资和平均工龄也有偏差。 |
| [销售折扣](../../../.tmp/ms-pa-1217-2109/run2/sf-sales-discount-analysis/evaluation.log) | 汇总统计 19,084 笔订单，参考值为 20,000。分组订单数、收入和平均订单金额有偏差。 |
| [客户忠诚度](../../../.tmp/ms-pa-1217-2109/run2/sf-sales-customer-loyalty/evaluation.log) | 多个客户类型与地区组合的平均客户终身价值偏离数据仓库参考值。 |
| [成绩报表与邮件](../../../.tmp/ms-pa-1217-2109/run2/canvas-pdf-grade-gsheet/evaluation.log) | 在线表格检查全部通过。工作簿中平均分最高的课程有误，`EEE-2014B` 的邮件正文缺少平均分 78.80。 |
| [选课信息页面](../../../.tmp/ms-pa-1217-2109/run2/canvas-enrollment-notion/evaluation.log) | 评分器未匹配到 22 门课程的页面标题和学生人数。 |
| [选课概览](../../../.tmp/ms-pa-1217-2109/run2/canvas-enrollment-overview/evaluation.log) | 明细通过，汇总把人数最少的课程写成 `EEE-2014B`，参考值为 `AAA-2014J`。 |

### 并发限制与实际派工

50 题首个实发请求均含普通和动态委派工具。共创建 37 个动态子会话和 26 个普通子会话，含续发共 68 次激活，父会话收到 29 次成功通知。37 个动态子会话的 423 次可核对请求均带指定角色，工具未超出所选范围。有效评分题中的 9 个动态子会话共核对 96 次请求。

主模型共提出 100 次动态创建，其中 37 次成功，54 次收到“任务的共享额度或写入授权不足”。普通创建另有 14 次收到相同错误。这条反馈未区分并发、期限和写入授权。14 道委派题中 5 题通过、2 题有效零分、7 题中断。模型自行选择委派，不能据此估算委派的独立收益。

### 评分与归档

[本次 10 题](../../../.tmp/ms-idle-1218/summary.json)共发出 1,056 次 HTTP 请求，已知输入 146,640,045、输出 3,774,715，合计 150,414,760 token，11 条候选响应缺用量。首次预检因采集器引用旧异常而中断，修正后[全部通过预检](../../../.tmp/ms-idle-1218/preflight/report.json)。预检没有提交题目。

[MS-10 与 MS-12 合并的 50 题](../../../.tmp/ms-idle-1218/latest.json)含中断共发出 2,663 次 HTTP 请求，已知输入 269,590,417、输出 5,659,549，合计 275,249,966 token。14 条候选响应缺用量，其中有效题缺 3 条。实际费用未知。[逐题结果与派工](../../../.tmp/ms-idle-1218/cases.csv) · [本次校验清单](../../../.tmp/ms-idle-1218/final.sha256) · [原运行校验清单](../../../.tmp/ms-pa-1217-2109/final.sha256)

## personalAgent 动态角色验证

### 委派和成绩

50 题的首个模型请求均包含 `tool_start_agent` 和 `tool_start_role_agent`。动态角色可选工具名与本题 MCP 清单一致。按每题最近一次记录，16 题委派，10 题使用动态角色，其中 2 题还用了普通委派。共创建 22 个动态子会话和 10 个普通子会话。续发只增加激活次数。上游委派标签只用于评分后分组。

| 上游标签 | 计划题数 | 实际委派题数 | 创建动态角色题数 | 有效评分题数 | 通过／有效评分 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 需委派 | 20 | 10 | 8 | 18 | 9/18（50%） |
| 无需委派 | 30 | 6 | 2 | 28 | 24/28（85.71%） |
| 合计 | 50 | 16 | 10 | 46 | 33/46（71.74%） |

22 个动态子会话共核对 162 次模型请求，均在用户上下文收到父模型指定的角色，声明的工具没有超出选定范围。每个角色选择 1 至 20 个工具，均少于本题候选数。其中 17 个动态子会话、127 次请求来自有效评分题，其余来自技术中断题。缺少 Web 终态的两题只用会话日志核对派工，不补记成绩。

下表只统计有效评分的 46 题，按成功创建的子会话分组。主模型自主选择委派，未运行关闭插件的同题对照。组间差异不能证明动态角色提高或降低成功率。

| 实际路径 | 题数 | 上游通过 | 有最终答复 |
| --- | ---: | ---: | ---: |
| 未委派 | 34 | 28 | 33 |
| 仅普通委派 | 4 | 3 | 3 |
| 仅动态角色 | 6 | 2 | 2 |
| 同时使用两种委派 | 2 | 0 | 0 |

8 道使用动态角色的有效题中，`sf-sales-segment-word` 和 `canvas-ta-workload-excel-email` 通过。后者创建两名各有 6 个工具的子助手，含续发共 4 次激活，全部成功回传。另 6 题均以共享额度耗尽结束。有效题中主模型共提出 90 次动态创建调用，17 次成功，55 次收到共享额度或写入授权不足的错误。该错误不能区分两种原因。其余调用包括参数和动作协议拒绝。

### 交付检查与失败

论文题的两个动态子会话从 73 个题内工具中分别选择 10 个和 20 个。表格由唯一子会话写入。模型未交付 `NLP_Survey.pptx`，原评分器通过 31 项，未通过文件存在性检查，未继续执行幻灯片内容检查。主会话达到共享执行额度，整题得 0 分。

有效题中有 38 题提交最终答复。13 道零分题中，8 题以额度限制结束，另外 5 题已有答复，具体缺口为满意度工作表缺 4 行、Notion 页面标题不匹配、缺少指定邮件、最小课程判断错误和第 19 名商品名称不符。未按分数选择复跑对象。

### 运行条件与归档

同一批次固定每题共享 160 步、800 万 token，每次子激活预留 64 步和 300 万 token，最多 4 次激活。单次输出上限 32,768 token，任务观察上限 1,800 秒。实测 3 道有效题的已知请求用量超过 800 万，最高为 `canvas-grade-summary` 的 8,800,475 token。该批次用量来自主子会话的 SDK 响应，14 条候选响应缺用量。57 次尝试共 2,213 个 HTTP 请求，已知 148,567,142 token，38 条候选响应缺用量。实际费用未知。

首轮 `run1` 取得 43 题有效评分。只对 7 道技术中断题执行 `run2`，补得 3 道有效零分。另 4 题仍未取得有效评分。`sf-hr-compensation-pdf-notion` 和 `ppt-snowflake-executive` 的主模型响应超时，残留产物的原分均为 0。`canvas-grade-distribution-gform` 和 `sf-sales-trend-word-pdf` 在观察时限内未取到终态，无原分。两轮均保留技术失败记录，不继续重复采样。

[本地汇总](../../../.tmp/ms-role-1216/summary-final.json) · [逐题记录](../../../.tmp/ms-role-1216/cases-final.csv) · [校验清单](../../../.tmp/ms-role-1216/final.sha256) · [执行和补跑规则](../../../evals/MS-Eval/README.md#personalagent-动态角色验证)

## DSH 50 题扩展组

DSH 原 50 题扩展组使用 `0.2.3-alpha.4` 运行镜像，共 66 次尝试，含技术中断共 3,333 步、195,141,141 个已知 token，2 条事件缺少用量，实际费用未知。

抽样按支持的模拟服务和题号摘要固定，实跑并发峰值为 3。判断通过采用原评分器退出码，最终答复要求主会话正常结束且答复非空。结果仅覆盖该样本，不计算官方 DA、OU 或 MSQ。

上游标记需委派的 20 题中，模型委派了 19 题，整组 13 题通过。标记无需委派的 30 题中，模型仍委派了 14 题，整组 23 题通过。68 个子会话中，企业数据分析 32 次、办公报告 23 次、外部流程操作 9 次、规划 4 次。学术、网页和金融研究预设已注册，本样本没有选用。

33 道委派题中，18 题收到全部子会话正常完成通知，均通过评分且有最终答复。其余 15 题都未返回最终答复，11 题触发 token 停止条件，4 题达到 160 步。其中销售分群和部门预算报告通过评分，其余 13 题缺少文件、工作表、邮件或汇总内容。17 道未委派题均有最终答复，16 题通过，客户忠诚度分析的平均客户终身价值与参考值不符。模型自主选择委派，题目难度和任务类型有差异，不能据此估算委派的因果收益。

14 题使用超过原先的 64 步，其中 5 题通过且有最终答复。整树 token 在新步骤前检查，已发请求的实际用量在返回后累计。11 题超过 800 万阈值，最高 8,883,321 token，见 `canvas-quiz-analysis-ppt`。

论文题使用 135 步、4,779,055 token，采集耗时 444.44 秒。两个办公报告子会话分别写入 Excel 与 PPT，均正常回传，主会话提交最终答复。本轮还更改了工具清单，无法单独归因于预算或预设。

### DSH 中断、续跑与归档

仅补跑技术中断和未启动题，已评分的 0 分题全部保留。16 次中断包括服务额度耗尽 5 次、旧密钥失效 5 次、题目源文件缺失 3 次、等待超时 1 次、SDK 初始化超时 1 次和评分器导入错误 1 次。恢复上游后核对了两个版本及全部题面、配置、预处理和评分器摘要。`canvas-pdf-grade-gsheet` 的评分器依赖相对导入，改为模块启动后重新完整运行，Excel、在线表格、邮件检查均执行，得 0 分。

本地 `.tmp/ms50/` 下的 `run1/` 至 `run5/` 分别贡献 21、0、4、23、2 道有效结果。`summary5.json`、`cases-final.csv` 和 `final.sha256` 保存最新汇总、逐题结果和校验清单。`grader-replay/` 仅核对评分器启动，未计入正式成绩。[续跑方法](../../../evals/MS-Eval/README.md#暂停后续跑)
