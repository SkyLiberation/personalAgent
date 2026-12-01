# Skill 加载与目录投影重构

**问题编号** `CONVERSATION-SKILL-LOADING-001`　**日期** 2026-11-30　**状态** `SKL-1` 至 `SKL-3` 已接入并通过既定回放

## 问题与决定

同一请求在能力筛选和目录渲染各合并一次可见目录。加载工具与脚本准备又分别选择同名技能。启动时已知道的来源由目录临时补写，旧格式允许没有身份的成功外置回执。本次收敛这三处边界，以固定 Web owner 已落地的目录装配为基线，Web、CLI 和飞书共用 Conversation 能力。[固定 owner](../to_verify/web-owner-identity.md#本轮后端切换) · [现行 Skill 契约](../../context/skill.md)

有效能力投影持有本次目录摘要，筛选和 Step Context 使用同一次合并。历史准备钩子刷新运行输入时，同时重新投影能力和目录。网关继续独立授权实际加载。文件适配器在启动时确定安装包来源和目录，工具按名选择一次，同名高优先级禁用项仍遮蔽下级。脚本准备按已获准来源确认同一个包和原正文，复用当前任务的已提交脚本引用。Artifact 持有字节，Journal 成功回执持有加载身份与准入清单。[代码地图](../../architecture/code-map.md)

DeepSeek Harness 的本地提供方从胜出候选带回来源与目录定位，注册表回调同一提供方读取正文。本工程复用进程内安装快照，在回执后按指定来源取包，沿用独立的 Bash 冻结与 Artifact 发布。[固定版本注册表](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/skill/skill/src/index.ts#L503-L519) · [文件定位](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/skill/skill-filesystem/src/index.ts#L209-L233)

目标版本以空白 Journal 和 Artifact 存储启用。所有成功回执必含 `name` 和 `source`。内联结果包含正文，外置结果包含确切原件引用或明确的不可重读原因。模型历史与评分读取同一身份契约。已冻结命令在新版自己的数据内续接。

## 决定性证据

| 需求 | 实际结果 |
| --- | --- |
| `SKL-1` | LongDS Task 2 加载前后两份实发请求各回放一次。重建的 SDK 请求完整内容与原请求一致，目录合并均由 2 次减至 1 次。额度收尾、无可见技能、策略拒绝和两条刷新路径与基线对照，共 12 组，无模型调用。[基线](../../../.tmp/skill-projection-20261130/baseline.json) · [目标](../../../.tmp/skill-projection-20261130/target.json) |
| `SKL-2` | 固定 owner 的 SF03 保留原工程级正文，优先级选择由两次减至一次，脚本准备另做一次指定来源定位。验证工程覆盖、用户回落、同名异租户、其他入口、禁用遮蔽、撤销恢复及已选定义或来源不匹配。[前后调用](../../../.tmp/skill-loading-refactor-20261130/selection-before.json) · [新链路调用](../../../.tmp/skill-loading-refactor-20261130/selection-after.json) · [作用域回放](../../../.tmp/skill-loading-refactor-20261130/scope-final-003/scope.json) |
| `SKL-3` | 四份 LongDS 已提交重载阶段 4/4 保留原脚本引用，新增 Artifact 文件为零，原工作区可继续。验证首次加载、内容更新、异主体、附件撤回以及切换任务后的拒绝。[脚本重载](../../../.tmp/skill-loading-refactor-20261130/longds-final-002/longds.json) |
| `SKL-3` | `line-report` 原回执和两个脚本的摘要与归档一致。历史完整与裁剪版均保持原调用配对。新版各写入一份内联、外置成功和外置失败回执，独立进程重新打开后均保留身份及冻结命令。实际外置使用在原包基础上扩至现行 50 KiB 阈值以上的独立回执。缺来源或外置结果的成功回执被拒绝，脚本发布失败后的已写文件未进入 Bash 准入。[回执与重启](../../../.tmp/skill-loading-refactor-20261130/receipts-final-002/receipts.json) |

LongDS 两份请求中，目录分别出现在 `messages[2]` 与 `messages[4]` 的 `user` Step Context，条目以 `- {"name": "longds-bench", "description": "Use for LongDS-Bench data-analysis turns delivered by the runner.` 开头。第二份请求的 `messages[2]` 和 `messages[3]` 仍是原生调用和配对回执。[加载前实发](../../../.tmp/longds-task2-deepseek-flash-pair-20261128/personal/sdk/593febcdbcd44f5b8218ce2f989a1997.http.request.json) · [加载后实发](../../../.tmp/longds-task2-deepseek-flash-pair-20261128/personal/sdk/c3d507cf34ba45d5a3bd553f18e61340.http.request.json)

以上结果覆盖请求、权限、脚本引用和恢复边界。模型调用为零，真实用户任务成绩沿用原运行身份。需要新真实 E2E 复现同一问题才重新打开本项。相同目录跨步骤重复发送由[独立候选](../to_verify/skill-catalog-history-reuse.md)记录。
