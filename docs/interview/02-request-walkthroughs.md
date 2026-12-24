# 从生产入口走读用户请求

| 用户请求 | 生产路径 | 核对结果 |
| --- | --- | --- |
| 根据附件回答问题，下一轮继续追问 | Web 接收本轮输入和附件引用。会话服务通过认证主体与 Session 读取前驱记录，模型按可见资源读取原文并作答 | 回答能否回到正确的文件与片段，续问是否沿用同一任务的历史。[会话与资源](../architecture/code-map.md#2-从功能进入代码) |
| 修改需要确认的工作区文件 | 模型提出具体修改，会话保存待确认操作。用户针对原请求作出决定，工作区执行方按授权范围落实并产生回执 | 批准前文件状态、批准后实际变更和恢复时使用的回执都可以核对。[工作区审批](../adr/0053-workspace-change-approval.md) |
| 把任务委派给成员，再汇总产物 | 启用本地子会话时，父会话授权输入和额度，子会话通过自己的对话循环执行。运行时将结果关联到原任务，父会话领取后继续 | 子任务回执说明实际执行情况，整体交付按父任务要求检查。[延迟结果交付](../adr/0064-continuable-agents-and-background-results.md) |
| 结束本轮后继续推进会话目标 | 开启 Goal 的顶层 Web 会话中，宿主检查 Goal 状态及待处理工作，符合续轮条件时启动下一 Turn | 用户可以查询或更新该会话的目标，旧轮次受目标修订与暂停状态约束。[会话 Goal](../adr/0066-session-goal.md) |

跟踪 Web 请求从[会话路由](../../src/personal_agent/adapters/web/routes/session_inputs.py)进入。运行时在[组合根](../../src/personal_agent/orchestration/runtime.py)选择具体服务，答复和执行反馈由[会话主循环](../../src/personal_agent/application/conversation/service.py)提交。真实题目如何经过这条路径，见[项目故事](01-project-story.md)。
