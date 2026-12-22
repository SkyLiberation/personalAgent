# ADR 0119　MCP 客户端插件与模型回执

## 依据与要求

MS-Eval 整体运行 MS-10、MS-12 的 32 道共同通过题中，1,268 份实际请求里有 805 条不同的工具回执在两个字段携带相同文本。以 `canvas-semester-summary-ppt` 的 [Excel 读取请求](../../.tmp/ms-pa-1217-2109/run2/canvas-semester-summary-ppt/sdk/ac29b2f70a324c01bc25ae39fb35ad8c.http.request.json)为例，7,811 字符的正文进入 18,379 字符的消息。原投影把文本解码为对象后再与字符串比较，导致重复。结构化值还会影响超限判定。首个偏差在工具结果展示，历史重放会放大它。

| 编号 | 触发与判据 |
| --- | --- |
| MCP-1 | 宿主按启用预设打开一组来源。预设只注册授权的目录。启动失败或关闭回收已创建连接，失效租约不得派发。 |
| MCP-2 | 普通成功回执按内容块顺序生成一份正文。原生消息保留调用配对，未配对消息保留动作身份。工具执行结果仍含结构化值。错误、未知写结果不进入成功展示。 |
| MCP-3 | 按实际展示的字节数判断内联或卸载。仅结构化结果不得消失。超限时预览和可重读内容使用同一正文，原件不可用时显式说明。 |

## 责任与取舍

旧路径从 `CoreProvider.sources` 经执行扩展、通用工具包、基础设施到 Conversation 的加载器。连接策略散在宿主与来源，映射和展示各自解析回执。只增加一次字符串比较仍会将新增协议字段带入模型。采用 [DSH 的注册与校验](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/mcp/mcp-client/src/tools.ts#L185-L273)、[结果与展示](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/mcp/mcp-client/src/tools.ts#L427-L516)和[会话提交](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/tools/src/batch.ts#L252-L265)的分工。核对本地源码及评测镜像版本 `da0d984`，两版文本渲染均消费 `content`。

1. MCP-1 将来源、远端定义、按需选择、客户端和结果契约移到 [MCP 客户端插件](../../src/personal_agent/plugins/mcp/client/plugin.py)。部署容器持有连接资源，工作区审批与盘点共用来源。每个预设取得独立的目录投影。按需加载回执只记录已选工具的稳定绑定。审批、派发事实与恢复仍归 Conversation。只有声明可安全重试的读操作才能按既有策略重试暂时错误。
2. MCP-2 由插件在协议边界校验块、Schema 和本地约束。执行返回保留每个字段一次，结果契约生成纯文本。网关仍按执行定义校验，通用工具插件只按展示契约结算。删除等价猜测、原文镜像、旧模块和旧装配，不迁移历史数据。结果版本进入工具绑定摘要。
3. MCP-3 沿用 50 KiB 回执预算、原件保存策略和授权。复审发现 `canvas-course-comparison` 等题的 6 条回执只有结构化空列表，故无可见内容时保留结构化结果。文本与结构化值同时存在时遵循 DSH 的文本优先规则。非文本资源保留可读定位，二进制不注入文本上下文。详见[模型回执契约](../context/tool.md#普通-mcp-回执正文去重)。

## 验收与退出

- MCP-1 通过 `scripts/check_layers.py`、旧入口检索和真实部署检查架构。目录、参数、权限、租约、重连与释放沿用 [ADR 0060](0060-tool-binding-and-mcp-source.md) 的规则。未改的传输与恢复分支复用原实现，不主张新恢复能力。
- MCP-2、MCP-3 对[固定 32 题](../../.tmp/ms-context-1218-223916/context-32.csv)每份历史请求中的同文本回执做一次离线对照。检查完整正文、顺序、调用 ID、其余字段不变，记录请求字节。核对主轮仅结构化回执和失败边界。检查点只证明回执变换。若丢正文、改变授权或泄露原始协议数据，停止并撤回相应路径。
- MCP-3 的卸载检查复用上述 32 题的 70 份已封存 MCP 外置正文和原执行作用域。按原序连接文本，内联结果逐字相同，仍超限的回执须在预算内，预览为原文前缀，独立目录中的原件须能按原身份完整重读。
- 正式入口用 `evals.MS-Eval.run --agent personal --no-budget --jobs 1 --case sf-workforce-compensation-sheet`，收集和预检后跑一次。历史耗时 116.55 秒、输入约 79 万 token，沿用入口默认观察窗和协议重试，终态即停。按实发请求检查 Excel 回执、相邻前缀及后续模型消费，用户结果按上游评分单列。运行独立归档，不覆盖整批成绩。

预检通过。首次正式执行在模型首步收到鉴权错误 `2049`，评分为 0，未到达工具调用。[原始报告](../../.tmp/mcp-client-1218/target/sf-workforce-compensation-sheet/report.json)保留。技术恢复仅更换同一 MiniMax 服务的凭据，模型、输入和评分不变，限定一次独立运行，不重抽有效结果。

## 实施与结果

已落地[目录与装配](../architecture/code-map.md#mcp-客户端插件)。`mcp-result.v2` 负责结构化校验与有序正文。执行结果包含来源、`content`、`structured_content` 和其余 `metadata`。通用 `ToolResultView.data_as_text` 指示会话直接使用字符串载荷，省去同一份正文在载荷和视图里的双份存储。呈现失败时仅交回明确的失败信息与允许展示的备用数据。旧模块和旧结果格式已删除。

- [离线回放](../../.tmp/mcp-client-1218/offline.json)核对 32 题、1,268 份完整请求，805 条同文本回执累计出现 15,831 次。仅替换这些回执后，紧凑 JSON 由 348,472,376 降到 326,437,938 字节，减少 6.32%。6 条仅结构化结果保留，32 条失败回执未按成功展示。[外置回放](../../.tmp/mcp-client-1218/spill.json)中 54 条完整内联，16 条继续外置，均可按作用域读回。
- [恢复运行](../../.tmp/mcp-client-1218/recovery/sf-workforce-compensation-sheet/report.json)已提交答复，上游评分 1。16 份实发请求中，28 条回执累计出现 218 次，正文与已提交投影逐字一致。第 14 份请求的消息索引 36、37 是两条 Excel 正文，分别为 7,709 和 2,034 字符。15 对相邻请求的系统提示、工具定义与已有消息前缀均一致。[实发审计](../../.tmp/mcp-client-1218/audit.json)
- 该机制在上述样本通过。离线字节变化不代表模型 token 或耗时收益。没有复跑整批，也未复验真实媒体、断线重连和跨进程审批恢复。
