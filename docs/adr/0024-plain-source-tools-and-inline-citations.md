# ADR 0024：按正文行坐标搜索和读取

2026-09-16 决定。网页正文按自然行保存和定位，文件访问遵循[会话文件契约](../context/tool.md#会话文件替换决定)。

## 背景与决定

旧网页正文以 JSON 行保存字符片段，搜索会命中 URL 元数据，也会漏掉跨片段的连续词。现保留提取的原始正文，来源元数据留在外层；成功外置的正文由 Artifact 保存并通过会话文件访问。模型用 `grep_file` 定位，用 `read_file` 按同一坐标取回原件。

### 文件搜索插件与引擎交付

MS-Eval 的 [电商对标题](../../.tmp/ms-pa-read17-1222/fresh/ecommerce-market-benchmark-retry1/ecommerce-market-benchmark/web.log#L104)中，主会话已取得订单原件，三次搜索都因宿主缺少 `rg` 失败。仅在评测容器安装系统包会让其他部署继续依赖 PATH。决定由产品依赖锁定 `ripgrep-bin`，由搜索插件解析安装清单中的可执行文件。部署时安装，首次搜索时定位并缓存成功结果。禁止在搜索时下载或借用系统程序。

参考 DSH `9e7a0955` 的 [SDK 装配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/sdk-preset/presets/standard.patch.yml#L32)、[搜索执行](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/fs/tool-fs-search/src/search-core.ts#L20)和[随包定位](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/util/ripgrep/src/index.ts#L14)。采用独立插件、固定参数、禁读用户配置、30 秒期限和 20,000,000 字节原始输出上限。DSH 支持目录搜索，本工具的授权单位是[任务树](0064-continuable-agents-and-background-results.md#本地任务树的文件访问)中的单份原件或沙箱文件，只通过标准输入传递已授权正文，不开放宿主路径或目录遍历。

[插件入口](../../src/personal_agent/plugins/workspace/tool_fs_search/plugin.py)负责独立装配 `tool-fs-search`。读取与搜索共用[原件授权与快照绑定](../../src/personal_agent/application/conversation/local_tools.py)。工作区启用时，`files` 插件收集搜索插件提供的 `TextMatcher`，复用[工作区读取授权](../../src/personal_agent/application/conversation/workspace_file_tools.py)对单个文件做匹配。关闭搜索插件时不注册工作区搜索。[引擎](../../src/personal_agent/plugins/workspace/tool_fs_search/ripgrep.py)只接收文本与匹配条件，返回 UTF-8 字节区间。[应用层](../../src/personal_agent/application/conversation/file_search.py)将区间投影到原文行列并分页。无命中可正常返回空结果，启动失败、无效正则、超时或输出超限必须明确失败，不交付部分命中。

2026-12-22 [离线验收](../../.tmp/ms-rg-search-1222/verification.json)复用该次运行封存的 9,045 行订单原件和三份实际搜索参数。[Windows](../../.tmp/ms-rg-search-1222/windows.log) 与 [Linux](../../.tmp/ms-rg-search-1222/linux.log) 在清空进程 PATH 后分别得到 300、100、100 条命中，每页行号、正文、总数和续页位置均与原件一致。以本地固定模型响应驱动正式 Web 入口和 WooCommerce 服务，[启用搜索](../../.tmp/ms-rg-search-1222/paenabled2/wire-6.json)时三次搜索成功且旧会话路径被拒绝，[禁用搜索](../../.tmp/ms-rg-search-1222/paoff2/wire-2.json)时仍可读取原件。此验收只覆盖搜索阶段，不据此推断后续委派或整题成绩。

参考 OpenCode 和 Gemini CLI 的独立搜索、读取和分页机制。原版本、取舍、代码差异及验收由[取证记录 §103](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/evidence-acquisition.md#L394)保留。

## 历史验证与退出

原中文任务到达 48 次工具调用上限，返回 `limitation`。同轨迹八稿合法绑定，29 次读搜实际返回的 1,275 行与原文一致。来源核验失败与读取证明保留各自结论。[引用历史反例](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/answer-object-mismatch.md)

旧 `read_action_output` 的人工比较例外随会话文件切换退出。授权、原文、字节范围或来源绑定出现回归时，复验对应的确定性边界。
