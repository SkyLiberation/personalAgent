# LongDS Lite 24 题表现总结

截至 2026 年 12 月 1 日，三种配置均交付并评完 LongDS Lite 全部 24 题、每种配置 777 轮。**启用数据分析 Verifier 的 personalAgent 通过 409 轮（52.64%），比未启用的 personalAgent 多 66 轮，比 DeepSeek Harness 多 80 轮。** DeepSeek Harness 的已知生成 token 最少，单题采集时长中位数也最短。[闭环评测归档](../../../.tmp/ld-final-v-1201/report.json) · [原对照归档](../../../.tmp/ld-close-1130/combined.json)

## 12 月 2 日无 Skill、Goal 和运行时核验的 personalAgent

本次计划从新会话跑 LongDS v1.1 Lite 全部 24 题、777 个英文用户轮，沿用封存的公开题目、原件、MiniMax M3.1 Flash medium 和独立评分配置。评测快照关闭 Skill 与会话 Goal 的装配，运行时使用普通答复流程，评测入口不挂载步骤核验 Hook。先检查真实 HTTP 装配和 Bash 原件隔离，再核对首个真实模型请求的工具声明。评分器在采集封存后按官方判据评分。

本次复用 12 月 1 日全量运行的较大预算，每题 token 上限从常规 60M 提至 120M，每用户轮主决策上限从 40 提至 80，工具调用用上一轮全量的 80 次，HTTP 等待从 3,600 秒提至 7,200 秒，单次 Bash 从 60 秒提至 120 秒。历史大原件任务曾用约 104M tokens，且曾在 40 步上限耗尽首轮。每题独立评分保留 1M tokens 上限，最多并行 3 题。t11 沿用 4 GiB、128 PID，t19 沿用已封存的 NLTK 和英文停用词。供应商拒绝额度时停止派发并保留当时的交付与评分状态。[历史预算依据](../../evals/04-running-and-release.md#大原件与失败任务复跑)

## 整体表现

下表的「未启用」和「闭环」均指 personalAgent，分别对应关闭与启用步骤级数据分析 Verifier 的配置。三列均使用各自封存的完整答复和有效评分。每轮计 0 或 1 分，通过率以 777 轮为分母。两种 personalAgent 配置的代码、预算和个别用例的运行环境也有差异，分数差异反映整套配置的表现。[闭环装配与运行](../../evals/04-running-and-release.md#评测-hook-装配) · [原对照运行](../../evals/04-running-and-release.md#大原件与失败任务复跑)

| 指标 | personalAgent 未启用 | personalAgent 闭环 | DeepSeek Harness |
| --- | ---: | ---: | ---: |
| 通过轮数 | 343/777（44.14%） | 409/777（52.64%） | 329/777（42.34%） |
| 在三列中独自得分最高的题数 | 6 | 15 | 3 |
| 已知生成 tokens | 410.16M† | 545.17M† | 257.28M |
| 生成输入／输出 tokens | 406.74M／3.42M† | 540.78M／4.39M† | 254.87M／2.41M |
| 缓存读取率 | 97.94% | 81.24% | 98.47% |
| 单题采集时长中位数 | 24.4 分钟 | 34.8 分钟 | 16.0 分钟 |
| 24 题采集时长之和 | 13.13 小时 | 18.23 小时 | 8.11 小时 |
| 模型活动记录 | 3,006 次物理请求 | 5,464 次物理请求 | 2,964 个模型步骤 |
| 独立评分已知 tokens | 2,254,748† | 2,255,316† | 2,178,659† |

- 闭环配置相对未启用配置有 16 题得分更高、8 题更低。变化最大的是 `t09`，从 0/27 到 26/27。`t21` 从 27/30 降到 15/30，`t05`、`t20` 各少通过 9 轮。相对 DeepSeek Harness，闭环配置有 18 题得分更高、4 题更低、2 题持平。[闭环逐题评分](../../../.tmp/ld-final-v-1201/report.json) · [原对照逐题评分](../../../.tmp/ld-close-1130/combined.json)
- 未启用配置与 Harness 相比，多分最明显的是 `t20`（13 轮）和 `t21`（12 轮）。Harness 在 `t16` 多通过 16 轮，闭环配置在同题由 7/36 到 11/36，Harness 为 23/36。[原对照逐题评分](../../../.tmp/ld-close-1130/combined.json)
- `t16` 原对照前两轮均通过。第 3 轮开始，未启用的 personalAgent 用医疗服务提供者的数量列计算。Harness 在工具回执里同时看到数量列和比率列，随后用比率列计算。离线只替换这三列，重现了第 3 轮榜单和第 4 轮分组计数的差异，比率列结果与参考吻合。[第 3–4 轮上下文](../../../.tmp/longds-t16-20261130/context-audit.json) · [字段复算](../../../.tmp/longds-t16-20261130/provider-columns.json)
- 闭环配置比未启用配置多用约 135.01M 已知生成 tokens，单题采集时长中位数多 10.4 分钟。`t22` 闭环配置用 31.81M tokens，通过 4/35 轮。未启用配置和 Harness 分别用 103.77M、19.89M tokens，均通过 2/35 轮。`t23` 闭环配置用 108.07M tokens，通过 5/32 轮。[闭环采集记录](../../../.tmp/ld-final-v-1201/report.json) · [原对照采集记录](../../../.tmp/ld-close-1130/combined.json)

## 24 题逐题结果

分数为通过轮数／有效评分轮数。用量和时长按成绩列的顺序排列。`M` 表示百万，`†` 表示部分请求缺少用量。

| 用例 | 英文任务 | personalAgent 未启用 | personalAgent 闭环 | DeepSeek Harness | 已知生成 tokens（M） | 采集墙钟（分钟） |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `t01` | Netflix Movies and TV Shows / Task 2 | 5/34 | 3/34 | 7/34 | 39.45／32.39／10.11 | 45.7／66.8／14.6 |
| `t02` | Netflix Movies and TV Shows / Task 3 | 18/36 | 32/36 | 22/36 | 9.53／16.25†／12.19 | 20.2／29.7／18.4 |
| `t03` | Netflix Movies and TV Shows / Task 4 | 12/32 | 15/32 | 11/32 | 15.17／22.99／13.87 | 21.2／37.4／15.1 |
| `t04` | NYC Restaurants Data / Task 2 | 8/33 | 11/33 | 3/33 | 18.30／12.90†／37.23 | 21.7／32.0／44.3 |
| `t05` | Kaggle Survey 2018 / Task 3 | 23/30 | 14/30 | 19/30 | 6.19／7.47／5.20 | 15.1／27.6／8.1 |
| `t06` | Kaggle Survey 2019 / Task 1 | 2/30 | 7/30 | 4/30 | 8.12／17.82／9.31 | 18.6／39.2／20.8 |
| `t07` | Kaggle Survey 2019 / Task 3 | 19/30 | 15/30 | 14/30 | 11.54／8.28／3.71 | 17.4／25.9／8.2 |
| `t08` | Kaggle Survey 2020 / Task 2 | 26/30 | 29/30 | 20/30 | 11.28／26.92／7.86 | 18.0／40.3／14.3 |
| `t09` | Kaggle Survey 2022 / Task 1 | 0/27 | 26/27 | 5/27 | 4.24／5.56／4.88 | 9.9／16.2／6.9 |
| `t10` | Kaggle Survey 2022 / Task 2 | 17/30 | 21/30 | 17/30 | 4.92†／5.45†／3.55 | 31.5／14.9／20.2 |
| `t11` | LearnPlatform COVID-19 Impact on Digital Learning / Task 2 | 20/30 | 19/30 | 19/30 | 11.69†／32.09†／8.49 | 34.3／70.9／25.5 |
| `t12` | LearnPlatform COVID-19 Impact on Digital Learning / Task 3 | 10/30 | 21/30 | 12/30 | 28.70／18.43†／6.55 | 49.9／51.2／17.2 |
| `t13` | World University Rankings / Task 3 | 13/23 | 16/23 | 11/23 | 2.87／4.73†／1.56 | 18.2／14.7／12.4 |
| `t14` | Marmara Region Earthquakes / Task 1 | 2/36 | 10/36 | 2/36 | 6.80†／13.94／8.23 | 46.5／31.0／47.6 |
| `t15` | Phase II WiDS Datathon 2022 / Task 1 | 18/40 | 25/40 | 21/40 | 12.65／27.19／10.76 | 70.4／52.8／45.9 |
| `t16` | Phase II WiDS Datathon 2022 / Task 3 | 7/36 | 11/36 | 23/36 | 10.76／19.30†／11.12 | 16.7／42.6／15.8 |
| `t17` | Water Potability / Task 1 | 14/34 | 21/34 | 19/34 | 6.83／15.03／10.50 | 42.7／32.2／13.2 |
| `t18` | CareerVillage.org / Task 1 | 24/30 | 26/30 | 21/30 | 2.83／7.74†／1.80 | 15.6／29.4／14.6 |
| `t19` | CareerVillage.org / Task 2 | 20/30 | 18/30 | 16/30 | 9.30／4.39／2.48 | 27.0／26.0／9.2 |
| `t20` | Data Science for Good: Kiva Crowdfunding / Task 1 | 28/37 | 19/37 | 15/37 | 21.12†／64.82†／26.80 | 48.5／112.6／19.5 |
| `t21` | PASSNYC / Task 1 | 27/30 | 15/30 | 15/30 | 4.70／6.69†／3.81 | 13.5／30.6／9.9 |
| `t22` | Big Data Derby 2022 / Task 1 | 2/35 | 4/35 | 2/35 | 103.77／31.81／19.89 | 108.9／76.4／27.5 |
| `t23` | March Madness Analytics / Task 1 | 1/32 | 5/32 | 3/32 | 27.26／108.07†／23.42 | 41.7／148.2／41.5 |
| `t24` | NFL Big Data Bowl 2023 / Task 1 | 27/42 | 26/42 | 28/42 | 32.14／34.90†／13.97 | 34.2／45.1／16.1 |

原对照的 `t06`、`t09`、`t19`、`t20` 以及闭环配置的 `t21` 有缺失评分，均使用原封存答复补齐。闭环 `t21` 只补第 30 轮，该轮得 0 分。闭环 `t23` 在最后一轮答复保存后记录退出异常，采集进程停止后封存了全部 32 份答复，32 轮评分均有效。[原对照补评索引](../../../.tmp/ld-close-1130/combined.json) · [闭环 `t21` 补评](../../../.tmp/ld-ve-1201/t21/score-personal/supplement/report.json) · [闭环 `t23` 采集](../../../.tmp/ld-ve-1201/t23/personal-volume/personal/report.json)

## 统计口径与测试条件

- LongDS v1.1 Lite 固定在 `6b448459c333ecc050a2e89fcc65c0e044d763ac`。三种配置使用相同的英文原题、封存原件和独立新会话，生成模型均为 `MiniMax-M3.1-Flash` medium，沿用同一独立评分配置与资格。三种配置均关闭 Goal。两种 personalAgent 配置都关闭通用目标核验和回答核验，闭环配置通过 `evals/data_analysis_loop_hook.py` 增加步骤级数据分析核验。Harness 版本为 `0.2.2-rc.5`，SDK 快照为 `4b399c39`。[24 题清单](../../../.tmp/longds-lite-minimax-20261128/cases.json) · [评分资格](../../../.tmp/ld-rerun-1129/code/judge-qualification/report.json) · [闭环源码快照](../../../.tmp/ld-vr-1201/code/identity.json) · [闭环计划](../../../.tmp/ld-vr-1201/plan.json)
- 原对照采集使用每题 60–120M tokens、每轮 40–80 次主决策和工具调用、单轮等待 3,600–7,200 秒、单次 Bash 60–120 秒。闭环采集统一使用每题 120M tokens、每轮 80 次主决策和工具调用、单轮等待 7,200 秒及单次 Bash 120 秒。常规容器为 2 GiB。Harness 的 `t11` 使用 4 GiB。闭环的 `t11` 使用 4 GiB、128 PID，`t19` 只读装入 NLTK 3.9.2 和英文停用词。缓存热度和服务负载随实际运行变化，未统一预热条件。[原对照预算与环境](../../evals/04-running-and-release.md#大原件与失败任务复跑) · [闭环预算与定向复跑](../../evals/04-running-and-release.md#评测-hook-装配)
- 三种配置共用同版 `longds-bench` 技能。在 `t16` 首轮，两个 personalAgent 实发请求均可见文件读取、搜索、Artifact 创建、Bash、技能加载、编辑、工作计划和状态报告。Harness 预检可见 `bash`、`read`、`write`、`edit`、`skill`，真实首轮加载该技能。三种配置在该题首轮都用 Bash 执行 `pysession.py`，复用 Python 会话。[未启用实发请求](../../../.tmp/ld-rerun-1129/t16/personal-volume/personal/sdk/d4d5bbc632e94e5da18324fb90d39489.http.request.json) · [未启用首轮](../../../.tmp/ld-rerun-1129/t16/personal-volume/personal/turn-01.trace.json) · [闭环实发请求](../../../.tmp/ld-vd-1201/t16/personal-volume/personal/sdk/d6ccc22975034b92b86aa7804cdeec33.http.request.json) · [闭环首轮](../../../.tmp/ld-vd-1201/t16/personal-volume/personal/turn-01.trace.json) · [Harness 预检](../../../.tmp/ld-rerun-1129/preflight/harness/tool-preflight.json) · [Harness 首轮](../../../.tmp/ld-rerun-1129/t16/harness/turn-01.json)
- 闭环的 5,464 次物理模型请求中，2,325 次用于步骤核验，26 次用于压缩核验历史。两项合计消耗 127.24M 已知 tokens，已计入 545.17M 生成用量。`t02`、`t03` 的实发请求都记录了紧随对应工具回执的核验失败意见。最终答复的独立评分在采集封存后进行。[闭环用量](../../../.tmp/ld-final-v-1201/report.json) · [反馈进入实发请求的样本](../../../.tmp/ld-vr-1201/feedback-smoke.json)
- 生成用量计入缓存输入，只统计表中采用的作答轨迹。未启用配置有 6 次物理请求缺少用量，闭环有 28 次。缓存读取率以同时具备输入和缓存读取字段的记录进行加权，覆盖未启用配置 3,000 次物理请求、闭环 5,436 次物理请求和 Harness 2,959 个模型步骤。Harness 的记录单位为模型步骤，物理请求和重试次数缺少完整覆盖。[闭环归档](../../../.tmp/ld-final-v-1201/report.json) · [原对照归档](../../../.tmp/ld-close-1130/combined.json)
- 采集时长排除独立评分。personalAgent 将 HTTP 上传计入采集窗口，Harness 在计时前准备工作区。24 题时长之和为单题时长相加。Harness 的物理模型请求时间区间覆盖不足，三种配置的 Runtime 耗时缺少共同口径。[personalAgent 采集计时](../../../.tmp/ld-rerun-1129/code/repo/evals/longDS/run_longds.py) · [Harness 采集计时](../../../.tmp/ld-rerun-1129/code/repo/evals/longDS/run_longds_harness.py)

逐题运行身份和评分来源见封存索引。[闭环汇总校验和](../../../.tmp/ld-final-v-1201/archive-sha256.json) · [原对照归档校验和](../../../.tmp/ld-close-1130/archive-sha256.json) · [公开评测问题记录](../public-eval-issues.md#longds-长程数据分析)
