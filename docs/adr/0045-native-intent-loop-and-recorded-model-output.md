# ADR 0045：Loop 使用原生意图与可恢复模型响应

状态：原生协议已接入，替代 ADR 0017 的 `prepare_final`＋独立 Final JSON 协议。首版第 17 轮失败后的修订、真实生成、连续交付和恢复结果见 [Loop Spec §16](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/conversation-loop-schema.md#L494)；流程验证与语义正确性分别报告。执行、核验和 Completion 责任保持。

## 背景与问题

真实 LongDS 第14轮已完成计算并调用空 prepare_final，后续两次 JSON-mode 成文均返回完整 Markdown，导致未交付；应用又将本地输出错误统一暴露为 HTTP 503。实际模型在原生工具阶段已表达合法动作，不能把问题归为 MiniMax 一般能力不足。原件及完整输入构造见[唯一设计](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/conversation-loop-schema.md#L7)。

同一循环还把内部身份、修订 union 和完成相位暴露到模型 Schema；内层修复只交回末份响应，无法完整留存与续接。以上属于模型交互和恢复协议的跨模块调整，故记录本 ADR。

## 决定与责任

主循环使用原生消息及工具调用。合法调用按动作处理，纯正文可直接形成回答候选。首版强制所有正文先提交工具，被第 17 轮真实反例否定。空准备动作与第二次普通成文已删除。拒稿后由原循环补证或完整重提。现行结构化提交及旧 claim 路径退出由 ADR 0055 记录。[Loop 设计](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/conversation-loop-schema.md) · [开源机制对照](https://github.com/SkyLiberation/personalAgent/blob/4aab7722c20c1bad60632bc56e48177ae040b62c/docs/agentRef/model-interaction-protocols.md) · [完整重提](0049-answer-regeneration-in-original-loop.md) · [统一答复](0055-unified-conversation-answer.md)

模型决定语义、工具、代码及正文。Runtime 恢复身份／范围／版本，Admission 只接纳或拒绝，执行 owner 写事实，Verifier 与 Completion 各守原职责。原生终止和研究操作独占批次，执行前检查，不根据模型自述批准自己。

内部 typed 结果按请求声明策略。意图判断及原 grounding 修订采用提示式 JSON 文本，其他 native typed 能力及非 Loop 默认 profile 沿用原策略。原类型、来源 Admission 及同模式有限修复不变。Conversation 的模型调用记录组件在解码前将完整响应交给原件存储，再通过 Journal 提交引用与用量。稳定的 `invocation_id`、逐次原件和 continuation 支持重启后优先解码已付费输出并恢复修复次数。Runtime 配对装配原件存储和 Journal，文件适配器沿用原轮次与调用目录。引用限定于当前合法身份，已有正文由 Runtime 恢复。Web／SSE 分别投影上游 HTTP、本地输出与 Runtime 故障。 [会话存储责任](0054-session-run-step-journal.md#存储启用与验收)

原生 typed 修复继续调用同一输出工具，JSON 消费者保留原承载。普通正文仍走适用的计划审阅、核验与 Completion。流式 `role` 按结构字段聚合，先保存响应再校验并用于恢复。缺少终止 `finish_reason` 时保留原件并拒绝该响应。首版失败和计费保留原身份。

## 取舍、复杂度与防护

放弃继续加重 JSON 提示、自动把任意正文包装成功、保留双终止协议，以及更换模型来回避协议问题。参考采用携带正文的 finish 和 ToolStrategy；本工程适配保留权限、执行绑定、引用保真及完成检查，未复制第三方先执行再检查混批的顺序。

删除一个模型相位、旧控制字段／Prompt 与 Final 大 union；新增的业务参数投影和逐响应续接字段只服务真实提交、错误和恢复消费者。ModelResponseRecord 是完整 Provider 原件的 immutable 记录，派生 raw／usage 不独立写入，不增加响应数据库或第二收费账本。完成步骤可按新证据重开，原执行事实保留。

## 迁移、验证与撤回

本工程处于正式兼容期前，内部契约在同一变更替换全部生产者、消费者、Prompt 和文档，不保留旧协议 fallback。封存失败 run 不转换、不续跑成新成功；新版本验证使用新身份。若发现真实活跃外部消费者／run，先记录具体兼容事实，不能猜补旧响应。

验证按唯一设计 P0–P6：真实阶段连续模型生成、原件／引用／反馈与新进程恢复、内层消费者、REST／SSE真实失败投影，再进行完整36轮。生成次数、用量、语义与流程分别报告；未知token不单独停止。首版P1通过后，真实完整任务在第17轮再次暴露普通正文通道缺口，故按新实际阶段修订并重新验收；旧原件和已成立检查点保留。实时状态与计数由唯一设计拥有。

迁移检查读取当前配置的数据目录，未发现活跃 Journal head（0 个）；该检查仅覆盖当前目录，不代表封存旧 run 可以按新协议恢复。历史原件维持只读，独立阶段投影的适用范围在唯一设计中明确。

若候选在预声明边界失败，保留原始失败与已成立检查点，按最早责任复审；撤回对应未成立改动，不复活一套并存终止协议。必要版本回退依靠本次改动前工作区快照及版本身份，不覆盖用户其他改动。
