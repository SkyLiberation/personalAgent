# ADR 0061 删除应用内知识管理

2026-12-01 按用户授权移除应用内知识管理。

## 退役范围

退役前，应用内知识通过 Conversation 动作、工具注册表、Web API、CLI 命令和定时任务进入自管知识库。知识事实、笔记、可重建图谱、复习与知识缺口有独立存储和后台装配。此前正式 Web 的检索样本记录了个人知识查询和返回值，可以作为删除前契约证据。〔1〕

删除本地知识入库、个人检索、笔记及其生命周期、图谱、复习和缺口工具，以及配套产品入口、关系存储和后台装配。网页、附件和外部 MCP 仍按各自契约提供资料。应用内 Research 随后独立退役，见[Research 退役决定](0062-remove-research-tools.md)。

## 实施边界

从组合根和模型工具清单撤下旧入口，再移除专用 Application、Postgres 实现和依赖它们的评测入口。退役操作保留既有数据库和历史评测原件。

读取旧普通会话时可忽略退役的空字段。含实际旧知识命令的轮次不能继续执行原操作。

## 验证结果

- 在隔离 Postgres 上验证 39 个旧 Web 路径和方法均返回 404。工具清单及正式附件问答的 5 次模型请求均无退役工具。真实模型准确给出两份附件里各自的值和文件名，原轮可恢复。〔2〕
- 工作区审批样本使用真实模型和 Filesystem MCP。批准前零写入，批准后只执行已确认的文件移动，最终答复通过用例断言。〔3〕
- 当时尚未退役的一次性 Research 使用真实模型和受控来源。检索和正文读取各成功一次，只有正文包含的 37 天保留期限进入简报。单一来源下运行终态为 `completed_with_limitations`。〔4〕
- 两份旧普通对话从原始 SQLite 修订只读恢复。Research 旧诊断项在详情和列表读取时剔除，原数据库值保留。含实际旧知识操作的轮次可能无法读取或继续恢复；前端按现有范围未做适配。〔5〕
- 三个公开检索数据集各用三道缓存题复跑，共 8 项词法策略、24 个策略与题目组合，保留策略的指标和可核对排序一致。这批记录用于边界核对，完整发布矩阵尚未执行。〔6〕

## 历史证据位置

本工作区缺少以下原件。编号对应正文中的历史记录，路径相对仓库根目录。

1. 知识检索历史归档　`.tmp/tool-contract-knowledge-target-final/l01.json`
2. 附件实测　`.tmp/knowledge-retirement-verification/report.json`
3. 审批实测　`.tmp/knowledge-retirement-workspace-approve/report.json`
4. Research 实测　`.tmp/knowledge-retirement-research-target/report.json`
5. 历史读取检查　`.tmp/knowledge-retirement-history/report.json`
6. 词法评测归档　`.tmp/retire-local-knowledge-evals-20261201/SHA256SUMS`
