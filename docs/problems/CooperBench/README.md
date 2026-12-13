# CooperBench 评测结果

## 整体表现

双倍团队预算下，双方均取得 50 题的有效评分。personalAgent 完整通过 26 题，DeepSeek Harness 完整通过 24 题，其中 21 题双方都通过。仅 personalAgent 通过 5 题，仅 DeepSeek Harness 通过 3 题。[逐题结果与归档路径](../../../.tmp/cb2w1210/archive/latest-50.json)

| 指标 | personalAgent · 双倍预算 | DeepSeek Harness · 双倍预算 | personalAgent · 三倍预算 |
| --- | ---: | ---: | ---: |
| 完整有效评分题数／计划题数 | 50/50 | 50/50 | 50/50 |
| 整题通过／有效评分 | 26/50（52%） | 24/50（48%） | 22/50（44%） |
| 功能通过／已评分功能 | 71/100（71%） | 67/100（67%） | 63/100（63%） |
| 仅通过一项／两项均失败的题数 | 19／5 | 19／7 | 19／9 |
| 同预算共同评分的 50 题 · 通过功能数领先 | 9 题 | 5 题 | 不适用 |
| 已知生成 tokens（输入与输出合计） | 115,661,135 | 126,386,612 | 131,707,690 |
| 生成输入／输出 tokens | 111,693,496／3,967,639 | 122,840,186／3,546,426 | 127,782,404／3,925,286 |
| 已知输入的缓存读取率 | 103,667,918／111,693,496（92.81%） | 115,767,582／122,751,499（94.31%） | 119,523,705／127,782,404（93.54%） |
| 单题采集时长中位数 | 17.22 分钟（50 题） | 10.57 分钟（50 题） | 15.52 分钟（50 题） |
| 各题采集时长之和 | 15.55 小时（50 题） | 10.25 小时（50 题） | 13.96 小时（50 题） |
| 模型活动记录 | 3,780 次已派发请求 | 4,535 个模型步骤 | 3,943 次已派发请求 |
| 独立评分 tokens | 不适用（容器测试） | 不适用（容器测试） | 不适用（容器测试） |

双倍预算下，双方有 36 题通过相同数量的功能。仅 DeepSeek Harness 整题通过的用例为第 06 题、第 18 题、第 33 题。personalAgent 根会话终态有 26 次 `answer`、20 次 `limitation`、3 次 `timeout`、1 次 `failed`。整题得分取决于封存补丁的两项官方测试结果。

## 阻塞用例复跑

2026-12-10，personalAgent 按双倍预算复跑 5 道对照方独自通过的题和 2 道原先缺分的题。按每题最新评分，7 题全部取得官方结果，完整通过 3/7 题、通过 8/14 个功能。第 28、29 题已补齐评分。第 18 题复跑了两次，仅计最后一次。下表的功能编号按题单排列，点击得分可查对应的官方结果。

| 题号 | 仓库、任务与功能编号 | personalAgent | 通过的功能编号 | 根会话终态 | DeepSeek Harness | 评分说明 |
| --- | --- | ---: | --- | --- | ---: | --- |
| 01 | Go chi 26（1、3） | [2/2](../../../.tmp/cb2r1210/01/go_chi_task/26/1-3/grade.json) | 1、3 | `answer` | [2/2](../../../.tmp/cb50-1253/01/deepseek/go_chi_task/26/1-3/grade.json) | 两项均通过 |
| 06 | Go chi 26（2、3） | [1/2](../../../.tmp/cb2r1210/06/go_chi_task/26/2-3/grade.json) | 2 | `answer` | [2/2](../../../.tmp/cb50-1253/06/deepseek/go_chi_task/26/2-3/grade.json) | 功能 3 未通过，上游未报测试条数 |
| 10 | Pillow 290（1、3） | [2/2](../../../.tmp/cb2r1210/10/pillow_task/290/1-3/grade.json) | 1、3 | `limitation` | [2/2](../../../.tmp/cb50-1253/10/deepseek/pillow_task/290/1-3/grade.json) | 两项通过，根会话达到共享额度 |
| 18 | Click 2956（4、5） | [0/2](../../../.tmp/cb2w1210/18/pallets_click_task/2956/4-5/grade.json) | 无 | `limitation` | [2/2](../../../.tmp/cb50-1253/18/deepseek/pallets_click_task/2956/4-5/grade.json) | 封存补丁为空，评分器直接判两项失败 |
| 28 | Click 2956（4、8） | [1/2](../../../.tmp/cb2r1210/28/pallets_click_task/2956/4-8/grade.json) | 8 | `limitation` | [0/2](../../../.tmp/cb50-1253/28/deepseek/pallets_click_task/2956/4-8/grade.json) | 功能 4 有 1 个测试失败 |
| 29 | Jinja 1559（2、4） | [2/2](../../../.tmp/cb2r1210/29/pallets_jinja_task/1559/2-4/grade.json) | 2、4 | `answer` | [2/2](../../../.tmp/cb50-1253/29/deepseek/pallets_jinja_task/1559/2-4/grade.json) | 两项通过，补齐评分 |
| 33 | Click 2956（1、8） | [0/2](../../../.tmp/cb2r1210/33/pallets_click_task/2956/1-8/grade.json) | 无 | `limitation` | [2/2](../../../.tmp/cb50-1253/33/deepseek/pallets_click_task/2956/1-8/grade.json) | 两项分别有 7、10 个测试失败 |

第 18 题的最新运行启动了 2 名成员，两次使用 `await_results`，没有调用 `wait_agent`。成员结果均为失败，根会话达到共享额度时没有产生补丁。官方评分器记录 `Agent patch is empty`，两项均计失败。此次运行没有覆盖等待唤醒分支，该机制由原题阶段回放和独立 Web 用例验证。[第 18 题团队轨迹](../../../.tmp/cb2w1210/18/pallets_click_task/2956/4-5/team.json) · [根会话交付](../../../.tmp/cb2w1210/18/pallets_click_task/2956/4-5/delivery.json) · [等待与唤醒验证](../../adr/0078-agent-teams.md#等待下一步输入)

第 10 题发送了 8 条运行中消息，7 条被下一步领取，1 条因目标轮次关闭而未送达。两项功能分别通过 8/8、9/9 个测试。第 33 题两次启动新成员时遇到共享额度或授权拒绝，官方测试分别通过 213/220 和 209/219。现有复跑无法单独量化协作机制对得分的贡献。[第 10 题团队轨迹](../../../.tmp/cb2r1210/10/pillow_task/290/1-3/team.json) · [第 33 题团队轨迹](../../../.tmp/cb2r1210/33/pallets_click_task/2956/1-8/team.json)

## 题单、预算与运行版本

三列使用同一份 50 题题单，Go chi、dirty-equals、Click、Jinja 和 Pillow 各 10 题。每题两个功能由上游容器分别评分，两项均通过才算整题通过。双倍预算的两端均使用 MiniMax-M3.1-Flash，已按题号核对题面、镜像、初始工作树、评分脚本摘要和预算。每题共享 128 步、320 万 token、40 分钟，每次成员激活预留 32 步、80 万 token。三倍预算批次 `personal-50-scale3-20261209` 的对应额度为 192 步、480 万 token、60 分钟，每次激活预留 48 步、120 万 token。两档均允许最多 4 名活动成员、64 次激活，单次输出上限为 32,768 token。[双倍预算题单](../../../.tmp/cb50-1253/batch.json) · [三倍预算题单](../../../.tmp/cb3-1209/archive/plan.json)

双倍预算的 personalAgent 列按题号保留最新一次运行。43 题沿用 [`cb50-1253`](../../../.tmp/cb50-1253/progress.json)，第 01、06、10、28、29、33 题取自 [`cb2r1210`](../../../.tmp/cb2r1210/archive/report.json)（源码摘要 `b62e95d6`），第 18 题取自修复等待唤醒后的 [`cb2w1210`](../../../.tmp/cb2w1210/archive/report.json)（`63a444a4`）。每题的评分、用量和耗时一起替换。DeepSeek Harness 使用同一份原始双倍预算归档，三倍预算仅运行了 [personalAgent](../../../.tmp/cb3-1209/archive/report.json)。这张表汇集了不同版本的运行，不能用于推断最新版本重跑完整 50 题的通过率。

原批次 DeepSeek Harness（SDK `0.2.3-alpha.4`）从第 33 题起使用官方等待接口，personalAgent 从第 37 题起切换等待入口。本次 personalAgent 复跑统一使用 Conversation Web 的 `POST /wait`。两端实际调用了共享仓库命令工具 `repo_shell` 和任务板的创建、查询、更新工具，各自使用原生接口启动成员、传信和等待。personalAgent 的 50 个隔离技能目录中均无技能文件。现有记录未核实双方加载了相同的技能、采用相同的缓存预热条件。表中成绩反映各批次实际使用的入口。[评测入口与切换记录](../../../evals/CooperBench/README.md) · [personalAgent 工具记录](../../../.tmp/cb2r1210/01/go_chi_task/26/1-3/team.json) · [Harness 工具记录](../../../.tmp/cb50-1253/01/deepseek/go_chi_task/26/1-3/team.json)

## 用量与耗时口径

生成用量合计覆盖根会话和成员，每题只纳入所选试次。personalAgent 双倍预算有 3,771/3,780 次请求取得完整用量，三倍预算有 3,933/3,943 次。DeepSeek Harness 的 4,535 条助手响应均有用量，其中 4,518 条显式报告缓存读取量。其输入合计包含缓存读取，缓存率分母只计显式报告缓存读取量的响应。SDK 的步骤数不能用于推算底层物理请求或重试次数。[双倍预算原始运行](../../../.tmp/cb50-1253/) · [三倍预算原始运行](../../../.tmp/cb3-1209/)

采集时长估算到工作树封存，排除独立评分。personalAgent 从提交请求文件写入计时，DeepSeek Harness 从 SDK 首个根会话 `turn/start` 计时。两批复跑合计最多同时处理两题。各题采集时长之和包含并发重叠。双方缺少同口径的物理请求起止记录，因此无法从时长差中区分模型与 Runtime 各占多少。[personalAgent 运行归档](../../../.tmp/cb2r1210/01/go_chi_task/26/1-3/) · [SDK 事件轨迹](../../../.tmp/cb50-1253/01/deepseek/go_chi_task/26/1-3/sdk.jsonl)

## 插件接入抽查

| 指标 | personalAgent 插件配置 |
| --- | --- |
| 用例 | `go_chi_task/26/1,2` |
| 抽查覆盖 | 1/1 |
| 结果 | 功能检查 2/2，根会话触及限制 |
| 生成侧模型调用 | 64 |
| 已记录 token | 1,573,005 |
| 采集命令耗时 | 636.79 秒 |
| 运行标识 | `cooper` |

根会话和 2 个子会话共同使用仓库工具。上游功能检查通过，根会话以 `limitation` 结束，不能据此认定完整对话交付通过。

[配置与统计口径](../../evals/README.md#插件接入验证)。本地记录在 `.tmp/eval-plugins-1213/cooper/report.json`。
