# personalAgent 面试材料

介绍整体架构时，先概括设计目标，再对照多类业务解释职责边界。走查具体任务时，沿生产源码说明模型、运行时和评分器各自决定什么。项目经历见[项目故事与介绍稿](01-project-story.md)，运行条件和成绩见[公开数据集索引](../evals/README.md)。

| 追问 | 阅读入口 |
| --- | --- |
| 分析、交付、协作与采购怎样共用运行时，又能独立演进？ | [整体架构介绍](../architecture/architecture-overview.md#架构总览) |
| 为什么对照 DeepSeek Harness，怎样定位一次失分？ | [项目故事](01-project-story.md) |
| 会话输入、工具调用、子任务结果如何到达用户？ | [生产请求走查](02-request-walkthroughs.md) |
| Plan、Todo、工具准入和交付各由谁负责？ | [运行时能力](03-capability-axes.md) |
| 长会话如何复用旧消息、工具结果和文件？ | [会话记忆](04-memory-architecture.md) |
| 如何从公开基准结果判断工程收益和成本？ | [证据与发布](06-evidence-and-release.md) · [高频问答](07-qa-and-tradeoffs.md) |
| 外部写入已生效却丢了回执，重启后如何避免重复执行？ | [Agent Durability Lab 故障复验](../problems/Agent-Durability-Lab/ambiguous-effect.md#修复复验) |
| 怎样依据模型请求、反馈和回执排障？ | [工具调用复盘](08-tool-calling-pitfall.md) · [工程案例](10-development-pitfalls.md#15-agent-常见错误与排障) |

个人知识库与内置 Research 的早期设计见[历史领域案例](05-knowledge-and-domain-workflows.md)。材料的事实核对与正文归属见[维护规范](00-material-maintenance.md)。
