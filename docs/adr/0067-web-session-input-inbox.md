# ADR 0067 Web 会话输入收件箱

## 背景

同轮补充以前绑定正在运行的请求，后续轮也可能由提交请求直接执行。用户关页后，受理状态和下一轮的接入位置难以确认。[设计与验收](../optimization/to_verify/session-input-inbox.md)

## 决定

认证主体用会话输入入口选择 `steer` 或 `followup`。SQLite 按会话和请求标识去重。受理后由宿主按队首与前驱推进，用户请求可以在模型运行期间排队或撤回。接入修订与回执同事务写入。Journal 持有已接入原文，收件箱只留指纹和结果定位。会话顺序仍由原 Turn、用户队首、可回报的作业和 Goal 共同仲裁。[API](../api.md) · [会话与步骤](0054-session-run-step-journal.md)

插件事实在作用域校验后随合格的模型请求登记领取，不单独唤醒会话。计划审阅的批准、要求修改或取消，以及外部操作审批，均通过[原轮交互入口](0077-conversation-user-interactions.md)提交。收件箱和会话推进的装配见 [ADR 0094](0094-core-runtime-plugins.md)。

## 发布边界

前端、后端和评测客户端同版发布并使用新库。回退切换原版本和原数据目录。真实样本及剩余故障窗口见[验收记录](../optimization/to_verify/session-input-inbox.md#8-验收与通过判据)。
