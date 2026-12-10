# ADR 0042：保留原生模型工具会话

决定采用原生模型工具会话。下列验证限定于记录中的协议和运行。

## 问题与依据

MiniMax 真实首轮在反馈后重复非法参数，当前消息仅为状态快照。官方工具循环要求完整 assistant 消息、思考字段和按 ID 配对的工具结果。此前 Python 参数变更没有保存该协议，不能把旧局部通过外推为本模型可靠。具体事实及唯一方案见[原生续接规格](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/model-provider-transport.md#L27)。

## 决定与责任

既有 Model Port 传递 host/model 绑定的 typed 原生响应 envelope；外部 payload 由 Adapter 验证并保真，Application 不识别具体 reasoning 字段。Conversation Journal 与用量一并提交当前 run 的决策响应和必要的控制接纳／延期事实。工具执行、拒绝、计划及业务操作仍归原 owner，发送时从 canonical 事实派生 tool 消息，不建立第二执行账本。

完整消息按原调用顺序续接，错误调用保留原参数并配对真实拒绝。恢复核对 host/model、scope、调用 ID 和原件。压缩只移出完整且已结算的交换。

## 取舍、复杂度与验证

历史跨轮运行在原用户前缀和终答都匹配时恢复工具交换，六轮中四轮完成用户结果。现行请求从所选任务分支恢复历史。[跨轮证据](../optimization/completed/conversation-tool-history.md) · [任务分支与历史来源](0069-task-outcome-evidence.md)

同一 run 的真实阶段回放为 5/5，SDK 对照为 4/4。一次实际续接生成合法参数，使用 36,568 tokens，未执行工具。
