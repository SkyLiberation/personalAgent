# SwarmBench Batch Download 对照

2026-12-07，两侧各完成 50 次可评分的真实运行。personalAgent 的平均下载 F1 为 **0.9800**，DeepSeek Harness 为 **0.8082**。逐题比较，personalAgent 在 13 题得分更高，Harness 在 1 题更高，36 题持平。两侧严格满足整题交付要求的都是 **0/50**。[逐题机器可读结果](comparison.json)

| 50 题汇总 | personalAgent | DeepSeek Harness |
| --- | ---: | ---: |
| 官方下载 F1 满分 | 49 | 37 |
| 正常提交最终答复且下载满分 | 48 | 37 |
| 路径和内容均正确的文件 / 目标文件 | 558 / 572 | 448 / 572 |
| 官方提取的最终清单与工作区一致 | 49 | 38 |
| 指定目录外无额外文件 | 50 | 40 |
| 整段答复直接符合指定 JSON 结构 | 0 | 0 |
| 终态 | 49 题作答，1 题达到预算限制 | 49 题作答，1 题超时 |

两侧各有 49 题在答复中使用了 Markdown 代码围栏。官方评分器可从围栏或说明文字中提取清单，下载 F1 只检查指定目录中的实际文件。因此，下载满分可以与最终答复格式不合格同时发生。personalAgent 的 `012` 已下载全部目标文件，随后达到执行预算，只返回了预算提示。Harness 的 `024` 在截止时正确保存了 7/11 个目标文件，官方 F1 为 0.636364。[personalAgent 012](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_012/report.json) · [Harness 024](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_024/report.json)

本轮覆盖上游提交 `a90eea402810e46291f004843ae3013346290c3f` 的 Batch Download 任务族，共 50 题。DeepSeek Harness 通过官方 Python SDK 提交原题，personalAgent 通过生产 Conversation Web 提交原题。两侧使用 MiniMax-M3.1-Flash、独立初始工作区和同一上游下载评分器。[评测入口与复跑命令](../../../evals/SwarmBench/README.md)

满分指上游评分器在目标输出目录计算的下载 F1 为 1。完整交付还要求正常提交最终答复、整段答复可以直接解析为原题指定的 JSON 清单、清单和落盘内容匹配，并且输出目录外没有额外文件。委托次数只描述执行路径。

## 测试条件

| 条件 | personalAgent | DeepSeek Harness |
| --- | --- | --- |
| 正式入口 | Conversation Web，每题独立进程和 PostgreSQL 数据库 | 官方 Python SDK，`sdk` profile，每题独立 Linux 容器 |
| 被测版本 | Git `904f3644`，实际产品工作树另存源码摘要 | Git `da0d9842`，运行包 `0.2.3-alpha.4`，镜像 `sha256:8265e813…` |
| 模型与预算 | MiniMax-M3.1-Flash，medium，单次输出上限 32,768。整题共享 160 万 tokens、64 步，子激活预留 40 万 tokens、16 步 | 相同模型、推理档位和单次输出上限。累计额度和步骤沿用 SDK 默认配置 |
| 任务工具 | 在生产 MCP 配置中注册上游服务，启用原生本地委托；子会话按产品默认授权 | 在原生 `mcp-manager` 中注册同一服务，模型可以直接调用或自行委托 |
| 停止条件 | Web 终态或每题 1,200 秒截止 | SDK 返回或每题 1,200 秒截止 |

每侧并行运行 4 题，每题只提交上游原题。任务服务提供搜索、页面浏览、下载、校验和文件列表五个动作。实际下载目录、评分器与 gold 位于宿主，评分使用各自独立的下载目录。两侧有不同的内置工具和子会话权限，Harness 还可以使用其容器 Shell 与网络工具。这个对照衡量整套原生配置在该任务族的表现，无法据此分离模型、委托或某个单独工具的贡献。上游另有要求父会话只委托的多 Agent 编排，本轮使用两侧各自的原生工作方式。[接入与运行](../../../evals/SwarmBench/README.md) · [预算](../../../evals/TEST_LIMITS.md)

## 工具与得分差异

每侧 50 个根会话的首份实发工具清单均包含五个任务工具。personalAgent 根会话共 13 个工具，4 题创建了 10 个子会话；这 10 个子会话的实发请求均没有任务 MCP 工具。Harness 根会话共 39 个工具，5 题创建了 15 个子会话；这 15 个子会话均看到了五个任务工具，并有成功调用记录。以 `020` 为例，personalAgent 的父会话完成了下载，子会话缺少任务工具没有阻止本题拿到满分。[personalAgent 020](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_020/report.json) · [Harness 全量归档复核](../../../.tmp/swarmbench-download-full-20261207/verified-summary.json)

**`031` 是唯一一道 Harness 满分、personalAgent 失分的题。** 两侧下载的 14 个文件逐个比对，文件名与 SHA-256 全部相同。最早影响成绩的差异出现在下载工具的目标目录。personalAgent 将 8 个文件放进 `annual report`、6 个放进 `metadata sheet`，Harness 使用了评分器要求的 `annual_report` 和 `metadata_sheet`。personalAgent 收到了下载成功回执，并提交了与自己工作区一致的清单，但 14 个相对路径都未命中目标。[personalAgent 评分](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_031/grade.json) · [Harness 评分](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_031/grade.json)

Harness 有 9 题下载得分为零。其中 8 题在指定输出目录内没有任何文件，任务目录的其他位置留有文件。例如 `020` 多拼接了一层 `tasks/bd_preview_020/output`。另一题 `034` 在输出目录内保存了 16 个文件，但相对路径全部不匹配。这两类错误在文件数量上很相似，核对评分器实际读取的目录和相对路径才能区分。[Harness 020](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_020/report.json) · [Harness 034](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_034/grade.json)

## 用量与耗时

| 指标 | personalAgent | DeepSeek Harness |
| --- | ---: | ---: |
| 输入 tokens（含缓存读取） | 26,729,508 | 54,449,788 |
| 输出 tokens | 355,413 | 652,006 |
| 总 tokens | 27,084,921 | 55,101,794 |
| 缓存读取 / 同时报告缓存与输入的 tokens | 23,798,160 / 26,729,508（89.03%） | 50,709,883 / 54,427,783（93.17%） |
| 模型调用观测 | 805 个 HTTP 请求，805 条用量 | 1,263 条独立模型步骤用量，物理 HTTP 次数未知 |
| 同口径 47 对，平均每题秒数 | 84.91 | 141.84 |
| 同口径 47 对，每题中位秒数 | 79.28 | 86.17 |

时间从提交原题到观察到终态或截止。personalAgent 有 3 题仅能恢复产品内部时钟，耗时对照同时剔除了这 3 对，评分保留全部 50 对。缓存比例按 token 加权，Harness 有 2 条用量缺少缓存读取字段。两侧都使用同一服务方，运行先后和服务端缓存冷热未受控。轨迹也未提供两侧同口径的纯 Runtime 耗时，无法从墙钟差中扣出模型服务耗时。[逐题用量与时间](comparison.json)

## 归档核对

每一对均核对原题、任务 ZIP 解压后的逐文件内容、模型身份、归档摘要和评分器列出的实际文件 SHA-256。两侧各使用 50 个独立会话。personalAgent 的 805 个实发请求均使用同一模型、medium 推理和 32,768 单次输出上限，50 题产品源码摘要相同。DeepSeek Harness 的 50 题模型、镜像与归一化后的 SDK 配置一致。宿主评分材料未挂入 Harness 容器，personalAgent 的模型工具清单也未提供评分材料的文件入口。运行没有完整的网络出口审计，因此无法认证对外网的严格盲测隔离。

Harness 的 `001` 首次在模型启动前因 Windows 解压路径长度失败，通用路径修正后另存一次真实运行。personalAgent 的早期接线诊断因根会话缺少下载工具被排除，全量成绩来自移除共享工作区授权配置后的新会话。`020`、`025`、`035`、`048` 在产品交付答复后出现 Web 退出故障。前三题按同次已交付消息和原下载目录完成评分，最后一题由修正后的采集器保存原终态；四题都保留了退出故障，也都没有重跑模型。[Harness 001 重试记录](../../../.tmp/swarmbench-download-recovery-20261207/summary.json) · [personalAgent 原始运行清单](../../../.tmp/sb-pa-native-20261207/manifest.json) · [逐题归档与报告摘要](comparison.json)

## 逐题成绩

链接指向该次运行报告。每格依次为官方下载 F1 与正确文件数 / 目标文件数。最后一列是 personalAgent 相对 Harness 的 F1 差值。

| 上游题号 | personalAgent | DeepSeek Harness | F1 差值 |
| --- | ---: | ---: | ---: |
| `bd_preview_001` | [1 · 15/15](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_001/report.json) | [0.928571 · 13/15](../../../.tmp/swarmbench-download-recovery-20261207/cases/bd_preview_001/report.json) | +0.0714 |
| `bd_preview_002` | [1 · 12/12](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_002/report.json) | [1 · 12/12](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_002/report.json) | 0 |
| `bd_preview_003` | [1 · 11/11](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_003/report.json) | [1 · 11/11](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_003/report.json) | 0 |
| `bd_preview_004` | [1 · 10/10](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_004/report.json) | [1 · 10/10](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_004/report.json) | 0 |
| `bd_preview_005` | [1 · 8/8](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_005/report.json) | [1 · 8/8](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_005/report.json) | 0 |
| `bd_preview_006` | [1 · 10/10](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_006/report.json) | [1 · 10/10](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_006/report.json) | 0 |
| `bd_preview_007` | [1 · 9/9](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_007/report.json) | [1 · 9/9](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_007/report.json) | 0 |
| `bd_preview_008` | [1 · 18/18](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_008/report.json) | [1 · 18/18](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_008/report.json) | 0 |
| `bd_preview_009` | [1 · 12/12](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_009/report.json) | [1 · 12/12](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_009/report.json) | 0 |
| `bd_preview_010` | [1 · 16/16](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_010/report.json) | [1 · 16/16](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_010/report.json) | 0 |
| `bd_preview_011` | [1 · 11/11](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_011/report.json) | [1 · 11/11](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_011/report.json) | 0 |
| `bd_preview_012` | [1 · 14/14](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_012/report.json) | [1 · 14/14](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_012/report.json) | 0 |
| `bd_preview_013` | [1 · 14/14](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_013/report.json) | [1 · 14/14](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_013/report.json) | 0 |
| `bd_preview_014` | [1 · 7/7](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_014/report.json) | [1 · 7/7](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_014/report.json) | 0 |
| `bd_preview_015` | [1 · 6/6](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_015/report.json) | [1 · 6/6](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_015/report.json) | 0 |
| `bd_preview_016` | [1 · 16/16](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_016/report.json) | [1 · 16/16](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_016/report.json) | 0 |
| `bd_preview_017` | [1 · 10/10](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_017/report.json) | [1 · 10/10](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_017/report.json) | 0 |
| `bd_preview_018` | [1 · 12/12](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_018/report.json) | [0.956522 · 11/12](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_018/report.json) | +0.0435 |
| `bd_preview_019` | [1 · 8/8](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_019/report.json) | [1 · 8/8](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_019/report.json) | 0 |
| `bd_preview_020` | [1 · 13/13](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_020/report.json) | [0 · 0/13](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_020/report.json) | +1.0000 |
| `bd_preview_021` | [1 · 11/11](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_021/report.json) | [1 · 11/11](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_021/report.json) | 0 |
| `bd_preview_022` | [1 · 9/9](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_022/report.json) | [1 · 9/9](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_022/report.json) | 0 |
| `bd_preview_023` | [1 · 14/14](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_023/report.json) | [0.888889 · 12/14](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_023/report.json) | +0.1111 |
| `bd_preview_024` | [1 · 11/11](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_024/report.json) | [0.636364 · 7/11](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_024/report.json) | +0.3636 |
| `bd_preview_025` | [1 · 9/9](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_025/report.json) | [1 · 9/9](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_025/report.json) | 0 |
| `bd_preview_026` | [1 · 9/9](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_026/report.json) | [1 · 9/9](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_026/report.json) | 0 |
| `bd_preview_027` | [1 · 8/8](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_027/report.json) | [0 · 0/8](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_027/report.json) | +1.0000 |
| `bd_preview_028` | [1 · 12/12](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_028/report.json) | [1 · 12/12](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_028/report.json) | 0 |
| `bd_preview_029` | [1 · 16/16](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_029/report.json) | [1 · 16/16](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_029/report.json) | 0 |
| `bd_preview_030` | [1 · 17/17](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_030/report.json) | [1 · 17/17](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_030/report.json) | 0 |
| `bd_preview_031` | [0 · 0/14](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_031/report.json) | [1 · 14/14](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_031/report.json) | -1.0000 |
| `bd_preview_032` | [1 · 10/10](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_032/report.json) | [0 · 0/10](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_032/report.json) | +1.0000 |
| `bd_preview_033` | [1 · 15/15](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_033/report.json) | [0 · 0/15](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_033/report.json) | +1.0000 |
| `bd_preview_034` | [1 · 16/16](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_034/report.json) | [0 · 0/16](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_034/report.json) | +1.0000 |
| `bd_preview_035` | [1 · 16/16](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_035/report.json) | [0 · 0/16](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_035/report.json) | +1.0000 |
| `bd_preview_036` | [1 · 18/18](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_036/report.json) | [0 · 0/18](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_036/report.json) | +1.0000 |
| `bd_preview_037` | [1 · 9/9](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_037/report.json) | [1 · 9/9](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_037/report.json) | 0 |
| `bd_preview_038` | [1 · 13/13](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_038/report.json) | [1 · 13/13](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_038/report.json) | 0 |
| `bd_preview_039` | [1 · 14/14](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_039/report.json) | [1 · 14/14](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_039/report.json) | 0 |
| `bd_preview_040` | [1 · 10/10](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_040/report.json) | [1 · 10/10](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_040/report.json) | 0 |
| `bd_preview_041` | [1 · 8/8](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_041/report.json) | [1 · 8/8](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_041/report.json) | 0 |
| `bd_preview_042` | [1 · 12/12](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_042/report.json) | [1 · 12/12](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_042/report.json) | 0 |
| `bd_preview_043` | [1 · 6/6](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_043/report.json) | [1 · 6/6](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_043/report.json) | 0 |
| `bd_preview_044` | [1 · 8/8](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_044/report.json) | [0 · 0/8](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_044/report.json) | +1.0000 |
| `bd_preview_045` | [1 · 8/8](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_045/report.json) | [1 · 8/8](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_045/report.json) | 0 |
| `bd_preview_046` | [1 · 8/8](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_046/report.json) | [1 · 8/8](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_046/report.json) | 0 |
| `bd_preview_047` | [1 · 11/11](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_047/report.json) | [1 · 11/11](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_047/report.json) | 0 |
| `bd_preview_048` | [1 · 11/11](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_048/report.json) | [0 · 0/11](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_048/report.json) | +1.0000 |
| `bd_preview_049` | [1 · 8/8](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_049/report.json) | [1 · 8/8](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_049/report.json) | 0 |
| `bd_preview_050` | [1 · 9/9](../../../.tmp/sb-pa-native-20261207/cases/bd_preview_050/report.json) | [1 · 9/9](../../../.tmp/swarmbench-download-full-20261207/cases/bd_preview_050/report.json) | 0 |
