# LongDS Lite 24 题表现总结

五种配置均取得 LongDS Lite 全部 24 题、777 轮有效评分。DeepSeek Harness 无 Skill 通过 376/777 轮，原有 Skill 配置通过 329/777 轮。[原对照归档](../../../.tmp/ld-close-1130/combined.json) · [闭环评测归档](../../../.tmp/ld-final-v-1201/report.json) · [无 Skill 首批归档](../../../.tmp/longds-base-1202-r2/report.json) · [t02 与 t24 复跑](../../../.tmp/longds-base-retry-1203/report.json) · [t04 与 t12 复跑](../../../.tmp/longds-budget-1203/report.json) · [Harness 无 Skill 归档](../../../.tmp/longds-dsh-noskill-1204/report.json)

## 整体表现

前三列均为 personalAgent 配置。所有配置均关闭 Goal。前两列装配 `longds-bench`，只有闭环列启用步骤级数据分析 Verifier。每轮计 0 或 1 分。各列通过率以有效评分轮数为分母，未交付和评分失败的轮次缺分。各配置的工作树、预算和部分题目的环境存在差异，得分反映整套配置的表现。

| 指标 | 有 Skill、无核验 | 有 Skill、闭环 | 无 Skill、无核验 | DeepSeek Harness 有 Skill | DeepSeek Harness 无 Skill |
| --- | ---: | ---: | ---: | ---: | ---: |
| 全轮有效评分题数 | 24/24 | 24/24 | 24/24 | 24/24 | 24/24 |
| 通过／有效评分 | 343/777（44.14%） | 409/777（52.64%） | 390/777（50.19%） | 329/777（42.34%） | 376/777（48.39%） |
| 独自得分最高的题数 | 1 | 7 | 5 | 2 | 4 |
| 已知生成 tokens | 410.16M† | 545.17M† | 464.95M | 257.28M | 296.40M |
| 生成输入／输出 tokens | 406.74M／3.42M† | 540.78M／4.39M† | 461.42M／3.53M | 254.87M／2.41M | 293.68M／2.71M |
| 缓存读取率 | 97.94% | 81.24% | 98.56% | 98.47% | 98.21% |
| 单题采集时长中位数 | 24.4 分钟 | 34.8 分钟 | 29.8 分钟 | 16.0 分钟 | 17.4 分钟 |
| 24 题采集时长之和 | 13.13 小时 | 18.23 小时 | 14.16 小时 | 8.11 小时 | 8.22 小时 |
| 模型活动记录 | 3,006 次物理请求 | 5,464 次物理请求 | 3,473 次物理请求 | 2,964 个模型步骤 | 3,121 个模型步骤 |
| 独立评分已知 tokens | 2,254,748† | 2,255,316† | 2,333,753 | 2,178,659† | 2,300,846† |

- DeepSeek Harness 无 Skill 比有 Skill 多通过 47 轮，15 题得分更高、8 题更低、1 题持平。`t14` 多通过 22 轮，`t16` 少通过 17 轮，分别是增幅和降幅最大的题。[Harness 无 Skill 归档](../../../.tmp/longds-dsh-noskill-1204/report.json)
- 原四种配置中，无 Skill personalAgent 在 `t01`、`t12`、`t14`、`t17`、`t18`、`t19` 独自得分最高。`t21` 的原四列得分为 27、15、3、15 轮，均评完 30 轮。[无 Skill 首批归档](../../../.tmp/longds-base-1202-r2/report.json) · [t12 复跑评分](../../../.tmp/longds-budget-1203/t12/judge/official/report.json)
- 闭环配置相对有 Skill、无核验配置有 16 题得分更高、8 题更低。变化最大的是 `t09`，从 0/27 到 26/27。`t21` 从 27/30 降到 15/30，`t05`、`t20` 各少通过 9 轮。相对 DeepSeek Harness，闭环配置有 18 题得分更高、4 题更低、2 题持平。[闭环逐题评分](../../../.tmp/ld-final-v-1201/report.json) · [原对照逐题评分](../../../.tmp/ld-close-1130/combined.json)
- 有 Skill、无核验配置与 Harness 相比，多分最明显的是 `t20`（13 轮）和 `t21`（12 轮）。Harness 在 `t16` 多通过 16 轮，闭环配置在同题由 7/36 到 11/36，Harness 为 23/36。[原对照逐题评分](../../../.tmp/ld-close-1130/combined.json)
- `t16` 原对照前两轮均通过。第 3 轮开始，有 Skill、无核验的 personalAgent 用医疗服务提供者的数量列计算。Harness 在工具回执里同时看到数量列和比率列，随后用比率列计算。离线只替换这三列，重现了第 3 轮榜单和第 4 轮分组计数的差异，比率列结果与参考吻合。[第 3–4 轮上下文](../../../.tmp/longds-t16-20261130/context-audit.json) · [字段复算](../../../.tmp/longds-t16-20261130/provider-columns.json)
- 闭环配置比有 Skill、无核验配置多用约 135.01M 已知生成 tokens，单题采集时长中位数多 10.4 分钟。`t22` 闭环配置用 31.81M tokens，通过 4/35 轮。有 Skill、无核验配置和 Harness 分别用 103.77M、19.89M tokens，均通过 2/35 轮。`t23` 闭环配置用 108.07M tokens，通过 5/32 轮。[闭环采集记录](../../../.tmp/ld-final-v-1201/report.json) · [原对照采集记录](../../../.tmp/ld-close-1130/combined.json)

## 24 题逐题结果

分数为通过轮数／有效评分轮数。用量和时长按五个成绩列的顺序排列。`M` 表示百万，`†` 表示部分请求缺少用量。

| 用例 | 英文任务 | 有 Skill、无核验 | 有 Skill、闭环 | 无 Skill、无核验 | DeepSeek Harness 有 Skill | DeepSeek Harness 无 Skill | 已知生成 tokens（M） | 采集墙钟（分钟） |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `t01` | Netflix Movies and TV Shows / Task 2 | 5/34 | 3/34 | 8/34 | 7/34 | 0/34 | 39.45／32.39／27.81／10.11／22.93 | 45.7／66.8／68.8／14.6／59.7 |
| `t02` | Netflix Movies and TV Shows / Task 3 | 18/36 | 32/36 | 21/36 | 22/36 | 9/36 | 9.53／16.25†／33.06／12.19／12.21 | 20.2／29.7／64.2／18.4／18.6 |
| `t03` | Netflix Movies and TV Shows / Task 4 | 12/32 | 15/32 | 13/32 | 11/32 | 7/32 | 15.17／22.99／18.56／13.87／15.87 | 21.2／37.4／24.7／15.1／29.0 |
| `t04` | NYC Restaurants Data / Task 2 | 8/33 | 11/33 | 11/33 | 3/33 | 7/33 | 18.30／12.90†／57.40／37.23／20.40 | 21.7／32.0／64.5／44.3／26.6 |
| `t05` | Kaggle Survey 2018 / Task 3 | 23/30 | 14/30 | 20/30 | 19/30 | 25/30 | 6.19／7.47／40.77／5.20／5.19 | 15.1／27.6／73.8／8.1／14.1 |
| `t06` | Kaggle Survey 2019 / Task 1 | 2/30 | 7/30 | 2/30 | 4/30 | 12/30 | 8.12／17.82／8.96／9.31／7.43 | 18.6／39.2／26.6／20.8／12.2 |
| `t07` | Kaggle Survey 2019 / Task 3 | 19/30 | 15/30 | 19/30 | 14/30 | 21/30 | 11.54／8.28／5.60／3.71／6.07 | 17.4／25.9／14.9／8.2／16.1 |
| `t08` | Kaggle Survey 2020 / Task 2 | 26/30 | 29/30 | 21/30 | 20/30 | 20/30 | 11.28／26.92／10.93／7.86／6.29 | 18.0／40.3／21.6／14.3／19.2 |
| `t09` | Kaggle Survey 2022 / Task 1 | 0/27 | 26/27 | 5/27 | 5/27 | 22/27 | 4.24／5.56／6.52／4.88／2.95 | 9.9／16.2／19.4／6.9／4.7 |
| `t10` | Kaggle Survey 2022 / Task 2 | 17/30 | 21/30 | 21/30 | 17/30 | 19/30 | 4.92†／5.45†／4.82／3.55／3.39 | 31.5／14.9／19.3／20.2／9.5 |
| `t11` | LearnPlatform COVID-19 Impact on Digital Learning / Task 2 | 20/30 | 19/30 | 19/30 | 19/30 | 16/30 | 11.69†／32.09†／6.95／8.49／10.41 | 34.3／70.9／23.4／25.5／20.3 |
| `t12` | LearnPlatform COVID-19 Impact on Digital Learning / Task 3 | 10/30 | 21/30 | 22/30 | 12/30 | 20/30 | 28.70／18.43†／12.71／6.55／5.33 | 49.9／51.2／34.9／17.2／12.1 |
| `t13` | World University Rankings / Task 3 | 13/23 | 16/23 | 14/23 | 11/23 | 12/23 | 2.87／4.73†／3.76／1.56／2.01 | 18.2／14.7／10.0／12.4／5.4 |
| `t14` | Marmara Region Earthquakes / Task 1 | 2/36 | 10/36 | 24/36 | 2/36 | 24/36 | 6.80†／13.94／23.04／8.23／9.16 | 46.5／31.0／30.7／47.6／10.5 |
| `t15` | Phase II WiDS Datathon 2022 / Task 1 | 18/40 | 25/40 | 21/40 | 21/40 | 18/40 | 12.65／27.19／34.00／10.76／12.31 | 70.4／52.8／41.7／45.9／18.6 |
| `t16` | Phase II WiDS Datathon 2022 / Task 3 | 7/36 | 11/36 | 20/36 | 23/36 | 6/36 | 10.76／19.30†／15.03／11.12／17.91 | 16.7／42.6／22.7／15.8／15.0 |
| `t17` | Water Potability / Task 1 | 14/34 | 21/34 | 26/34 | 19/34 | 11/34 | 6.83／15.03／11.36／10.50／11.38 | 42.7／32.2／35.1／13.2／21.7 |
| `t18` | CareerVillage.org / Task 1 | 24/30 | 26/30 | 29/30 | 21/30 | 22/30 | 2.83／7.74†／4.62／1.80／3.21 | 15.6／29.4／24.0／14.6／10.9 |
| `t19` | CareerVillage.org / Task 2 | 20/30 | 18/30 | 24/30 | 16/30 | 23/30 | 9.30／4.39／6.35／2.48／3.90 | 27.0／26.0／29.0／9.2／14.8 |
| `t20` | Data Science for Good: Kiva Crowdfunding / Task 1 | 28/37 | 19/37 | 24/37 | 15/37 | 29/37 | 21.12†／64.82†／39.64／26.80／29.52 | 48.5／112.6／45.7／19.5／36.8 |
| `t21` | PASSNYC / Task 1 | 27/30 | 15/30 | 3/30 | 15/30 | 27/30 | 4.70／6.69†／4.87／3.81／4.44 | 13.5／30.6／14.2／9.9／10.7 |
| `t22` | Big Data Derby 2022 / Task 1 | 2/35 | 4/35 | 3/35 | 2/35 | 4/35 | 103.77／31.81／33.72／19.89／38.17 | 108.9／76.4／58.8／27.5／28.7 |
| `t23` | March Madness Analytics / Task 1 | 1/32 | 5/32 | 4/32 | 3/32 | 4/32 | 27.26／108.07†／30.59／23.42／23.26 | 41.7／148.2／47.2／41.5／54.4 |
| `t24` | NFL Big Data Bowl 2023 / Task 1 | 27/42 | 26/42 | 16/42 | 28/42 | 18/42 | 32.14／34.90†／23.88／13.97／22.65 | 34.2／45.1／34.7／16.1／23.9 |

原对照的 `t06`、`t09`、`t19`、`t20` 以及闭环配置的 `t21` 有缺失评分，均使用原封存答复补齐。闭环 `t21` 只补第 30 轮，该轮得 0 分。闭环 `t23` 在最后一轮答复保存后记录退出异常，采集进程停止后封存了全部 32 份答复，32 轮评分均有效。[原对照补评索引](../../../.tmp/ld-close-1130/combined.json) · [闭环 `t21` 补评](../../../.tmp/ld-ve-1201/t21/score-personal/supplement/report.json) · [闭环 `t23` 采集](../../../.tmp/ld-ve-1201/t23/personal-volume/personal/report.json)

无 Skill personalAgent 的 `t02` 和 `t24` 首次采集与第一次复跑都在首轮遇到 MiniMax 流内 `internal_error`。表中两题采用 12 月 3 日第二次复跑的完整轨迹。两题从新会话补齐 78 轮有效评分，通过 37 轮。先前失败轨迹保留运行身份和用量记录。[首次采集](../../../.tmp/longds-base-1202-r2/report.json) · [第一次复跑](../../../.tmp/longds-base-1202-retry/report.json) · [t02 有效评分](../../../.tmp/longds-base-retry-1203/t02/judge/official/report.json) · [t24 有效评分](../../../.tmp/longds-base-retry-1203/t24/judge/official/report.json)

## 统计口径与测试条件

- LongDS v1.1 Lite 固定在 `6b448459c333ecc050a2e89fcc65c0e044d763ac`。五种配置在独立新会话中使用相同的英文原题和封存原件，生成模型均为 `MiniMax-M3.1-Flash` medium，沿用同一独立评分配置与资格。三种 personalAgent 配置均关闭通用目标核验和回答核验。闭环配置通过 `evals/data_analysis_loop_hook.py` 增加步骤级数据分析核验。Harness 版本为 `0.2.2-rc.5`，SDK 快照为 `4b399c39`。[24 题清单](../../../.tmp/longds-lite-minimax-20261128/cases.json) · [评分资格](../../../.tmp/ld-rerun-1129/code/judge-qualification/report.json) · [闭环源码快照](../../../.tmp/ld-vr-1201/code/identity.json) · [闭环计划](../../../.tmp/ld-vr-1201/plan.json)
- 原对照采集使用每题 60–120M tokens、每轮 40–80 次主决策和工具调用、单轮等待 3,600–7,200 秒、单次 Bash 60–120 秒。闭环和无 Skill 配置的首批使用每题 120M tokens、每轮 80 次主决策和工具调用、单轮等待 7,200 秒及单次 Bash 120 秒。无 Skill 列的 `t04`、`t12` 采用下文的 160 次预算。常规容器为 2 GiB。Harness 的 `t11` 使用 4 GiB。闭环和无 Skill 配置的 `t11` 使用 4 GiB、128 PID，`t19` 只读装入 NLTK 3.9.2 和英文停用词。缓存热度和服务负载随实际运行变化，未统一预热条件。[原对照预算与环境](../../evals/04-running-and-release.md#大原件与失败任务复跑) · [闭环预算与定向复跑](../../evals/04-running-and-release.md#评测-hook-装配)
- 两种有 Skill 的 personalAgent 配置与有 Skill 的 Harness 共用同版 `longds-bench` 技能。在 `t16` 首轮，有 Skill 的两个 personalAgent 实发请求均可见文件读取、搜索、Artifact 创建、Bash、技能加载、编辑、工作计划和状态报告。Harness 预检可见 `bash`、`read`、`write`、`edit`、`skill`，真实首轮加载该技能。这三种配置在该题首轮都用 Bash 执行 `pysession.py`，复用 Python 会话。[有 Skill、无核验实发请求](../../../.tmp/ld-rerun-1129/t16/personal-volume/personal/sdk/d4d5bbc632e94e5da18324fb90d39489.http.request.json) · [有 Skill、无核验首轮](../../../.tmp/ld-rerun-1129/t16/personal-volume/personal/turn-01.trace.json) · [闭环实发请求](../../../.tmp/ld-vd-1201/t16/personal-volume/personal/sdk/d6ccc22975034b92b86aa7804cdeec33.http.request.json) · [闭环首轮](../../../.tmp/ld-vd-1201/t16/personal-volume/personal/turn-01.trace.json) · [Harness 预检](../../../.tmp/ld-rerun-1129/preflight/harness/tool-preflight.json) · [Harness 首轮](../../../.tmp/ld-rerun-1129/t16/harness/turn-01.json)
- 无 Skill personalAgent 的评测快照关闭技能和会话 Goal 装配，步骤核验 Hook 为空。`t16` 首轮实发请求声明了 Bash、文件读取和搜索、Artifact 创建、编辑、工作计划、执行限制和状态报告。大附件预检覆盖 HTTP 上传、摘要核对、只读访问和跨轮 Bash。[评测快照差异](../../../.tmp/longds-base-1202-r2/code/assembly.patch) · [实际装配](../../../.tmp/longds-base-1202-r2/preflight/volume/personal/evaluation-assembly.json) · [t16 实发请求](../../../.tmp/longds-base-1202-r2/t16/volume/personal/sdk/d1dbac5f5133493c89826b79685923b6.http.request.json) · [大附件预检](../../../.tmp/longds-base-1202-r2/preflight/volume/personal/file-proof.json)
- 闭环的 5,464 次物理模型请求中，2,325 次用于步骤核验，26 次用于压缩核验历史。两项合计消耗 127.24M 已知 tokens，已计入 545.17M 生成用量。`t02`、`t03` 的实发请求都记录了紧随对应工具回执的核验失败意见。最终答复的独立评分在采集封存后进行。[闭环用量](../../../.tmp/ld-final-v-1201/report.json) · [反馈进入实发请求的样本](../../../.tmp/ld-vr-1201/feedback-smoke.json)
- 生成用量和时长按各列采用的采集轨迹统计。无 Skill 列的 `t02`、`t04`、`t12` 和 `t24` 使用表中采用的复跑轨迹。生成用量包含缓存输入。有 Skill、无核验配置有 6 次物理请求缺少用量，闭环有 28 次。缓存读取率以同时具备输入和缓存读取字段的记录进行加权，覆盖有 Skill、无核验配置 3,000 次物理请求、闭环 5,436 次物理请求、无 Skill 配置 3,473 次物理请求和 Harness 2,959 个模型步骤。Harness 的记录单位为模型步骤，物理请求和重试次数缺少完整覆盖。[闭环归档](../../../.tmp/ld-final-v-1201/report.json) · [原对照归档](../../../.tmp/ld-close-1130/combined.json)
- 采集时长排除独立评分。personalAgent 将 HTTP 上传计入采集窗口，Harness 在计时前准备工作区。24 题时长之和为单题时长相加。Harness 的物理模型请求时间区间覆盖不足，五种配置的 Runtime 耗时缺少共同口径。[personalAgent 采集计时](../../../.tmp/ld-rerun-1129/code/repo/evals/longDS/run_longds.py) · [Harness 采集计时](../../../.tmp/ld-rerun-1129/code/repo/evals/longDS/run_longds_harness.py)

逐题运行身份和评分来源见封存索引。[无 Skill 首批校验和](../../../.tmp/longds-base-1202-r2/archive-sha256.json) · [t02 与 t24 校验和](../../../.tmp/longds-base-retry-1203/archive-sha256.json) · [t04 与 t12 校验和](../../../.tmp/longds-budget-1203/archive-sha256.json) · [闭环汇总校验和](../../../.tmp/ld-final-v-1201/archive-sha256.json) · [原对照归档校验和](../../../.tmp/ld-close-1130/archive-sha256.json) · [公开评测问题记录](../public-eval-issues.md#longds-长程数据分析)

### DeepSeek Harness 无 Skill 运行条件

12 月 4 日无 Skill 批次沿用原 Harness 版本、SDK、容器镜像、持久 Bash 和文件工具。关闭 Skill 插件和目录挂载，首轮发送英文原题。按同一 24 题清单从独立新会话采集 777 轮，生成模型和独立评分沿用原配置。常规每题 120M tokens、单轮各 80 次模型步骤和工具调用，与无 Skill personalAgent 的配置对齐。为对齐 `t04`、`t12` 最新结果，这两题沿用 160 次，预算调整缘由见下节。单轮等待 7,200 秒，单次 Bash 120 秒，题内工具并行最多 4，最多并行 3 题。常规容器 2 GiB，`t11` 为 4 GiB 和 128 PID。独立评分每题上限 1M tokens。[原对照预算](../../evals/04-running-and-release.md#大原件与失败任务复跑)

表中采用的 24 个会话均已留存线上工具声明。线上请求和受控预检均只提供 `bash`、`read`、`write`、`edit`。受控预检覆盖持久 Bash、工具共享读写区和原件只读。该 Harness 镜像未安装 NLTK，`t19` 沿用该镜像。`t13` 的评分服务请求两次出错，使用原封存答复补齐了最后缺分的 3 轮。[受控工具预检](../../../.tmp/longds-dsh-noskill-1204/preflight/harness/tool-preflight.json) · [运行计划与身份](../../../.tmp/longds-dsh-noskill-1204/plan-resumed.json) · [采集与独立评分校验和](../../../.tmp/longds-dsh-noskill-1204/archive-sha256-resumed.json) · [定向复跑校验和](../../../.tmp/longds-dsh-noskill-1204/archive-sha256-retry.json) · [封存答复补评校验和](../../../.tmp/longds-dsh-noskill-1204/archive-sha256-recovery.json)

`t17` 首次采集在第 12 轮遇到 MiniMax 529/2064 过载，前三次请求均失败。该次留存 11 轮有效评分。用相同预算从新会话复跑。表中使用复跑采集与独立评分。[第 12 轮失败事件](../../../.tmp/longds-dsh-noskill-1204/t17/harness/turn-12.json)

### t04 和 t12 扩大预算复跑

12 月 3 日两题各从新会话执行。沿用原无 Skill、Goal 和运行时核验的快照，合入已验证的无人值守流程工具投影和相应提示。由于 `t04` 原首轮同时到达 80 次主决策和 80 次工具调用，两题将这两个单轮上限从 80 提至 160。每题累计上限为 120M tokens，每轮等待 7,200 秒，单次 Bash 120 秒，每题独立评分 1M tokens。两题并行，每个会话使用独立容器与数据库。[复跑身份与预算](../../../.tmp/longds-budget-1203/plan.json) · [t04 原采集](../../../.tmp/longds-base-1202-r2/t04/volume/personal/report.json) · [投影验收](../../optimization/to_verify/conversation-control-tools.md#无人值守评测的流程控制)

`t04` 首轮用 15 次主决策和 14 次工具调用交付。`t12` 第 15 轮返回 `answer`，后续 15 轮全部交付。独立评分仍将第 15 轮判为未通过。两题所有轮次均在原 80 次上限内交付，本次结果无法单独归因于扩大预算。汇总表采用两题本次封存的采集轨迹及相应评分。[t04 首轮轨迹](../../../.tmp/longds-budget-1203/t04/volume/personal/turn-01.trace.json) · [t12 第 15 轮响应](../../../.tmp/longds-budget-1203/t12/volume/personal/turn-15.response.json) · [t12 独立评分](../../../.tmp/longds-budget-1203/t12/judge/official/report.json)
