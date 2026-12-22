# MS-Eval 评测结果

## 整体表现

DSH 和 personalAgent 均已运行 oracle166 的全部 166 题。**DSH 通过 116 题，personalAgent 通过 111 题。** 两边都有有效评分的 128 题中，DSH 通过 103 题，personalAgent 通过 105 题。缺分单列，未计入有效零分。

| 指标 | DSH | personalAgent |
| --- | ---: | ---: |
| 已运行／计划题数 | 166/166 | 166/166 |
| **通过／全部题目** | **116/166（69.88%）** | **111/166（66.87%）** |
| 有效零分 | 37 | 25 |
| 缺分 | 13 | 30 |
| 通过／有效评分 | 116/153（75.82%） | 111/136（81.62%） |
| 通过且有终答／有效评分 | 113/153（73.86%） | 110/136（80.88%） |
| 原组 50 题（通过／零分／缺分） | 36／14／0 | 34／7／9 |
| 新组 50 题（通过／零分／缺分） | 34／12／4 | 35／9／6 |
| 剩余组 66 题（通过／零分／缺分） | 46／11／9 | 42／9／15 |
| **双方均有评分的 128 题** | **103/128（80.47%）** | **105/128（82.03%）** |
| 仅本方通过、对方为零分 | 8 | 10 |
| 共同评分题的已知 Token | 504,663,366 | 416,143,732 |
| 共同评分题的单题耗时中位数 | 154.21 秒 | 197.08 秒 |
| **各自有效评分题数** | **153** | **136** |
| 有终答的题数 | 137 | 134 |
| 有委派的题数 | 113 | 35 |
| 选角与装配一致的子会话 | 300/300 个预设子会话 | 47/47 个动态子会话 |
| 已知输入与输出 Token 合计 | 921,128,007 | 438,831,640 |
| 输入／输出 Token | 909,608,648／11,519,359 | 433,987,971／4,843,669 |
| 缓存读取／输入 Token | 862,415,886（94.81%） | 412,534,833（95.06%） |
| 单题采集时长中位数 | 189.91 秒 | 204.25 秒 |
| 各题采集时长之和 | 16.0853 小时 | 13.4032 小时 |
| 模型活动记录 | 11,466 个模型步骤 | 6,104 个 HTTP 请求 |
| **全部 166 题的已知 Token，含缺分题** | **1,431,199,546** | **1,063,877,225** |
| 全部 166 题中缺少用量的记录 | 30 条 | 45 条 |

**为什么两种口径的通过数排序不同？** 共同评分的 128 题中，95 题双方都通过，15 题双方都得零分，8 题仅 DSH 通过，10 题仅 personalAgent 通过。另有 25 题只有 DSH 取得评分，其中 13 题通过。8 题只有 personalAgent 取得评分，其中 6 题通过。剩下 5 题双方都缺分。

**汇总范围。** 每个 Agent 在每个题号上只计一次。DSH 采用[原组 50 题](#dsh-50-题扩展组)和 [MS-23 的 116 题](#dsh-未运行的-116-题)。personalAgent 采用 [MS-20](#personalagent-30-分钟全量复测)、[MS-21](#personalagent-新题验证) 和 [MS-22](#personalagent-剩余-66-题)，其中 MS-21 的 12 道阻塞题取[修复后补跑结果](#外部工具翻译错误修复后复测)。动态角色指导更新后补回 3 个评分，接入 Bash 与文件工具并调整 Playwright 后再补回 2 个评分。下文各批次统计保留运行时的原始结果。

**补跑合并。** [`sf-ticket-sla-compliance`](../../../.tmp/ms-pa-sla-role-1221/run/sf-ticket-sla-compliance/evaluation.log) 通过，[`yf-sector-rotation-dashboard`](../../../.tmp/ms-pa-role-four-1221/fresh/yf-sector-rotation-dashboard/evaluation.log) 和 [`research-data-archival-compliance`](../../../.tmp/ms-pa-role-four-1221/remaining/research-data-archival-compliance/evaluation.log) 均得 0 分。这三题与[两道超时题复测](#personalagent-两道超时题复测)均以新记录替换原缺分题的成绩、终答、耗时和用量。

**可比范围。** 已按题号核对题面、预处理、评分器、任务配置与服务清单。DSH 原组启用了 160 步和 800 万 Token 的整树预算，其余入表批次未启用预算插件。代码版本、委派方式和运行时间也有差异，成绩只能描述这些批次的实际表现。模型步骤和 HTTP 请求的统计单位不同。

**用量与时长。** 各题取选定记录的主子会话用量，不重复累计旧尝试。共同评分题和各自有效评分题中，personalAgent 均有 2 条记录缺少用量，DSH 没有缺失。耗时取逐题报告中的 `seconds`，排除独立评分，并行任务分别计时。各批次含中断及补跑的消耗见下文。

[166 题并排明细](../../../.tmp/ms-oracle166-native-1222/cases.csv) · [统计结果及来源摘要](../../../.tmp/ms-oracle166-native-1222/summary.json) · [校验清单](../../../.tmp/ms-oracle166-native-1222/checksums.sha256) · [DSH 原始明细](../../../.tmp/ms-dsh-116/coverage166.csv) · [personalAgent 补跑前明细](../../../.tmp/ms-remaining-66/coverage166.csv) · [配置与验收](../../../evals/MS-Eval/README.md) · [评测索引](../../evals/README.md#公开数据集评测)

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
