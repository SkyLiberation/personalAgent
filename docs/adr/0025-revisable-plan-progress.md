# ADR 0025：可修订的 Plan 进度与执行、交付事实分离

2026-09-16 历史决定，2026-11-11 和 2026-12-02 留存过程修订。当前规划审阅和进度契约由 [ADR 0075](0075-plan-mode-and-todo.md) 定义。原缺陷与证据见[推进记录 §108](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/revision-feedback-loop.md#L273)。

## 背景与决定

模型把三项进度标记为完成后，三个合法读取或搜索被 `working_plan_terminal` 拒绝，原任务未交付。进度既被用作执行门禁，又被用作不可修订证明，阻断了后续补证。

模型通过 `control_working_plan` 提议进度，Admission 校验步骤身份、最多一个活动项和审阅状态。已完成步骤可重开。无活动项时原业务动作可按合法权限执行，执行网关记录空关联；有活动项时绑定该步骤。Journal 恢复已接纳清单及版本，原执行事实保持。最终稿通过原交付契约后才结算工作项。对答复的独立提交及核验见 [ADR 0055](0055-unified-conversation-answer.md)。

空参数读取；提交 `steps` 默认替换，`merge: true` 按 ID 更新和追加。常规更新继续执行，用户需要审阅时走明示 `wait_for_user` 的路径。成功回执绑定调用时的清单与版本，压缩后投影进度而非制造新写入口。[读写及上下文决定](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/completed/working-plan-context.md)

## 2026-12-02 送审与同批调用

送审计划按原调用顺序接纳。合法读取可与送审共批，已有计划审阅限制时只允许 `planning_safe` 业务调用。模型自行送审时，写入继续遵守原权限和审批。新计划在非 planning-safe 执行已开始后不能再转入事前审阅。工作区变更清单由独立确认流程接纳，和计划送审共批时只拒绝变更清单的调用。

Conversation 从封存的原步骤恢复尚未结算的调用，结算后才发布 `plan_ready`。计划修订和送审意图与原调用身份一同入 Journal；读回等待视图、历史和指标不产生新派发。已开始派发且缺少可确认结果的副作用沿原执行边界处置为未知。[设计与验证](../optimization/to_verify/conversation-control-tools.md)

Web 用户对已登记计划提交精确版本决定。批准恢复原轮并解除该计划的审阅限制；拒绝结束原轮。排队输入待原轮释放后才开轮。工作区操作仍各自确认。[会话收件箱](0067-web-session-input-inbox.md)

## 取舍与验证

复用原 Plan、Journal 和执行网关，删除已完成状态导致的工具禁用、不可修订规则和按进度切换交付的推导。Gemini CLI、OpenHands 的职责分离，以及 Hermes 的读写与压缩规则，分别用于验证设计取舍。[早期源码对照](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/revision-feedback-loop.md#L196) · [Hermes 固定实现](https://github.com/NousResearch/hermes-agent/blob/f19432adb7ac4aa2920797a7d092d3987012d4b2/tools/todo_tool.py#L26)

原正式运行三次在清单已完成后成功补证，后因重复无据缺项句主动停止。11 月的中英文离线回放覆盖读取、替换、合并、审阅和恢复，一次真实工具决策提交 6 项并请求审阅，计 3,965 tokens。该轮未执行完整 Product E2E。若进度修订破坏身份、审阅、执行事实或最终验收，按触发该失败的用例回退并复审。
