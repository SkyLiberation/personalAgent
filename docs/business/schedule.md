# DeepSeek Harness 怎样把未来要做的事送回会话？

用户说“每个工作日北京时间九点，检查部署状态，把异常和对应版本写进晨报”。调度器先保存任务，到九点再把指令送进目标会话。只有目标 Agent 查完部署并给出结果，用户才算收到了晨报。每一步都有各自的记录。

本文依据 DeepSeek Harness 提交 `841f76d3c51966375ebed9b25512ebce4ac02079`，以装配 `schedule` 宿主服务和相应模型工具或 Web 管理入口为前提。下文的晨报是解释用例，回执与重启行为对应上游实现和测试。

## 1. 用户说“明早查”和“每个工作日查”，系统需要保存什么？

调度器保存任务名、到时交给 Agent 的完整指令、时间规则和目的地。晨报的 `prompt` 应包含“检查部署状态、列出异常及对应版本”，这样投递到新会话时也有可执行的任务。用户只要求一次，规则就应只有一个发生时点。要求长期跟踪时，需把时区和重复条件都写进规则。

模型侧的 `schedule_create(title, prompt, rrule, target)` 要求四项齐全。例如，下列晨报规则从 2026 年 12 月 4 日开始，按上海时区的周一至周五 09:00 投递。

```text
DTSTART;TZID=Asia/Shanghai:20261204T090000
RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR
```

任务属于 Host。获得工具的顶层 Agent 可用 `schedule_list` 列出宿主任务，`schedule_view` 查看规则、目标和最近投递，`schedule_edit` 修改、暂停、恢复或删除。创建和修改的模型指引要求有用户的明确授权。委派子 Agent 即使继承了工具声明，调用这四个工具也会得到 `subagent_session`。原生管理服务还接受单次绝对时间、延时、每日、Cron 等输入，模型工具使用 RRULE。[模型工具与授权指引](../../evals/agents/deepseek-harness/packages/schedule/tool-schedule/README.zh.md) · [调用方检查](../../evals/agents/deepseek-harness/packages/schedule/tool-schedule/src/index.ts) · [宿主管理服务](../../evals/agents/deepseek-harness/packages/schedule/schedule/src/index.ts)

## 2. 到点后回原聊天、开一个长期专栏，还是每天新开聊天？

| 用户要的结果 | 模型工具的 target | 首次与后续投递 |
| --- | --- | --- |
| “回到这次排障对话，继续查昨天的故障” | `this_session` | 保存当前 Session ID，以后投进同一会话。目标须为存在、未归档的非委派会话。未加载的会话可先检查持久化元数据。 |
| “单开一个晨报对话，今后每天发在那里” | `new_once` | 创建任务时预留 Session ID，首次到期才创建会话，成功投递后绑定并继续复用。第一次和第二次晨报出现在同一条对话历史中。 |
| “每天给我一条独立的排查记录” | `new` | 每次投递预留并创建一个新 Session。当天的工作仍在跑，下一次可以在另一会话开始。新会话投递受到最小间隔配置约束。 |

新建目的地需要宿主提供创建 Session 的能力。独立会话有各自的历史，如果晨报要沿用昨天由用户在聊天中解释的版本别名，复用目的地可以保留这段历史。每天新建时，应将这种必要条件写入指令或放在各会话都能访问的资料里。[目的地实现](../../evals/agents/deepseek-harness/packages/schedule/schedule/src/runtime.ts) · [目标与并发用例](../../evals/agents/deepseek-harness/packages/schedule/schedule/tests/targets.spec.ts)

## 3. 九点时原会话正跑测试，晨报会打断这一步吗？“已投递”能证明什么？

1. 到了发生时点，调度器解析或创建目标 Agent，用 `followup` 把来源为 `schedule` 的指令送入下一轮收件箱。当前工具调用可以继续。空闲 Agent 可被唤起，正在工作的 Agent 等后续轮次接收。
2. 调度器等待目标 Session 的 `flush` 确认，然后保存投递回执。回执中的 `scheduledAt` 是原定时间，`deliveredAt` 是记录的投递时间，`targetSessionId` 和 `messageId` 用来定位那条输入。
3. 目标会话随后调用模型、读取部署记录并生成晨报。要回答“查到了哪些异常”，应沿回执找到目标会话，再看该轮的工具结果和最终回答。一次性任务在投递成功后可显示 `ended`，此时模型可能还没有开始写晨报。

上游 `delivery.spec.ts` 刻意让 Agent 处于维护状态，并暂缓完成 `flush`。测试先断言消息已经进入 `nextTurn`、调度任务仍未提交。解除 `flush` 后，断言已有一次回执、同一条消息仍在队列、会话中尚无 `assistant/message`。这个用例明确了“已投递”的判断时刻。[投递实现](../../evals/agents/deepseek-harness/packages/schedule/schedule/src/runtime.ts) · [收件箱与回执测试](../../evals/agents/deepseek-harness/packages/schedule/schedule/tests/delivery.spec.ts) · [下一轮输入如何消费](agent-loop.md)

## 4. 机器关了三天、一个任务跑得很慢，或有人手动点了“立即执行”呢？

| 触发条件 | 处理手段 | 业务上会看到什么 |
| --- | --- | --- |
| 宿主停机，错过多个重复时点 | 任务持久化。宿主恢复后按最近一次错过的发生时点投递，再按规则计算未来时点。 | 连续错过周一到周三的晨报，周三九点后恢复时，只补最近一期。 |
| 同一复用目标的任务上一次还在执行 | 该任务占用自己的执行名额直到目标 Agent 空闲。对同时到期、均指向同一已有 Session 的重复任务，可合并为一条输入，并为各任务分别记回执。 | 同一任务上一次尚未结束时，后一次会等待。合并投递时，多个任务的回执会指向同一条消息。每次新建会话的任务可重叠运行。 |
| 用户在下午手动试跑一次，或先暂停再恢复 | 手动执行沿用投递准入且保留原定时点。暂停保留任务，恢复时计算下一个未来时点。 | 手动试跑不会把常规晨报从九点永久挪到下午。 |
| 会话输入已落盘，保存任务回执前发生崩溃 | 会话消息与任务回执分开提交，在该窗口恢复可能再次投递。对已经有回执、输入仍排队的恢复路径，实现可沿已有消息身份重新唤起。 | 对“向外部系统提交报告”这类有副作用的指令，仅凭任务回执无法证明业务操作恰好发生一次。 |
| 用户在两个页面同时修改任务 | 编辑可带上次读取的 `expectedUpdatedAt`。版本已变化时返回 `schedule_conflict`。 | 后提交的页面可以重新查看任务，避免用旧时间覆盖别人刚改过的规则。 |

如果需求是“测试进程跑完了告诉我”，触发条件来自已有作业的完成事件，见[后台作业](jobs.md)。如果需求是“当前目标还没完成，继续做”，触发条件来自目标和本轮收束状态，见[目标续行](goal-plan-todo.md)。本篇晨报即使前一天没有活跃任务，也有独立的日历发生时点。[宿主调度与恢复语义](../../evals/agents/deepseek-harness/packages/schedule/schedule/README.zh.md) · [错过时点与手动试跑测试](../../evals/agents/deepseek-harness/packages/schedule/schedule/tests/targets.spec.ts)
