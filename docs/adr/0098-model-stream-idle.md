# ADR 0098　按模型流的有效进展判断超时

2026-12-18 接受。沿用 [模型插件](0096-llm-plugins.md)的提供方和失败处理器，调整单次等待与重试期限。使用新会话，不迁移旧记录。

## 为什么调整

MS-10 的[薪酬题](../../.tmp/ms-pa-1217-2109/run2/sf-hr-compensation-pdf-notion/)第 16 步收到首个增量用了 21.34 秒。调用方在第 60 秒判超时，[完整响应](../../.tmp/ms-pa-1217-2109/run2/sf-hr-compensation-pdf-notion/sdk/af379491e1b245e4bced0c003891eae1.candidate.response.json)在 65.51 秒到达。[满意度题](../../.tmp/ms-pa-1217-2109/run2/sf-hr-satisfaction-analysis/)第 68 步也在已有增量后耗尽重试。旧适配器给完整流限时，还允许超时后继续读取一个周期。派发器按单次时限乘尝试数推算整步截止，也会截断持续输出。延长固定时限仍会重现这个问题。

## 采用依据

2026-12-18 核对本地 DeepSeek Harness 的 MS-Eval 固定版 `da0d9842`。[预设](../../evals/MS-Eval/presets.py)装配 llm-pi-ai。[配置](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/llm/llm-pi-ai/src/config.ts#L51)默认空闲 300 秒。[适配器](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/llm/llm-pi-ai/src/adapter.ts#L459)在等待下一个模型事件时启用[计时器](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/util/timeout/src/index.ts#L135)，到期中止传输，消费者处理期间停表。[llm-retry](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/llm/llm-retry/src/index.ts#L213)另行决定重发。采用该分工和初值。原生 llm-deepseek 的 SSE 活动续期不适用于本次预设。[httpcore 1.0.9](https://github.com/encode/httpcore/blob/1.0.9/httpcore/_sync/http11.py#L199)按网络读取限时，心跳也可结束一次读取，单靠它无法识别模型停滞。

## 决定与防护

1. [现有装配](../architecture/cross-cutting.md#2-模型调用的实际组合)把主会话、子会话和摘要送入同一协议适配器。按实际发送模式选时限，流式从派发等到首个有效事件，随后逐次等下一事件。正文、推理、工具名称或参数、结束帧和用量有效。空增量、角色声明和 HTTP 字节不续期。非流式保留整次调用时限。请求正文、工具和权限不变。
2. 适配器复用同步 SDK 工作线程，独立的单次计时器用单调时钟裁决完成与过期。消费有效事件时暂停空闲计时。显式运行截止始终有效。到期关闭本次客户端，停止转发，记录超时种类和相对派发的实际截止，丢弃不完整流。取消后的工作线程不得写入原件或触发动作，未知消耗不填零。成功后本地归档和解码在计时外。
3. 派发层只沿用运行方给出的可选截止，移除推算期限及其持久副本。由现有重试插件决定退避与重发。派发器核对剩余次数、既有计划、截止和授权，SDK 重试为零。没有运行截止时，持续有进展的流可能长时间占用资源。输出上限、重试次数和评测观察窗各自独立。

## 验收与撤回

2026-12-18 已接入并验证等待与重试边界，结果见[验收记录](../optimization/completed/model-stream-idle.md)。整题按上游评分独立报告。

按 [MS-12](../../evals/MS-Eval/README.md#流式等待超时复测)取证。以真实阶段原件在隔离端点回放，固定请求，缩短时限核对持续增量跨过单窗可完成、空心跳无法续期、静默后有限重试和显式截止优先。真实运行另查长于 60 秒的完整流和上游评分。若正常流仍被累计时长截断、停止后继续提交、重试越界或请求漂移，撤回本次实现和装配，保留原始记录。整题未通过须独立归因。
