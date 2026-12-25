# Skill 的发现、加载与上下文

**模型先看技能摘要，再按任务加载正文。** 这样可以向模型提供可选方法，又能把无关技能的长指令留在上下文之外。分析脚本及数据访问仍须经过各自的执行授权。

> 〔数字〕对应文末的[本地归档](#本地归档)，需在保存该次运行记录的环境中查阅。

`skill-bundled` 提供部署内置技能，`skill-filesystem` 发现用户和工程技能，`tool-skill` 汇总可见目录。目录为空时不提供加载工具。调用 `tool_load_skill` 后，正文作为工具回执进入历史，按可见性和容量规则保留或重读。

[来源与绑定](#1-部署与可见范围) · [加载协议](#2-模型请求与工具回执) · [历史重读](#4-历史裁剪摘要与重读) · [随包技能](#5-随包技能)

## 1. 部署与可见范围

| 来源 | 安装位置与绑定 |
| --- | --- |
| 工程级 `project` | `PERSONAL_AGENT_SKILL_SCOPES.projects` 将绝对工程根绑定到固定 Web owner 的 `session_id`。 |
| 用户级 `user` | 使用 Web 后端进程运行账号的主目录，供固定 owner 跨会话使用。 |
| 部署打包 `bundled` | `PERSONAL_AGENT_SKILL_ROOT` 指定实例级只读目录。仓库随包目录为 `src/personal_agent/bundled_skills`，启用时显式配置。 |

[所选技能来源](../env.md#按能力选择内置插件)须与加载器在同一预设内。Web 入口只传递身份和主目录。技能来源工厂将工程级与用户级目录绑定到固定 owner。[技能服务](../../src/personal_agent/plugins/context/skills.py)通过 Dishka 收集本预设内的 `SkillProvider` 启动快照，同层按提供方声明顺序选择。已认证的 Web 会话依次查工程级、用户级、部署打包。其他入口只查部署打包。工程根和用户主目录内部依次查 `.dsh/skills`、`.agents/skills`。同名项以优先级最高的定义为准，再检查 `disable-model-invocation: true`。若胜出项禁止模型调用，该名称从目录移除，下级同名项不会递补。[部署配置](../env.md) · [作用域 ADR](../adr/0057-conversation-skill-scope.md) · [目录合并实现](../../src/personal_agent/application/conversation/skills.py#L128)

每个技能安装为 `<name>/SKILL.md`。扫描读取根目录的直接子目录中的 `SKILL.md`，文件采用 UTF-8，最大 64 KiB。YAML frontmatter 的 `name` 必须与目录名相同，`description` 及其后的 Markdown 正文均需非空。加载器校验目录和技能文件的链接限制。Runtime 启动时为每个安装包固定来源、宿主目录和正文。清单及正文变更在重启后生效。存在工程级或用户级绑定时，Journal 保存作用域目录摘要。恢复或继续已有会话时若摘要变化，Runtime 要求新建会话。该摘要记录可见目录的来源、顺序和根目录摘要，正文更新仍遵循启动快照。[文件加载](../../src/personal_agent/infra/skill_files.py) · [会话作用域校验](../../src/personal_agent/application/conversation/service.py)

## 2. 模型请求与工具回执

1. **注册和筛选。** 配置中存在可由模型调用的技能时，组合根注册只读工具 `load_skill`，主模型看到的调用名是 `tool_load_skill`。是否声明由 `skills` 工具组、`skills:read` 权限、当前会话可见目录、目标阶段和执行控制共同决定。普通工具次数耗尽时保留声明，派发前拦截加载。[技能装配](../../src/personal_agent/plugins/context/skills.py) · [工具准入](../../src/personal_agent/tools/load_skill.py) · [Conversation 工具列表](tool.md#当前本地工具列表)
2. **披露目录。** 本步能够执行加载时，主请求末尾的 Step Context 以 `user` 消息携带 `<available_skills>`，每项只有 `name` 和 `description`。固定工具描述要求用户点名或任务明确匹配时先按名加载。参数 Schema 只声明 `name` 的形状，随会话变化的目录留在 Step Context。同一次请求的能力筛选和目录渲染共享一次可见目录合并。准备钩子刷新运行输入时，同时刷新有效能力和目录。普通工具次数耗尽时省略目录，末尾改为提供额度收尾指引。[额度收尾反馈](agent-loop.md#11-普通工具额度耗尽后的收尾反馈) · [工具说明](../../src/personal_agent/application/conversation/skill_tool.py)
3. **按名执行。** 模型以 `{"name":"<技能名>"}` 调用。工具按网关传入的认证主体、会话和入口选择一次同名包。成功的内部结果必含 `name`、`source` 和 `instructions`。包的宿主目录留在进程内。名称不可用时返回“该技能不可用。请核对当前会话技能目录中的准确名称。”[加载实现](../../src/personal_agent/tools/load_skill.py#L12-L38)
4. **回送正文。** 下一次请求以 `tool` 消息和原 `tool_call_id` 配对。回执在体积上限内时，主循环把完整 Markdown 放入 `<skill_instructions>`。序列化回执超过 50 KiB 时，保留技能名称和来源，将正文原样写入会话文件，并提供有界预览及原件定位。模型可通过获准的读搜工具续读。外置失败时回执说明原件不可补读。技能提供执行说明，配套文件和命令仍经获准工具处理。Runtime 按既有规则决定工具权限、执行和交付。[正文渲染](../../src/personal_agent/application/conversation/interaction_projection.py#L101-L115) · [回执外置](../../src/personal_agent/plugins/core/tools/execution.py) · [模型消息配对](../../src/personal_agent/plugins/llm/llm/infra/sdk.py#L310-L328)

### 2.1 随包脚本

[技能工厂](../../src/personal_agent/plugins/context/skills.py)仅在 Bash 已装配且会话工具组与精确名称都允许 Bash 时提供脚本发布能力。加载时还要核对本轮的 Bash 绑定。脚本准备按载入结果的来源定位同一个包，核对作用域和正文，再读取该包 `scripts/` 下的普通文件，包括同目录依赖。Runtime 保存确切字节。原工具回执在正文前通过 `<skill_resources>` 提供容器内的只读资源根。普通模式与任务工作区使用 `/workspace/skills/<name>/<摘要>`，共享工作区使用 `/workspace/inputs/skills/<name>/<摘要>`。相同名称和文件内容得到相同目录。在同一任务中重读相同版本时，新回执引用此前已授权的不可变脚本。目录按 Bash 相对路径规则校验，单个脚本包文件总量上限为 64 MiB。[资源读取](../../src/personal_agent/infra/skill_files.py#L87-L117) · [脚本复用契约](../adr/0058-skill-script-resources.md#同任务重读复用脚本引用)

模型用该资源根解析相对路径，随后单独提交 `tool_bash` 命令，例如用容器内的 Python 运行 `<资源根>/scripts/report.py`。Bash 从当前任务已提交的加载回执冻结输入。一次批次中同时提交的新加载与 Bash 调用仍以该批开始前已提交的资源为准。命令执行、授权、超时和恢复继续走 Bash 的原契约。资源准备失败时提交失败回执，脚本引用在成功回执提交后才纳入 Bash 可见范围。[Bash 输入选择](../../src/personal_agent/application/conversation/resource_projection.py#L24-L81) · [设计与验证](../adr/0058-skill-script-resources.md)

## 3. 重复调用与提醒

| 调用情形 | 回执与反馈 |
| --- | --- |
| 同一批或不同步骤，用不同合法 ID 读取同一技能 | 每个获准并成功执行的调用都从进程目录取正文，产生自己的回执。多个回执可以同时保留在模型历史中。 |
| 同一批出现相同调用 ID | 原生动作协议拒绝该批次。 |
| 当前运行内再次使用已提交的调用 ID | 准入返回 `duplicate_action_id`，本次调用未执行。 |
| 当前用户轮次的可见历史中，连续第 3、5、8 次成功加载同名技能 | 回执照常返回。Runtime 在触发批次的工具结果之后附加独立的 `system` 提醒，供模型查看最近回执并判断下一步。 |

提醒按可见原生回执的调用顺序推导，计数以本次用户轮次为界。不同技能、其他动作、工具调用失败或拒绝以及用户补充输入都会断开这段连续计数。每次成功加载仍经过正常权限和工具预算。[同批准入](../../src/personal_agent/plugins/core/tools/execution.py) · [同批调用 ID 校验](../../src/personal_agent/application/conversation/model_actions.py#L576-L582) · [已提交 ID 校验](../../src/personal_agent/plugins/core/tools/execution.py) · [提醒投影](../../src/personal_agent/application/conversation/model_history.py#L208-L322)

## 4. 历史裁剪、摘要与重读

- **目录按当前请求生成。** 加载工具仍可用时，名称和描述会再次进入 Step Context。目录披露独立于旧工具历史，已加载正文沿普通原生工具回执接续。
- **旧正文可先被裁剪。** 上下文达压时，符合条件的旧回执超过 8,192 个 Unicode 码点，可只保留前 4,096 和后 1,024 个码点，并插入固定省略标记。最新回执同样适用。此处计量的是渲染后的工具回执。工作摘要读取相同的短版及原调用 ID，已有的 `<skill_resources>` 仍在回执头部。[裁剪实现](../../src/personal_agent/plugins/context/compaction_tool_result_pruner/policy.py) · [摘要取材](../../src/personal_agent/application/conversation/history_compaction_source.py)
- **摘要覆盖后，旧调用、回执及提醒退出模型请求。** 工作摘要概括旧交互。原回执可从 Journal 和覆盖该回执的历史快照追溯。已外置的正文由该回执引用的会话文件保存。当前读搜工具可用时，Runtime 按快照提供原件定位。技能仍可见且加载工具能执行时，模型也可以按名称重新加载。重复提醒按当前可见历史重新推导。[历史压缩规则](context-management.md#1-历史压缩) · [快照原件定位](agent-loop.md#31-压缩后如何定位工具原件)

内联、外置及外置失败的正文投影均保留技能名称和来源。成功回执读取时校验这两个字段。重复提醒从可见成功回执取名称，正文外置不改变计数。[回执上限](tool.md#1-触发条件) · [提醒身份投影](../../src/personal_agent/application/conversation/model_history.py#L268) · [重构验收](../optimization/completed/skill-loading-refactor.md)

正式 Web 用例要求读取技能末尾的校验短语。长技能首次请求在提交成功的加载回执后返回 HTTP 500。修复后，51,965 字节的正文逐字写入会话文件，原调用的 `tool` 消息携带可读定位，提交的回执为 51,200 字节。模型读取原件后在答复中给出校验短语。短技能仍在原生消息中携带全文。用旧版的失败轮次恢复，也取得末尾短语，未重复加载技能。基线〔1〕 · 请求与原件核对〔2〕 · 旧轮次恢复〔3〕

### 4.1 与 DeepSeek Harness 的压缩对照

固定提交 `4b399c39a6d1479cd84ca591b4d7c88e24d38a96`。DeepSeek Harness 在步前按当前作用域生成 Skill 目录，目录被摘要遮蔽后重新发布。成功加载的正文和资源信息属于普通工具结果，适用统一裁剪和摘要范围，最近保留区间内按原调用配对。其摘要从当前可见历史投影取材，已裁剪的结果以短版进入摘要；原事件继续保留，后续需要完整正文时可以按名重载。[目录恢复](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/skill/tool-skill/src/index.ts#L224-L260) · [裁剪及原件来源](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/compaction/compaction-tool-result-pruner/src/index.ts#L129-L175) · [摘要取材](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/compaction/compaction-basic/src/region.ts#L540-L569)

正式 Web 对照确认，本工程主请求已将 Skill 回执从 35,500 个码点裁为 5,148 个，但工作摘要请求又从 Journal 送入正文中段 `XFER-72C9E6AD`。对应 Skill 回执在摘要请求中也缺少原生 `<skill_resources>`。改动限定在工作摘要的 Skill 取材。Conversation 重用原生 Skill 回执渲染与已提交的裁剪边界，并带原调用 ID，Journal 继续拥有完整回执及裁剪记录。摘要覆盖、原件读取、目录、技能权限和随包脚本沿现有入口。仅当经过真实回执的摘要及后续主请求满足下述判据时，记为该路径验证通过。原件同输入回放〔4〕 · 实际摘要请求〔5〕

用正式 Web 入口和真实模型运行同一项 `line-report` 分批核对任务，在隔离部署缩小声明上下文窗口以触发已有达压规则。使用同一长 Skill 的首部、正文中段和结尾，以及同包脚本输出核对实际结果。基线与目标各一个会话，固定任务、包、模型和窗口，单轮至多 12 个主决策、12 次工具调用及 200,000 tokens。按 SDK 原文确认已裁剪的工具结果仍配对，基线摘要重新出现中段原文，目标摘要只使用短版。压缩后的主请求应保留当前目录、移除被覆盖的旧配对，并可恢复原件及按名重读。用户结果按最终返回的包内核对信息和脚本实出评分。服务中断或未触发时分别保留实际结果与未到达阶段。

首个基线在受限窗口的 Goal 模式先执行了脚本并裁剪 Skill 回执，随后因容量拒绝中断，未到达摘要。比较沿用 LongDS 隔离装配的正式 Web 入口，使用相同的主循环和历史压缩。首轮问题明确仅需执行 `scripts/report.py` 并报告合计。直接模式使用独立基线和目标身份。随后确认带脚本的技能跨轮重载会遇到 Artifact 发布键冲突，按资源 ADR 修复后复跑原比较，摘要实现保持基线版本。首个基线响应〔6〕 · 裁剪后的实发回执〔7〕 · [跨轮重载修复](../adr/0058-skill-script-resources.md#决定与取舍)

对照两组均实际运行脚本并得到合计 318，第二轮均成功加载了技能。目标摘要请求带有裁剪标记、原调用 ID、尾码和资源根，省略的中段没有重新进入模型。两组第二轮均收到容量拒绝。基线接受了摘要检查点，目标未激活检查点。以下诊断对两组真实归档的第二轮状态和模型产出的摘要分别重建候选主请求，检查缩减与既有硬容量，并定位目录、原件和配对；该诊断无需新增实发请求。基线第二轮响应〔8〕 · 目标实发摘要请求〔9〕 · 目标第二轮响应〔10〕

复盘发现 48,500 窗口的主请求最多容纳 15,732 个估算输入 tokens。按归档真实摘要重建的候选主请求，基线约 17,710，目标约 15,966。两者均超过硬上限。目标候选还比原主请求多 41 个估算 tokens。补充的 51,500 窗口目标运行再次把短回执发给摘要模型。两版主请求均在硬容量内，候选仍比原请求多 12 个估算 tokens，未达到严格缩小条件。两条目标运行均在第二轮结束，第三轮未执行。候选主请求回放确认均保留目录、当前轮新回执和旧回执的原件定位，并移除旧回执的原生配对。候选主请求回放〔11〕 · 补充运行实发摘要〔12〕 · 补充运行响应〔13〕

在同一条真实历史的确定性回放中，工作摘要历史材料从 43,717 个码点降至 12,855。短回执仍含原调用 ID、资源根、明确的省略标记和正文尾部。快照摘要与完整原文保持一致。实发请求的结论限于摘要输入和跨轮重载，压缩后的真实模型续跑及三轮用户结果尚未验证通过。同输入回放结果〔14〕

## 5. 随包技能

| 技能 | 适用场景与正文 |
| --- | --- |
| `longds-bench` | LongDS 启用任务级持久 Bash。随包技能指导模型用 `pysession.py` 分析当前轮，在同一 IPython 内核里直接复用已计算的中间表。运行器负责依次投递题目、清理内核和隔离评分。[技能正文](../../src/personal_agent/bundled_skills/longds-bench/SKILL.md) · [运行器交接](../../evals/longDS/skill_session.py) · [沙箱契约](../adr/0056-bash-workspace.md#longds-任务级持久-bash) |

Task 2 的旧核验反馈组在第 11 轮保存 `launch_stats.pkl`，第 12 轮读回后再改权重。定向复验以旧组封存的 Runtime、评测核验 Hook、原题、MiniMax 和预算从空会话运行，只替换 `SKILL.md`。首轮实发请求载入精简后的正文。34 轮的 69 次 `exec` 使用同一连接文件。第 11 轮将四个合格市场留在 `pool`，第 12 轮通过 `gp = pool.copy()` 直接复用该表并完成重算。两次独立评分均为 6/34，第 12 轮均通过。旧第 12 轮〔15〕 · 实发技能回执〔16〕 · 复验第 12 轮〔17〕 · 独立评分〔18〕

## 6. 实发请求示例

以下是旧版强制维护 Goal 时封存的技能回执样本。正式 Web Conversation 的中文回执核对任务要求先同批读取两个 `review-goal-after-update`，再逐步重读。以下是同一用户轮次内 MiniMax-M3.1-Flash 主循环的消息位置。各请求开头的 `messages[0]` 是系统规则，`messages[1]` 是用户原话，`messages[2]` 是 Goal 上下文。表中位置从 0 开始，省略重复出现的历史消息。

| 出站请求 | 与 Skill 相关的消息 |
| --- | --- |
| 同批加载前，第 2 步 | `messages[3]`（`user`）列出目录，包括 `"name": "review-goal-after-update"`。实发请求〔19〕 |
| 同批加载后，第 3 步 | `messages[3]`（`assistant`）有两个参数相同的 `tool_load_skill`，两个 ID 不同。`messages[4]`、`messages[5]`（`tool`）各自配对并返回完全相同的 1,106 字符正文。`messages[6]`（`user`）仍是含摘要的 Step Context。实发请求〔20〕 |
| 第 3 次加载后，第 4 步 | `messages[6]`（`assistant`）单独重读，`messages[7]`（`tool`）返回正文，`messages[8]`（`system`）以“[Runtime 重复调用提醒] 你已连续 3 次用相同参数加载技能 `review-goal-after-update`。”开头，`messages[9]`（`user`）仍含目录。实发请求〔21〕 |
| 第 5 次加载后，第 6 步 | `messages[11]`（`assistant`）重读，`messages[12]`（`tool`）返回正文，`messages[13]`（`system`）提示已连续 5 次，`messages[14]`（`user`）仍含目录。实发请求〔22〕 |

该样本确认同批正文配对及第 3、5 次提醒的位置。第 8 次和历史压缩分支按源码核对。模型额外读取一次，最终答复未准确确认提醒位置。工程级覆盖、用户级回落、主体隔离及作用域恢复限制见独立评测记录。[重复调用验证](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/conversation-loop-boundaries.md#L891) · [作用域评测](../problems/Skill-Use-Bench/SF03_t1_merge_unordered.md#工程级与用户级技能验证)

另一个正式 Web 样本加载 `line-report` 后，主模型在配对的 `messages[4]` 工具回执中收到“Bash 中的只读技能资源根目录为 `/workspace/skills/line-report/……`。”模型随后用目录中的 `scripts/report.py` 汇总同目录数据。实际 Bash 退出码为 0，交付回复含合计 318 和运行标记 `149fa1ff11ece605`。执行清单中的两份文件摘要均与安装原件一致。资源根实发请求〔23〕 · 目标报告〔24〕

## 本地归档

<details>
<summary>展开文中编号对应的原始记录路径（相对于仓库根目录，未随 Git 分发）</summary>

```text
〔1〕 .tmp/conversation-confirmation-skill-20261127/before-enabled/report.json
〔2〕 .tmp/conversation-confirmation-skill-20261127/skill-checkpoints.json
〔3〕 .tmp/conversation-confirmation-skill-20261127/after-legacy/report.json
〔4〕 .tmp/skill-compaction-parity-20261125/replay-summary-before.json
〔5〕 .tmp/skill-compaction-parity-20261125/baseline-reload-fixed/sdk/bb3329d1e04b4267a7f165ae97dbfb1e.http.request.json
〔6〕 .tmp/skill-compaction-parity-20261125/baseline/turn-01.response.json
〔7〕 .tmp/skill-compaction-parity-20261125/baseline/sdk/db8dc286edfb460b9d9f6ffdf39238cf.http.request.json
〔8〕 .tmp/skill-compaction-parity-20261125/baseline-reload-fixed/turn-02.response.json
〔9〕 .tmp/skill-compaction-parity-20261125/target/sdk/7cde7761bc4748c981e42ecaa0c385fa.http.request.json
〔10〕 .tmp/skill-compaction-parity-20261125/target/turn-02.response.json
〔11〕 .tmp/skill-compaction-parity-20261125/replay-continuation.json
〔12〕 .tmp/skill-compaction-parity-20261125/target-headroom/sdk/cbec70db0184483bbd27df5af75ab96d.http.request.json
〔13〕 .tmp/skill-compaction-parity-20261125/target-headroom/turn-02.response.json
〔14〕 .tmp/skill-compaction-parity-20261125/replay-summary-after.json
〔15〕 .tmp/longds-task2-verifier-feedback-20261127/retry/turn-12.trace.json
〔16〕 .tmp/longds-task2-skill-reuse-20261127/retry/sdk/d96e4af96bdc47dfa386b07ce6f5bcd9.http.request.json
〔17〕 .tmp/longds-task2-skill-reuse-20261127/retry/turn-12.trace.json
〔18〕 .tmp/longds-task2-skill-reuse-20261127/score-personal/graded/report.json
〔19〕 .tmp/skill-repeat-contract-20261125/web-target/sdk/9e147be736f14d27ae3ad1f944f3996e.http.request.json
〔20〕 .tmp/skill-repeat-contract-20261125/web-target/sdk/21597a2289a1435c8ff3bd98137bbd6a.http.request.json
〔21〕 .tmp/skill-repeat-contract-20261125/web-target/sdk/0dab78b05aed48b88788aa7fcbcb8dc9.http.request.json
〔22〕 .tmp/skill-repeat-contract-20261125/web-target/sdk/32b5a8f289904e8ca27f21d5747296d5.http.request.json
〔23〕 .tmp/skill-script-resources-20261125/target/sdk/bed1f3a0015d4619a207a5058eb7a336.http.request.json
〔24〕 .tmp/skill-script-resources-20261125/target/report.json
```

</details>
