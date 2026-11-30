# 研究能力验证记录

本目录保存从[研究能力总 Spec](../knowledge-decision-delivery.md)拆出的已执行验证、失败诊断、当时计划及设计审阅。设计正文只链接相关证据，不再夹带整段运行流水。

| 要反查的证据链 | 记录正文 | 当前设计入口 |
| --- | --- | --- |
| 英文Prompt、MiMo生成／评分替换及完整task2 | [双语与MiMo验证](prompt-language-mimo.md) | [语言及配置Spec](../prompt-language-selection.md) |
| 实验工具、持久接受、研究 E1 推进、协议及读取问题 | [研究实验验证与推进](research-experiment.md) | [执行协议](../research-experiment-protocol.md) |
| 授权／终态反事实、评分资格、交付取证、范围收回及两次恢复 | [评分、取证与范围收回](research-evaluation-and-delivery.md) | [实验验收](../research-experiment-acceptance.md)及[当前完成范围](../research-experiment-protocol.md) |
| 旧 Conversation Claim 对核验的影响、失败诊断及历史指标 | [Claim 历史验证](claim-history/README.md) | [退役决定](../../../adr/0055-unified-conversation-answer.md) |
| LongDS 首轮、完整连续任务、回答装配、恢复及用量规则演进 | [LongDS 连续任务验证](longds-analysis.md) | [LongDS Spec](../longds-analysis.md) |
| 真实错例、最早责任、NUM／SEM 整体复审及独立审阅 | [分析正确性审计与复审](analysis-correctness.md) | [成文候选](../analysis-result-correctness.md)及[长程语义候选](../longtask-semantic-consistency.md) |

每条记录按原任务、源码、配置、材料和预算身份解释。历史计划不作为新的启动指令，局部通过不提升为完整产品通过。已撤销的下载／打包门槛及未知用量单独停止规则只供追溯，当前契约以对应设计和专题为准。

正式成绩、费用口径和发布限制仍由[评测盘点](../../../evals/02-current-case-inventory.md)拥有；本目录不另建成绩台账或准入队列。原始请求、执行、SDK、日志与 checksum 保持在原封存位置，不因文档拆分修改其内容或校验和。

正文更新、候选保留与关闭继续遵守[文档规范](../../../AGENTS.md)及[优化记录规则](../../README.md)。新增记录按实际问题组织；同一事实只在一处解释，设计和其他记录通过链接引用。
