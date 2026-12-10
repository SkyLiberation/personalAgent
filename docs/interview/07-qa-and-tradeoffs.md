# personalAgent 面试追问

### 为什么选公开任务做评测？

公开任务给出了独立于本工程的题面、材料和判据。例如下载任务既能检查工具产出的文件，也能按用户要求检查最终清单。两端分别使用原生入口，记录实际模型、预算、工具和停止条件，逐题解释有差异的结果。[项目故事](01-project-story.md) · [评测规范](../devSpec/evaluation.md)

### 怎么区分模型判断错误和工具执行错误？

顺着同一次调用对照模型收到的材料、提出的参数、工具回执和评分器读取的产物。SwarmBench 第 031 题两端下载内容一致，失分源自相对目录名。LongDS 的一项差异则可追到模型选择了数量列或比率列，离线复算可以验证这一字段选择对结果的影响。[下载任务](../problems/SwarmBench/README.md) · [数据分析任务](../problems/longds/lite-24-summary.md)

### 如何判断要不要增加一个 Agent 或再做一次核验？

先明确哪一步缺少能力，再比较同题各配置的交付、用量和耗时。例如 LongDS 的闭环配置有 409/777 轮通过，有 Skill、无核验配置为 343/777。闭环列的已知生成用量约多 135M tokens，两列的工作树等条件也存在差异。这个数字能描述运行配置的取舍，机制收益还需控制变量。[LongDS 配置与结果](../problems/longds/lite-24-summary.md)

### personalAgent 和 DeepSeek Harness 的团队协作在哪里对齐？

两者都向模型提供共享任务板，任务带依赖、认领状态和修订号。personalAgent 由本地子会话授权限定成员范围，SQLite 事务提交共享变更。CooperBench 可以从团队产出的代码独立评分，成员数与调用次数只说明采用了怎样的协作路径。[源码对照](01-project-story.md) · [CooperBench](../../evals/CooperBench/README.md)
