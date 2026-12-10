# personalAgent 面试材料

先用一个公开任务解释用户要交付什么，再沿生产源码说明模型、运行时和评分器各自决定什么。项目经历见[项目故事与介绍稿](01-project-story.md)，运行条件和成绩见[公开数据集索引](../evals/README.md)。

| 追问 | 阅读入口 |
| --- | --- |
| 为什么对照 DeepSeek Harness，怎样定位一次失分？ | [项目故事](01-project-story.md) |
| 会话输入、工具调用、子任务结果如何到达用户？ | [生产请求走查](02-request-walkthroughs.md) |
| Plan、Todo、工具准入和交付各由谁负责？ | [运行时能力](03-capability-axes.md) |
| 长会话如何复用旧消息、工具结果和文件？ | [会话记忆](04-memory-architecture.md) |
| 如何从公开基准结果判断工程收益和成本？ | [证据与发布](06-evidence-and-release.md) · [高频问答](07-qa-and-tradeoffs.md) |
| 外部写入已生效却丢了回执，重启后如何避免重复执行？ | [Agent Durability Lab 故障复验](../interviewExercise/cases/public-eval-case-studies.md) |
| 怎样依据模型请求、反馈和回执排障？ | [工具调用复盘](08-tool-calling-pitfall.md) · [工程案例](10-development-pitfalls.md#15-agent-常见错误与排障) |

个人知识库与内置 Research 的早期设计见[历史领域案例](05-knowledge-and-domain-workflows.md)。旧自建评测保留为[历史用例设计](09-e2e-case-design-review.md)。材料的事实核对与正文归属见[维护规范](00-material-maintenance.md)。
