# DeepSeek Harness 怎样把一份技能说明送到需要它的 Agent？

用户让 Agent 分析一份数据。机器上装了多个技能，其中只有一个说明了这批题目的文件布局、分析步骤和配套脚本。模型需要先知道**有哪些技能值得选**，选中后拿到**当前版本的完整说明**，再用会话已有的工具执行具体工作。这三个时刻分别能从目录消息、工具回执和后续工具调用中看到。

本文依据 DeepSeek Harness 提交 `841f76d3c51966375ebed9b25512ebce4ac02079`。以下行为以装配技能注册表、文件系统提供方及 `tool-skill` 消费方为前提。LongDS 的目录选择来自本工程的评测配置。

## 1. 项目、用户和评测各有自己的技能，同名时模型会读到哪一份？

例如开发者在用户目录维护通用的对账步骤，当前项目又提供同名技能，专门规定退款按到账日统计。文件系统提供方从会话当前目录定位项目根，扫描所配置根目录的直属 `<name>/SKILL.md` 或 `<name>.md`，读取含有 `name`、`description` 的有效元数据。技能包内部的 `scripts`、`references` 可被正文引用，不会因为其中还有 Markdown 文件就全部成为目录条目。

| 技能来自哪里 | 同一个文件系统提供方中的查找顺序 |
| --- | --- |
| 项目 | 项目根的 `.dsh/skills`（100），其次为 `.agents/skills`（200）。优先取最近的 Git 项目根，找不到时用当前目录。 |
| 显式附加目录、用户目录 | `customSkillDirs`（300），然后是 DSH 用户技能目录（400）和 agents 用户技能目录（500）。 |
| 随部署提供的固定技能 | 显式 `bundledSkillDir` 对应的根目录（600）。仅配置这个字段仍会扫描默认项目与用户根。 |

注册表先看条目所在的注册作用域，较近作用域的同名定义优先。在同一层再比较 rank，数值小者优先，同 rank 按注册顺序。因而上表能解释同层文件系统来源的覆盖关系。若某个 preset 还注册了专用提供方，还需要看它所在的作用域。[文件系统发现与排序](../../evals/agents/deepseek-harness/packages/skill/skill-filesystem/README.zh.md) · [技能注册表](../../evals/agents/deepseek-harness/packages/skill/skill/src/index.ts)

**LongDS 为什么不直接把技能放到项目目录？** 持久 Bash 变体把评测技能只读挂载到 `/dsh-skills`，同时设置 `includeDefaultRoots: false`、`bundledSkillDir: "/dsh-skills"`、`watch: false`。对这个文件系统提供方而言，固定目录决定候选集合，开发机用户目录和题目项目目录里的同名技能均不参与选择。只读挂载保护技能文件，关闭默认根控制发现范围，两项配置各有用途。[评测启动器](../../evals/longDS/run_longds_harness.py) · [评测配置](../../evals/deepseek_runtime.py) · [沙箱与挂载](sandbox.md)

## 2. 第一次模型请求里有完整教程吗？调用 `skill` 又增加了什么？

上游提供了一个编辑 Cordis 组合的会话样例。沿这份记录，可以看到目录与正文之间的交接。

1. 第一次模型请求前，插件为该 Agent 发布来源为 `skill-catalog` 的持久用户角色消息。里面列出 `editing-cordis-compositions` 等技能的名称和简短描述。模型据此判断该选哪一个。
2. 模型调用 `skill({"name":"editing-cordis-compositions"})`。注册表按当前会话和名称找提供方，文件系统提供方此时重新读取所选文件的正文。
3. 工具返回带名称的 `<skill_content>`、技能基准目录和资源引用说明。模型现在能按技能提供的位置查找配套文件。如果正文要求运行脚本，还要另行调用当前会话可用的执行工具。

因此排查“模型知道技能名却没用它”时，可以先找 `skill` 的调用与回执。如果已有回执，再查后续究竟读取了哪份资源、运行了什么命令。仅收到正文不会执行脚本、安装依赖或改变工作区权限。[技能加载会话样例](../../evals/agents/deepseek-harness/snapshots/session/skill-load/session.v4.jsonl) · [目录消息与工具实现](../../evals/agents/deepseek-harness/packages/skill/tool-skill/src/index.ts)

## 3. 用户输入 `/技能名`，还需要模型自己决定调不调用吗？

一个团队可能希望模型按任务自主选择“账单核对”，也希望用户能明确指定“用本项目的发布检查单”。Harness 为同一份正文提供两个入口，提供方可以分别控制。

| 触发方式 | 谁选中技能 | 模型得到什么 |
| --- | --- | --- |
| 用户给出普通业务请求 | 模型根据目录选名并调用 `skill` | 调用成功后，工具回执带入正文。`disable-model-invocation: true` 会关闭该技能的模型目录和按名加载入口。 |
| 用户显式输入可调用的 `/name` | 插件在准备模型步骤时识别用户指令，按当前目录解析名称 | 该步直接收到同一格式的技能正文。`user-invocable: false` 可以单独关闭这个用户入口。 |
| 此部署设定 `excludedSkills` 排除某个名称 | 配置对该消费方的两个入口同时生效 | 目录、模型显式加载及用户斜杠调用均排除该名称。 |

这也解释了为什么“我在聊天里能输入这个命令”和“模型自己能发现这个技能”需要分别验证。[用户与模型调用规则](../../evals/agents/deepseek-harness/packages/skill/tool-skill/README.zh.md) · [元数据解析](../../evals/agents/deepseek-harness/packages/skill/skill-filesystem/src/index.ts)

## 4. 会话进行中，技能被修改、撤走，还是暂时读不到？

| 实际变化 | Harness 怎么处理 | 用户能在下一步观察到什么 |
| --- | --- | --- |
| 只修改步骤正文，例如更换脚本参数 | 文件系统提供方每次加载都读取当前正文。名称与描述保持一致时，无须重新发布相同目录。 | 再次加载会得到新参数。已写入历史的旧工具回执仍记录上次读到的内容。 |
| 从 IDE 改名，或通过文件工具新增、删除技能 | 启用监视时，提供方使发现结果失效。第一方 `write`、`edit` 对相关路径也可主动触发刷新。插件在后续步骤比较目录变化。 | 目录发生实质变化时发布替换消息。模型从旧记录记得已删除的名称，再次加载时会得到不可用结果。 |
| 最后一项技能被移除 | 上次发布过目录，这次完整扫描确认集合为空 | 追加空目录停用旧名称。若首次完整发现就为空，则可以省略目录消息。 |
| 某个根目录暂时无法读取，其他根仍正常 | 提供方标记本次发现不完整，保留已确认条目并在下次查询重试 | 模型收到带警告的目录，能区分“本次无法完整发现”和“已确认没有技能”。 |

LongDS 的上述配置显式关闭监视，评测目录也只读。阅读通用文件监视用例时，需要将其与这个固定评测环境区分开。[变更检测](../../evals/agents/deepseek-harness/packages/skill/skill-filesystem/README.zh.md) · [目录替换与缺失处理](../../evals/agents/deepseek-harness/packages/skill/tool-skill/src/index.ts)
