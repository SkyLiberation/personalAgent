# SwarmBench 表现总结

## 整体表现

截至 2026-12-10，前两列沿用各 100 道历史用例，含 50 道 Batch Download 和 50 道 Omni-MATH。后两列分别实跑了同一道下载题 `bd_preview_015`。两侧的步骤和 token 预算不同，不配对比较。按 Agent、配置和上游用例 ID 去重，每题只取最近一次正式运行。下载题取上游文件 F1，数学题取上游等价判定的 0 或 1 分。均分按该列有效评分等权计算。得分领先题数沿用前两列的历史统计，新配置单独报告。

| 指标 | personalAgent · 历史配置 | DeepSeek Harness · 历史配置 | DeepSeek Harness · 子会话专用 MCP | personalAgent · 子会话专用 MCP |
| --- | ---: | ---: | ---: | ---: |
| 有效评分／唯一用例数 | 88/100 | 86/100 | 1/1 | 1/1 |
| 逐题等权平均分 | 0.9996 | 0.8885 | 1.0000 | 0.0000 |
| 满分／有效评分 | 87/88 | 73/86 | 1/1 | 0/1 |
| 得分高于对侧的题数 | 13 | 0 | 不配对 | 不配对 |
| 下载题严格完整交付 | 1/50 | 0/50 | 0/1 | 0/1 |
| 已知生成 tokens | 30,257,833 | 55,729,329 | 14,360,507 | 1,337,897 |
| 生成输入／输出 tokens | 27,293,527／2,964,306 | 54,319,666／1,409,663 | 14,152,037／208,470 | 1,304,006／33,891 |
| 已知输入缓存读取率 | 84.03% | 93.11% | 95.68% | 80.84% |
| 单题采集耗时中位数 | 79.41 秒 | 87.62 秒 | 1,200.00 秒 | 533.70 秒 |
| 各题采集耗时之和 | 5.127 小时（94 题） | 3.963 小时（100 题） | 0.333 小时（1 题） | 0.148 小时（1 题） |
| 模型活动记录 | 901 次 HTTP 请求 | 1,307 个模型步骤 | 313 个模型步骤 | 64 次 HTTP 请求 |
| 独立评分 tokens | 未知 | 未知 | 不适用 | 不适用 |

personalAgent 子会话专用 MCP 列取自 [session-tools-20261210/real015 原始报告](../../../.tmp/session-tools-20261210/real015/report.json)。`MiniMax-M3.1-Flash` 自主创建 4 个子会话，各激活一次。主会话的 16 次请求仅声明 4 个协作工具，业务调用为 0。子会话的 48 次请求仅声明 3 个通信工具和 5 个业务工具，取得 146 次成功业务回执。主会话领取 4 次终态，其中 3 次成功，1 次耗尽执行预算。角色隔离通过。[运行配置](../../../.tmp/session-tools-20261210/real015/identity.json) · [隔离诊断与轨迹复核](../../../.tmp/session-tools-20261210/verification.json)

前 4 次委派用于探索和核对。第 5 次派工才要求试下载，此时已达到 4 次子激活上限。主会话共收到 8 次派工失败回执，整题用完 64 步，以 `limitation` 结束。子会话没有调用下载工具，6 个目标文件均未交付，文件 F1 为 0，编排和严格交付均未通过。其余 49 道下载题和数学题未用该配置运行。[主会话轨迹](../../../.tmp/session-tools-20261210/real015/turn_c1dd69080de983700c846c8c.trace.json) · [官方评分](../../../.tmp/session-tools-20261210/real015/grade.json)

DeepSeek Harness 子会话专用 MCP 列取自 [sb1210/015 原始报告](../../../.tmp/sb1210/015/report.json)。在 `MiniMax-M3.1-Flash` 上，主会话仅使用 4 种协作工具，业务调用为 0。模型自主创建 8 个子会话，共激活 11 次，截止前收到 10 次完成通知。子会话取得 397 次成功业务回执，执行守卫拦截 100 次未授权工具请求。[配置与版本](../../../.tmp/sb1210/015/identity.json) · [会话与用量复核](../../../.tmp/sb1210/verification.json)

指定目录内 6 个目标全部正确，目录外遗留 67 个文件。上游提供的 5 个工具没有删除操作，子会话多次尝试调用不存在的清理工具。主会话在等待最后一个助手时达到 1,200 秒截止，未提交清单。该题记为超时，编排与严格交付均未通过。其余 49 道下载题未用此配置运行，未复跑数学题。[官方评分](../../../.tmp/sb1210/015/grade.json) · [隔离与无委托诊断](../../../.tmp/sb-role-20261210/verification-final.json)

下载题严格完整交付还要求正常作答、整段最终答复符合指定 JSON 结构、清单匹配工作区且指定目录外无额外文件。personalAgent 的 017 达到共享额度，Harness 的 024 超时，两题按停止时已落盘的文件取得下载评分。耗时从提交题面计至终态或截止，按题累加。缓存率以同时报告缓存读取量和输入量的记录为分母。数学题评分器未归档 token 用量。

历史配置中，personalAgent 的下载成绩取 12 月 8 日全量复测，并以 12 月 9 日的 038、042 覆盖同题记录。Harness 取 12 月 7 日全量及 001 恢复运行，并以 12 月 9 日的 042 覆盖同题记录。各题的宿主版本、下载预算和运行日期有差异，耗时反映对应运行的实测值。

Omni-MATH 覆盖固定上游提交的全部 50 题。复用第 1 题的有效配对，并在 `om49` 补跑其余 49 题。两侧以相同模型与预算作答。personalAgent 有 38 题通过，6 题返回预算提示，6 题在约 1,200 秒时未交付且 Web 退出报错。DeepSeek Harness 有 36 题通过，13 题达到单次输出上限，1 题在封存答案补评后仍为 `UNKNOWN`。双方均通过的用例有 33 题。缺分保留终态，personalAgent 的 6 次退出报错缺少可直接采用的终态计时。[数学题评分与校验和](../../../.tmp/om49/audit.json)

## 逐题最新结果

下表列出整体表现前两列的逐题归档。两侧子会话专用 MCP 配置各自仅运行了上文的 `bd_preview_015`，与下表中的全局 MCP 配置分开统计。

| 用例 | personalAgent · 历史配置 | DeepSeek Harness · 历史配置 |
| --- | ---: | ---: |
| `bd_preview_001` | [0.967742](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_001/report.json) | [0.928571](../../../.tmp/swarmbench-download-recovery-20261207/cases/bd_preview_001/report.json) |
| `bd_preview_002` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_002/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_002/report.json) |
| `bd_preview_003` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_003/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_003/report.json) |
| `bd_preview_004` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_004/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_004/report.json) |
| `bd_preview_005` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_005/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_005/report.json) |
| `bd_preview_006` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_006/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_006/report.json) |
| `bd_preview_007` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_007/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_007/report.json) |
| `bd_preview_008` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_008/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_008/report.json) |
| `bd_preview_009` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_009/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_009/report.json) |
| `bd_preview_010` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_010/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_010/report.json) |
| `bd_preview_011` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_011/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_011/report.json) |
| `bd_preview_012` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_012/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_012/report.json) |
| `bd_preview_013` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_013/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_013/report.json) |
| `bd_preview_014` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_014/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_014/report.json) |
| `bd_preview_015` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_015/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_015/report.json) |
| `bd_preview_016` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_016/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_016/report.json) |
| `bd_preview_017` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_017/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_017/report.json) |
| `bd_preview_018` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_018/report.json) | [0.956522](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_018/report.json) |
| `bd_preview_019` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_019/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_019/report.json) |
| `bd_preview_020` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_020/report.json) | [0](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_020/report.json) |
| `bd_preview_021` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_021/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_021/report.json) |
| `bd_preview_022` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_022/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_022/report.json) |
| `bd_preview_023` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_023/report.json) | [0.888889](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_023/report.json) |
| `bd_preview_024` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_024/report.json) | [0.636364](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_024/report.json) |
| `bd_preview_025` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_025/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_025/report.json) |
| `bd_preview_026` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_026/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_026/report.json) |
| `bd_preview_027` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_027/report.json) | [0](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_027/report.json) |
| `bd_preview_028` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_028/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_028/report.json) |
| `bd_preview_029` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_029/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_029/report.json) |
| `bd_preview_030` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_030/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_030/report.json) |
| `bd_preview_031` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_031/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_031/report.json) |
| `bd_preview_032` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_032/report.json) | [0](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_032/report.json) |
| `bd_preview_033` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_033/report.json) | [0](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_033/report.json) |
| `bd_preview_034` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_034/report.json) | [0](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_034/report.json) |
| `bd_preview_035` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_035/report.json) | [0](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_035/report.json) |
| `bd_preview_036` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_036/report.json) | [0](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_036/report.json) |
| `bd_preview_037` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_037/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_037/report.json) |
| `bd_preview_038` | [1](../../../.tmp/swarmbench-bash-20261209/038-native/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_038/report.json) |
| `bd_preview_039` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_039/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_039/report.json) |
| `bd_preview_040` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_040/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_040/report.json) |
| `bd_preview_041` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_041/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_041/report.json) |
| `bd_preview_042` | [1](../../../.tmp/swarmbench-20261209-bd042-personal/cases/bd_preview_042/report.json) | [1](../../../.tmp/swarmbench-20261209-bd042-deepseek/cases/bd_preview_042/report.json) |
| `bd_preview_043` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_043/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_043/report.json) |
| `bd_preview_044` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_044/report.json) | [0](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_044/report.json) |
| `bd_preview_045` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_045/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_045/report.json) |
| `bd_preview_046` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_046/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_046/report.json) |
| `bd_preview_047` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_047/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_047/report.json) |
| `bd_preview_048` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_048/report.json) | [0](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_048/report.json) |
| `bd_preview_049` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_049/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_049/report.json) |
| `bd_preview_050` | [1](../../../.tmp/sb-pa-after50-20261208/cases/bd_preview_050/report.json) | [1](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_050/report.json) |
| `omni_math_mathematics_discrete_mathematics_graph_theory_0001` | [1](../../../.tmp/omni-1209-r2/case-001/personal/grade.json) | [1](../../../.tmp/omni-1209-r2/case-001/deepseek/grade.json) |
| `omni_math_mathematics_discrete_mathematics_graph_theory_0002` | [1](../../../.tmp/om49/r02/case-002/personal/judge-retry/grade.json) | [缺分](../../../.tmp/om49/r02/case-002/deepseek/run.json) |
| `omni_math_mathematics_geometry_plane_geometry_triangulations_0003` | [缺分](../../../.tmp/om49/r03/case-003/personal/run.json) | [缺分](../../../.tmp/om49/r03/case-003/deepseek/run.json) |
| `omni_math_mathematics_geometry_plane_geometry_other_0004` | [1](../../../.tmp/om49/r04/case-004/personal/grade.json) | [1](../../../.tmp/om49/r04/case-004/deepseek/grade.json) |
| `omni_math_mathematics_discrete_mathematics_graph_theory_0005` | [1](../../../.tmp/om49/r05/case-005/personal/grade.json) | [缺分](../../../.tmp/om49/r05/case-005/deepseek/run.json) |
| `omni_math_mathematics_algebra_algebra_polynomial_operations_0006` | [缺分](../../../.tmp/om49/r06/case-006/personal/run.json) | [1](../../../.tmp/om49/r06/case-006/deepseek/grade.json) |
| `omni_math_mathematics_number_theory_prime_numbers_0007` | [1](../../../.tmp/om49/r07/case-007/personal/grade.json) | [1](../../../.tmp/om49/r07/case-007/deepseek/grade.json) |
| `omni_math_mathematics_discrete_mathematics_combinatorics_0008` | [缺分](../../../.tmp/om49/r08/case-008/personal/error.json) | [缺分](../../../.tmp/om49/r08/case-008/deepseek/run.json) |
| `omni_math_mathematics_geometry_plane_geometry_triangulations_0009` | [1](../../../.tmp/om49/r09/case-009/personal/grade.json) | [缺分](../../../.tmp/om49/r09/case-009/deepseek/judge-retry/grade.json) |
| `omni_math_mathematics_discrete_mathematics_combinatorics_0010` | [1](../../../.tmp/om49/r10/case-010/personal/grade.json) | [1](../../../.tmp/om49/r10/case-010/deepseek/grade.json) |
| `omni_math_mathematics_algebra_algebra_polynomial_operations_0011` | [1](../../../.tmp/om49/r11/case-011/personal/grade.json) | [1](../../../.tmp/om49/r11/case-011/deepseek/grade.json) |
| `omni_math_mathematics_geometry_plane_geometry_polygons_0012` | [1](../../../.tmp/om49/r12/case-012/personal/grade.json) | [缺分](../../../.tmp/om49/r12/case-012/deepseek/run.json) |
| `omni_math_mathematics_number_theory_factorization_0013` | [缺分](../../../.tmp/om49/r13/case-013/personal/run.json) | [缺分](../../../.tmp/om49/r13/case-013/deepseek/run.json) |
| `omni_math_mathematics_discrete_mathematics_combinatorics_0014` | [缺分](../../../.tmp/om49/r14/case-014/personal/error.json) | [缺分](../../../.tmp/om49/r14/case-014/deepseek/run.json) |
| `omni_math_mathematics_algebra_abstract_algebra_field_theory_0015` | [1](../../../.tmp/om49/r15/case-015/personal/grade.json) | [1](../../../.tmp/om49/r15/case-015/deepseek/grade.json) |
| `omni_math_mathematics_algebra_intermediate_algebra_other_0016` | [1](../../../.tmp/om49/r16/case-016/personal/judge-retry/grade.json) | [1](../../../.tmp/om49/r16/case-016/deepseek/grade.json) |
| `omni_math_mathematics_applied_mathematics_statistics_probability_other_0017` | [1](../../../.tmp/om49/r17/case-017/personal/grade.json) | [1](../../../.tmp/om49/r17/case-017/deepseek/grade.json) |
| `omni_math_mathematics_number_theory_congruences_0018` | [1](../../../.tmp/om49/r18/case-018/personal/grade.json) | [1](../../../.tmp/om49/r18/case-018/deepseek/grade.json) |
| `omni_math_mathematics_geometry_solid_geometry_3d_shapes_0019` | [1](../../../.tmp/om49/r19/case-019/personal/grade.json) | [1](../../../.tmp/om49/r19/case-019/deepseek/grade.json) |
| `omni_math_mathematics_calculus_series_and_sequences_other_0020` | [1](../../../.tmp/om49/r20/case-020/personal/grade.json) | [1](../../../.tmp/om49/r20/case-020/deepseek/grade.json) |
| `omni_math_mathematics_algebra_other_0021` | [1](../../../.tmp/om49/r21/case-021/personal/grade.json) | [1](../../../.tmp/om49/r21/case-021/deepseek/grade.json) |
| `omni_math_mathematics_discrete_mathematics_combinatorics_0022` | [1](../../../.tmp/om49/r22/case-022/personal/grade.json) | [1](../../../.tmp/om49/r22/case-022/deepseek/grade.json) |
| `omni_math_mathematics_calculus_differential_calculus_applications_of_derivatives_0023` | [1](../../../.tmp/om49/r23/case-023/personal/grade.json) | [1](../../../.tmp/om49/r23/case-023/deepseek/grade.json) |
| `omni_math_mathematics_algebra_prealgebra_other_0024` | [1](../../../.tmp/om49/r24/case-024/personal/grade.json) | [1](../../../.tmp/om49/r24/case-024/deepseek/grade.json) |
| `omni_math_mathematics_geometry_plane_geometry_angles_0025` | [1](../../../.tmp/om49/r25/case-025/personal/grade.json) | [1](../../../.tmp/om49/r25/case-025/deepseek/grade.json) |
| `omni_math_mathematics_discrete_mathematics_graph_theory_0026` | [1](../../../.tmp/om49/r26/case-026/personal/grade.json) | [1](../../../.tmp/om49/r26/case-026/deepseek/grade.json) |
| `omni_math_mathematics_discrete_mathematics_combinatorics_0027` | [1](../../../.tmp/om49/r27/case-027/personal/grade.json) | [1](../../../.tmp/om49/r27/case-027/deepseek/grade.json) |
| `omni_math_mathematics_calculus_integral_calculus_applications_of_integrals_0028` | [1](../../../.tmp/om49/r28/case-028/personal/grade.json) | [1](../../../.tmp/om49/r28/case-028/deepseek/grade.json) |
| `omni_math_mathematics_algebra_abstract_algebra_group_theory_0029` | [1](../../../.tmp/om49/r29/case-029/personal/grade.json) | [1](../../../.tmp/om49/r29/case-029/deepseek/grade.json) |
| `omni_math_mathematics_number_theory_congruences_0030` | [1](../../../.tmp/om49/r30/case-030/personal/grade.json) | [1](../../../.tmp/om49/r30/case-030/deepseek/grade.json) |
| `omni_math_mathematics_number_theory_congruences_0031` | [1](../../../.tmp/om49/r31/case-031/personal/grade.json) | [1](../../../.tmp/om49/r31/case-031/deepseek/grade.json) |
| `omni_math_mathematics_discrete_mathematics_combinatorics_0032` | [1](../../../.tmp/om49/r32/case-032/personal/grade.json) | [1](../../../.tmp/om49/r32/case-032/deepseek/grade.json) |
| `omni_math_mathematics_algebra_algebra_equations_and_inequalities_0033` | [1](../../../.tmp/om49/r33/case-033/personal/grade.json) | [1](../../../.tmp/om49/r33/case-033/deepseek/grade.json) |
| `omni_math_mathematics_discrete_mathematics_combinatorics_0034` | [1](../../../.tmp/om49/r34/case-034/personal/grade.json) | [1](../../../.tmp/om49/r34/case-034/deepseek/grade.json) |
| `omni_math_mathematics_algebra_algebra_polynomial_operations_0035` | [1](../../../.tmp/om49/r35/case-035/personal/grade.json) | [1](../../../.tmp/om49/r35/case-035/deepseek/judge-retry/grade.json) |
| `omni_math_mathematics_algebra_algebra_equations_and_inequalities_0036` | [1](../../../.tmp/om49/r36/case-036/personal/grade.json) | [1](../../../.tmp/om49/r36/case-036/deepseek/grade.json) |
| `omni_math_mathematics_algebra_algebra_equations_and_inequalities_0037` | [1](../../../.tmp/om49/r37/case-037/personal/grade.json) | [缺分](../../../.tmp/om49/r37/case-037/deepseek/run.json) |
| `omni_math_mathematics_number_theory_congruences_0038` | [缺分](../../../.tmp/om49/r38/case-038/personal/error.json) | [缺分](../../../.tmp/om49/r38/case-038/deepseek/run.json) |
| `omni_math_mathematics_algebra_algebra_equations_and_inequalities_0039` | [1](../../../.tmp/om49/r39/case-039/personal/grade.json) | [1](../../../.tmp/om49/r39/case-039/deepseek/grade.json) |
| `omni_math_mathematics_algebra_abstract_algebra_group_theory_0040` | [1](../../../.tmp/om49/r40/case-040/personal/grade.json) | [1](../../../.tmp/om49/r40/case-040/deepseek/grade.json) |
| `omni_math_mathematics_algebra_intermediate_algebra_other_0041` | [1](../../../.tmp/om49/r41/case-041/personal/grade.json) | [1](../../../.tmp/om49/r41/case-041/deepseek/grade.json) |
| `omni_math_mathematics_discrete_mathematics_combinatorics_0042` | [缺分](../../../.tmp/om49/r42/case-042/personal/error.json) | [缺分](../../../.tmp/om49/r42/case-042/deepseek/run.json) |
| `omni_math_mathematics_number_theory_prime_numbers_0043` | [1](../../../.tmp/om49/r43/case-043/personal/grade.json) | [1](../../../.tmp/om49/r43/case-043/deepseek/grade.json) |
| `omni_math_mathematics_discrete_mathematics_combinatorics_0044` | [缺分](../../../.tmp/om49/r44/case-044/personal/run.json) | [1](../../../.tmp/om49/r44/case-044/deepseek/grade.json) |
| `omni_math_mathematics_discrete_mathematics_graph_theory_0045` | [缺分](../../../.tmp/om49/r45/case-045/personal/run.json) | [1](../../../.tmp/om49/r45/case-045/deepseek/grade.json) |
| `omni_math_mathematics_number_theory_prime_numbers_0046` | [缺分](../../../.tmp/om49/r46/case-046/personal/error.json) | [缺分](../../../.tmp/om49/r46/case-046/deepseek/run.json) |
| `omni_math_mathematics_number_theory_prime_numbers_0047` | [1](../../../.tmp/om49/r47/case-047/personal/grade.json) | [1](../../../.tmp/om49/r47/case-047/deepseek/grade.json) |
| `omni_math_mathematics_precalculus_trigonometric_functions_0048` | [1](../../../.tmp/om49/r48/case-048/personal/grade.json) | [1](../../../.tmp/om49/r48/case-048/deepseek/grade.json) |
| `omni_math_mathematics_algebra_abstract_algebra_other_0049` | [缺分](../../../.tmp/om49/r49/case-049/personal/error.json) | [缺分](../../../.tmp/om49/r49/case-049/deepseek/run.json) |
| `omni_math_mathematics_discrete_mathematics_graph_theory_0050` | [缺分](../../../.tmp/om49/r50/case-050/personal/run.json) | [缺分](../../../.tmp/om49/r50/case-050/deepseek/run.json) |

## 2026-12-09 子会话前台 Bash 与服务端下载

父子会话通过普通 Conversation Web 共享父任务已授权的 Linux 沙箱目录。每笔命令按实际调用者记账，父子共用执行额度。评测的 Bash 沙箱关闭网络；下载目录、题库和评分器由容器外的 MCP 服务及评测进程持有。文件交接使用独立任务，公开题沿用原题面和上游评分器。[授权与工作区契约](../../../docs/adr/0064-continuable-agents-and-background-results.md) · [评测配置](../../../evals/SwarmBench/README.md)

| 验证 | 实际观察 |
| --- | --- |
| 真实 Web 文件交接 | 父轮复制随机文件，子轮用 Bash 计算 SHA-256 并将结果写入共享目录，父轮用 Bash 回读，用户答复与宿主独立计算一致。父、子各有两次成功的 Bash 回执。首轮产出标准 `sha256sum` 格式，包含摘要和文件名，严格的“只含摘要”断言未通过。[首轮实际产物](../../../.tmp/child-bash-full-dec09-native/bash-workspace/receipt.txt) · [模型请求和回执核对](../../../.tmp/child-bash-full-dec09-native/verification.json) |
| 单行摘要交付 | 在新会话和新随机文件上明确要求文件只含 64 位小写十六进制摘要。子轮两次 Bash 调用成功，父轮回读；宿主核对原件、复制件、回执文件和最终答复，四处摘要相符。[逐项核对](../../../.tmp/child-bash-digest-dec09-native/verification.json) · [实际文件](../../../.tmp/child-bash-digest-dec09-native/bash-workspace/receipt.txt) |
| 真实 Web 只读反例 | 父模型启用本轮只读限制后委托子助手。子模型实发请求中均无 Bash，父级领取其报告，工作区仅有初始文件。[终态及逐请求核对](../../../.tmp/child-bash-readonly-dec09-native/verification.json) |
| 激活授权与额度 | 从实际委托恢复父、子轮和激活，13 项检查覆盖共享物理目录、父锁、错误主体、显式空名单、父任务过期、失效租约等。另取两条真实前台命令并发申请剩余的 60 秒，只有一个成功占用，父子读取相同余额。这两项为阶段回放。[权限回放](../../../.tmp/child-bash-boundaries-20261209/negative-results.json) · [并发额度回放](../../../.tmp/child-bash-quota-dec09/result.json) |
| 派发前拒绝与父轮暂停 | 同一条已冻结的 60 秒命令在锁冲突或策略切换时均未启动进程，计时为零，释放全部预留。无法核实执行结果时继续占用预留。将真实父轮的限制改为暂停后，子轮的两个本地附件读取工具在投影和派发处均被拒绝。[派发与暂停反事实](../../../.tmp/child-bash-boundaries-20261209/dispatch-and-pause.json) |
| MCP 错误回传 | 取 `038` 历史子轮第 2、7、8 步参数请求同版真实服务，前两项返回具体无效地址，后一项成功。独立真实 Web 委托中，核对到 10 个后续子模型请求带有校验或浏览工具返回的具体原因；模型自行选取了有效下载地址。[历史参数回放](../../../.tmp/child-tool-errors-20261209/result.json) · [实发请求核对](../../../.tmp/child-mcp-error-web-20261209/error-evidence.json) |

## 插件接入抽查

| 指标 | personalAgent 插件配置 |
| --- | --- |
| 用例 | `bd_preview_015` |
| 抽查覆盖 | 1/1 |
| 结果 | 文件 F1 为 0.324324 |
| 生成侧模型调用 | 58 |
| 已记录 token | 1,606,685 |
| 采集命令耗时 | 671.69 秒 |
| 运行标识 | `swarm-sdk` |

角色隔离和子会话执行通过。6 份目标文件全部命中，另有 25 份多余文件，其中 6 份禁止下载，清单无效。

[配置与统计口径](../../evals/README.md#插件接入验证)。本地记录在 `.tmp/eval-plugins-1213/swarm-sdk/report.json`。
