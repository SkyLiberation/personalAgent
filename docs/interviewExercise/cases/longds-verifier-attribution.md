# LongDS Lite 净领先 80 轮，能归给核验器多少？

**核验器独立贡献了多少轮，现有评测无法定量。可以确认的是，它纠正过影响后续得分的计算。** 在 `t09` 首轮，personalAgent 和 DeepSeek Harness 都答对了清洗后的总人数。核验器发现了总数掩盖的分组错误，personalAgent 随后改了清洗表。两边答案的差距在后续询问分组名单、排名和分位数时才显现。[LongDS Lite 评测条件与总成绩](../../problems/longds/lite-24-summary.md)

## 现场 · 80 轮是怎样算出来的？

截至 2026 年 12 月 1 日，三种配置均完成相同的 24 个多轮任务，每种配置各有 777 个用户轮次。生成模型均为 `MiniMax-M3.1-Flash`，最终答复封存后由独立评分器逐轮打 0 或 1 分。按同一题、同一用户轮次配对，并计入归档补评，可还原出下表。[闭环评分归档](../../../.tmp/ld-final-v-1201/report.json) · [原对照及补评索引](../../../.tmp/ld-close-1130/combined.json)

| personalAgent 启用核验后 | DeepSeek Harness 通过 | DeepSeek Harness 未通过 | 合计 |
| --- | ---: | ---: | ---: |
| 通过 | 275 | 134 | 409 |
| 未通过 | 54 | 314 | 368 |
| 合计 | 329 | 448 | 777 |

闭环独自通过 134 轮，Harness 独自通过 54 轮，净差为 **134 − 54 = 80 轮**，通过率相差 10.30 个百分点。关闭核验的 personalAgent 通过 343 轮，比 Harness 多 14 轮。闭环又比关闭核验多 66 轮，但两次 personalAgent 运行的代码版本、预算和部分题目的运行环境也有变化，仅凭这三列成绩无法拆出核验器的独立贡献。[三种配置与运行差异](../../problems/longds/lite-24-summary.md#统计口径与测试条件)

## 取舍 · 怎样从一次提醒查到一次有效纠错？

先把闭环轨迹里的 `user/message` 按顺序对应到题目轮次，再用 `scope.turn_id` 关联步骤核验记录。同一用户轮内出现多次 `assessment.verdict == "fail"` 只计一次。在闭环独自通过的 134 轮中，**56 轮**有过同轮失败意见，**78 轮**没有。对这 56 轮逐例归因时，要看意见有没有进入主模型请求、下一步是否据此修改，以及改动是否改变了最终得分所依赖的结果。另 78 轮也可能沿用了更早纠正的数据。[步骤事件样本](../../../.tmp/ld-vd-1201/t09/personal-volume/personal/data-analysis-evidence.jsonl) · [同次核验记录](../../../.tmp/ld-vd-1201/t09/personal-volume/personal/data-analysis-reviews.jsonl)

## 验收 · 同一项改动，哪些结果可以复现？

**跨轮生效，`t09`。** Kaggle 2022 问卷首轮要求清洗数据，随后几轮沿用清洗表。闭环第 14 步和 Harness 都算出 22,296 条有效记录，首轮都得 1 分。但闭环当时还把原始问卷标签 `Taiwan` 单列。核验意见紧随工具回执进入主模型请求，指出按该题的归并口径，这一标签应计入 `China`。第 15 步主模型修改映射、重新计算，并把结果存入后续使用的 `clean` 表。[第 15 步实发请求](../../../.tmp/ld-vd-1201/t09/personal-volume/personal/sdk/74f3990246ad43b49a09c0b6573bc669.http.request.json) · [修改后的命令和工具回执](../../../.tmp/ld-vd-1201/t09/personal-volume/personal/data-analysis-evidence.jsonl)

用封存 CSV 保持清洗规则和 22,296 条记录相同，只切换这一条映射，可以复现两边终答中的具体差异。第 3 轮，`China` 组从 497 人变为 739 人，进入前五，替代原来的 `Pakistan`（611 人）。第 4 轮，达到 80 人门槛的分组从 42 个变为 41 个，各组男性占比的第 88 百分位从 0.8481 变为 0.8494。闭环这两轮都通过，Harness 两轮都未通过。这将一次反馈连到了具体评分项；整题闭环 26/27、Harness 5/27，其余分差仍需逐轮取证。[原始问卷](../../../.tmp/ld-rerun-1130-scheduled/t09/materials/data/longds-data.zip) · [闭环逐轮评分](../../../.tmp/ld-vd-1201/t09/score-personal/graded/report.json) · [Harness 逐轮评分](../../../.tmp/ld-rerun-1130-scheduled/t09/score-harness/graded/report.json)

**同轮纠正，另一配置也能答对，`t08`。** 第 5 轮问学生使用 SQL 的比例。2017 年 981 名学生的对应字段全部缺失，闭环起初报为 0%。核验器指出分母里的学生都没有有效回答，主模型随后将该表格单元改为缺失。闭环得 1 分，Harness 得 0 分，但关闭核验的 personalAgent 在同一轮也得 1 分。这里能确认反馈纠正了本次计算，同时也观察到了另一条通过路径。[实际反馈](../../../.tmp/ld-vd-1201/t08/personal-volume/personal/sdk/09abc652dce141aab9d4720aa07f9e5d.http.request.json) · [修正后的计算](../../../.tmp/ld-vd-1201/t08/personal-volume/personal/data-analysis-evidence.jsonl) · [关闭核验的评分](../../../.tmp/ld-rerun-1130-scheduled/t08/score-personal/graded/report.json)

**指出执行错误后，终答仍选错，`t21`。** 第 12 轮要求统计有完整聚类数据的学校数量。核验器正确指出字符串 `s` 导致数值转换失败，后续意见支持了 462 所的计算结果。主模型按每校最近年份取值并剔除缺失，得到 462 所。按每校最近一次有数值的年份取值，得到 472 所。它把前者写成主答案，后者列为备选。评分要求 472 所，该轮得 0 分。统计“发现了多少错误”会把此轮也记作核验命中，用户仍然拿到了错误的主答案。[核验意见](../../../.tmp/ld-vd-1201/t21/personal-volume/personal/data-analysis-reviews.jsonl) · [第 12 轮终答](../../../.tmp/ld-vd-1201/t21/personal-volume/personal/turn-12.response.json) · [独立评分](../../../.tmp/ld-vd-1201/t21/score-personal/graded/report.json)

## 面试追问 · 怎样估算核验器独立多赢了几轮？

可以在同一版 personalAgent 上做成对实验。固定模型、题目、工具、预算、运行环境和独立评分器，让每道完整任务从两个独立新会话开始。两组都运行步骤核验，唯一差别是主模型能否收到失败意见。按任务重复配对，统计开启反馈后多通过和少通过的轮次，再报告净差及其波动。以整题作为重复单位，才能保留 `t09` 中首轮修正对后续轮次的影响。这一实验估计的是**回送核验意见带来的得分变化**。若要判断是否值得启用整个核验器，还需与完全关闭核验的同版本配置比较得分、token 和耗时。本次归档给出了局部纠错证据，以上单变量实验尚未执行。
