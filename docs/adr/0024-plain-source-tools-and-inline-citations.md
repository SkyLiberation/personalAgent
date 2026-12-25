# ADR 0024：按正文行坐标搜索和读取

2026-09-16 决定。网页正文按自然行保存和定位，文件访问遵循[会话文件契约](../context/tool.md#会话文件替换决定)。

## 背景与决定

旧网页正文以 JSON 行保存字符片段，搜索会命中 URL 元数据，也会漏掉跨片段的连续词。现保留提取的原始正文，来源元数据留在外层；成功外置的正文由 Artifact 保存并通过会话文件访问。模型用 `grep_file` 定位，用 `read_file` 按同一坐标取回原件。

### 文件搜索插件与引擎交付

MS-Eval 的 [电商对标题](../../.tmp/ms-pa-read17-1222/fresh/ecommerce-market-benchmark-retry1/ecommerce-market-benchmark/web.log#L104)中，主会话已取得订单原件，三次搜索都因宿主缺少 `rg` 失败。仅在评测容器安装系统包会让其他部署继续依赖 PATH。决定由产品依赖锁定 `ripgrep-bin`，由搜索插件解析安装清单中的可执行文件。部署时安装，首次搜索时定位并缓存成功结果。禁止在搜索时下载或借用系统程序。

参考 DSH `9e7a0955` 的 [SDK 装配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/sdk-preset/presets/standard.patch.yml#L32)、[搜索执行](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/fs/tool-fs-search/src/search-core.ts#L20)和[随包定位](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/util/ripgrep/src/index.ts#L14)。采用独立插件、固定参数、禁读用户配置、30 秒期限和 20,000,000 字节原始输出上限。DSH 支持目录搜索，本工具的授权单位是[任务树](0064-continuable-agents-and-background-results.md#本地任务树的文件访问)中的单份原件或沙箱文件，只通过标准输入传递已授权正文，不开放宿主路径或目录遍历。

#### 文件操作与搜索独立装配

只启用搜索时，原装配只能检索原件。生产容器中，沙箱按文件操作插件名决定是否提供工作区，文件操作插件又收集匹配器来注册工作区搜索。仅移动搜索函数会留下第一处依赖。采用同版 DSH [文件操作](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/fs/tool-fs/src/index.ts#L82)和[搜索](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/fs/tool-fs-search/src/index.ts#L104)各自注册的做法。

- **FS1**　[tool-fs](../../src/personal_agent/plugins/workspace/tool_fs/plugin.py) 注册原件读取和工作区读写编辑。[tool-fs-search](../../src/personal_agent/plugins/workspace/tool_fs_search/plugin.py) 用同一个私有引擎注册原件与工作区搜索。删除旧插件名和跨插件匹配器收集。两者各自的 `include_workspace` 默认开启，只影响自身。只允许原件时需分别关闭。
- **FS2**　任一主预设选择其中一项且部署有绑定时，[文件沙箱](../../src/personal_agent/plugins/sandbox/fs_sandbox/plugin.py)提供工作区服务。每个预设只注册所选操作。[文件声明](../../src/personal_agent/plugins/workspace/file_actions.py)按本步授权合并同类来源。保留[原件授权与快照绑定](../../src/personal_agent/application/conversation/local_tools.py)和[工作区读取授权](../../src/personal_agent/application/conversation/workspace_file_tools.py)。[引擎](../../src/personal_agent/plugins/workspace/tool_fs_search/ripgrep.py)只接收文本与匹配条件，返回 UTF-8 字节区间。[应用层](../../src/personal_agent/application/conversation/file_search.py)将区间投影到原文行列并分页。无命中可正常返回空结果，启动失败、无效正则、超时或输出超限必须明确失败，不交付部分命中。

**装配与回放验收**　通过 `build_container` 检查两个插件同时启用、各自单独启用、全部关闭、无工作区绑定、单独或同时关闭工作区共 8 种组合。FS1 要求每项操作只由一个插件注册。FS2 要求模型声明排除未启用的来源，并拒绝未声明的路径。出现授权扩大或回放差异时撤回相应改动。

在只读和可写配置下分别核对了注册表与工具声明。只选搜索时，仅声明 `tool_grep_file`，原件和工作区各有一条分支。未绑定工作区或关闭搜索插件的工作区选项时，仅保留原件分支。未声明路径被拒绝。旧插件名 `files` 在装配时被拒绝。

用上述 MS-Eval 原件和三份实际参数在 Windows 清空进程 PATH 后离线回放，分别命中 300、100、100 条，共 4 页。行号、原文和分页与原件一致，无授权的原件引用被拒绝。本次只验证装配、声明和原件回放，未运行真实模型或沙箱文件写入。

#### 引擎交付的历史验证

2026-12-22 [离线验收](../../.tmp/ms-rg-search-1222/verification.json)复用该次运行封存的 9,045 行订单原件和三份实际搜索参数。[Windows](../../.tmp/ms-rg-search-1222/windows.log) 与 [Linux](../../.tmp/ms-rg-search-1222/linux.log) 在清空进程 PATH 后分别得到 300、100、100 条命中，每页行号、正文、总数和续页位置均与原件一致。以本地固定模型响应驱动正式 Web 入口和 WooCommerce 服务，[启用搜索](../../.tmp/ms-rg-search-1222/paenabled2/wire-6.json)时三次搜索成功且旧会话路径被拒绝，[禁用搜索](../../.tmp/ms-rg-search-1222/paoff2/wire-2.json)时仍可读取原件。此验收只覆盖搜索阶段，不据此推断后续委派或整题成绩。

参考 OpenCode 和 Gemini CLI 的独立搜索、读取和分页机制。原版本、取舍、代码差异及验收由[取证记录 §103](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/evidence-acquisition.md#L394)保留。

## 历史验证与退出

原中文任务到达 48 次工具调用上限，返回 `limitation`。同轨迹八稿合法绑定，29 次读搜实际返回的 1,275 行与原文一致。来源核验失败与读取证明保留各自结论。[引用历史反例](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/answer-object-mismatch.md)

旧 `read_action_output` 的人工比较例外随会话文件切换退出。授权、原文、字节范围或来源绑定出现回归时，复验对应的确定性边界。
