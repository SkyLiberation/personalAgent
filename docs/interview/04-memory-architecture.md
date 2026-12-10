# personalAgent 如何在多轮任务中复用历史

会话连续性来自可恢复的 Session 和 Turn。用户在 LongDS 中继续追问同一份表时，运行时需要找回前面的问答、已执行的计算和当前可见文件，再在输入预算内决定本步能读到哪些材料。[会话历史](../architecture/core-architecture-current-state.md#32-会话运行与主决策的现状) · [LongDS 对照](../problems/longds/lite-24-summary.md)

## 从上一轮到下一次模型调用

1. 用户提交当前消息。会话服务以认证主体和会话标识读取已提交的前驱修订，确定新轮次可以使用的任务历史。[任务历史](../../src/personal_agent/application/conversation/analysis_tasks.py)
2. 构造请求时，运行时把原生模型调用与对应结果配对，根据作用域投影可读资源。大文件保留原件，必要时通过文件工具重读。[工具历史](../../src/personal_agent/application/conversation/model_history.py) · [资源投影](../../src/personal_agent/application/conversation/resource_projection.py)
3. 历史接近容量边界时，运行时在已配置的压缩路径测量候选上下文。排查多轮任务时可从冻结请求核对模型究竟看到了哪些列、数值或工具反馈。[历史压缩](../../src/personal_agent/application/conversation/history_compaction.py) · [调用诊断](../context/README.md)

## 历史知识库的边界

Graphiti 图谱、跨会话个人知识检索、笔记和复习工具已于 2026-12-01 退役。公开检索与记忆数据集仍可用于测量各自配置的行为，评测报告注明材料、运行接口和评分方式。[退役决定](../adr/0061-remove-local-knowledge-management.md) · [公开评测目录](../evals/README.md)
