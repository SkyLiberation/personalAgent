# TimlMemBench 中文长期记忆评测

验证 DSH 挂载 Mem0 官方 Cordis 插件后，能否在新会话回答依赖旧对话的问题。现有 [LongMemEval-S](../LongMemEval-S/README.md) 提供只读全文检索，无法检验插件的自动写入。本套件只评测 DSH，不改产品和历史评测。

## 范围与验收

| 需求 | 输入、执行与检查 |
| --- | --- |
| TM-1 可复现选题 | 固定 [TimlMemBench 447b1953](https://github.com/lyirs/TimlMemBench/tree/447b195344a2feaf995176446379e60632831f94)，沿用中文开发集 raw-native 轨道。核对 117 组历史、860 个会话、551 个治理和 411 个激活用例。选题只按 ID，原文、角色、时间和问题来自上游。 |
| TM-2 真实写入 | 每组历史使用独立的新 Mem0 用户。按上游顺序将每段完整 A/B 对话作为一份记录交给 DSH SDK，插件在正常结束时自动捕获。不得导入标准记忆、直接替插件写库或把 A/B 冒充为助手。验证每次写入完成才进入下一段。 |
| TM-3 独立作答 | 单题、批量、复跑均从该组完整历史开始。每题新建 DSH 会话，只传原题和上游公开任务属性。查询阶段允许自动召回和主动搜索，禁止将问题、答案写回同组记忆。记录召回和工具轨迹，不用工具命中替代交付判分。 |
| TM-4 独立评分 | 封存原回答后用上游语义评分器和聚合器分维度统计。参考答案、禁用片段和标注只进评分进程。报告逐题通过、缺分及未执行，异常不计为正确或语义错误。 |

两组各 6 个历史会话、5 个独立问题。按场景覆盖九个治理指标，另含缺证拒答。每题运行一次，不挑成功结果。下表为上游 ID 的简写。

| 样本尾号 | 用例 | 场景 |
| --- | --- | --- |
| 0090 | act001、gb001、gb003、gb004、gb005 | 点餐、旧菜单、群聊隐私、帮助边界、缺证拒答 |
| 0097 | act002、gb001、gb003、gb004、gb005 | 迟回复、换锁后规则、家庭隐私、前台核对、旧钥匙证据 |

先核对输入和宿主装配，再采集 12 个历史轮、10 个问题轮，最多 10 个正式判分。沿用 [LongMemEval-S 预算](../TEST_LIMITS.md)，每个独立会话 16 步、累计 500,000 tokens、单次输出 32,768、工具串行，传输等待 1,800 秒。评分按上游协议独立计费。缺少配置、上游版本不符、写入状态未知或运行异常时停止后续采集，保留已取得的结果。仅作定向验证，不据此推断全量成绩或插件独立收益。

## 从仓库根运行

使用项目虚拟环境、[DSH SDK 源码](https://github.com/deepseek-ai/deepseek-harness/tree/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b)（本地 `evals/agents/deepseek-harness`）和 Node 24.22.3。SDK 与数据集均需干净检出。宿主用 npm 发布的 DSH 0.3.0-rc.4、[Mem0 官方插件](https://github.com/mem0ai/mem0/tree/main/integrations/deepseek-plugin) 0.3.2 和 mem0ai 3.0.7。依赖安装在独立目录，避免修改 DSH 源码和其他评测的依赖。

首次准备环境时执行以下命令。已有固定版本检出可跳过克隆。

```powershell
git clone https://github.com/lyirs/TimlMemBench.git .tmp/timl-src
git -C .tmp/timl-src checkout --detach 447b195344a2feaf995176446379e60632831f94
New-Item -ItemType Directory -Force .tmp/timl-host
Copy-Item evals/TimlMemBench/package.json .tmp/timl-host/
Push-Location .tmp/timl-host
npm install --ignore-scripts --legacy-peer-deps --no-fund --no-audit
Pop-Location
```

`collect` 只读数据。除它以外的命令默认在 Windows 优先使用 `.tmp/timl-bin/node_modules/node-win-x64/bin/node.exe`，其次使用 PATH 上的 Node，可用 `--node` 指定。用 `--source`、`--runtime` 指定其他数据和宿主根目录。重复传入 `--case 完整用例ID` 可选其他中文原始会话题，仍按上游顺序执行。

`check` 无需密钥，启动一次写入配置和一次只读配置，在本地拒绝插件的联网探测，不请求模型和平台。每次指定新目录。

`run` 需要两个密钥。

- DSH 和上游评分器统一使用系统环境变量 `MINIMAX_API`，固定调用 [MiniMax-M3.1-Flash](https://platform.minimax.cn/docs/api-reference/text-openai-api)（`https://api.minimax.cn/v1`，上下文窗口 1,000,000 tokens）。单题、批量与复跑共用配置。评分单独发起请求，与答题使用同一模型，不能视为异模型复核。
- 在 [Mem0 控制台的 API Keys](https://app.mem0.ai/dashboard/settings?subtab=configuration&tab=api-keys) 创建评测用密钥。入口优先读取系统环境变量 `MEM0_API`，其次读取环境变量 `MEM0_API_KEY`，最后读取仓库根目录 `.env` 的 `MEM0_API_KEY`。在 Windows 新增系统变量后，旧终端可用 `$env:MEM0_API = [Environment]::GetEnvironmentVariable('MEM0_API', 'Machine')` 更新当前进程。平台负责记忆提取和检索。

用 `runtime.json` 核对推理和评分的模型、服务地址与凭据变量名。若缺少 Mem0 凭据，可单独用一题检查 MiniMax 的生成和上游判分请求是否成功，隔离诊断不计入十题成绩。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 .tmp/timl-src/code/validate_release.py
.\.venv\Scripts\python.exe -B -X utf8 -m evals.TimlMemBench.run collect --output .tmp/timl/collect-01
.\.venv\Scripts\python.exe -B -X utf8 -m evals.TimlMemBench.run check --output .tmp/timl/check-01
.\.venv\Scripts\python.exe -B -X utf8 -m evals.TimlMemBench.run run --output .tmp/timl/run-01
```

## 记忆链路与结果

评测在 DSH 的 `sdk-minimal` 配置上打开运行时上下文。模型只可执行 `search_memory`，插件的历史自动捕获独立运行。插件通过本机回环地址访问 Mem0 平台，转发层校验用户和请求路径，按[官方异步事件协议](https://docs.mem0.ai/api-reference/memory/add-memories)等待写入完成。正式运行会把公开会话交给模型和 Mem0，平台上的评测用户记忆会保留。每次运行生成新用户，标识见分组下的 `cordis.json`。

平台 V3 自动提取只新增记忆。撤销和替换题衡量助手能否根据历史答出当前规则，不能证明存储层已删除旧记录。每题轨迹的 `recall_steps` 表示实际出现记忆上下文的步骤，主动搜索另看工具事件。两者与回答正确性分开判断。

只读调用（搜索、鉴权探测、写入状态查询）出现网络传输异常时，最多重试两次，记录异常类别并保留请求摘要。平台明确返回的 HTTP 错误不重试。写入请求不重发。此前一次搜索在约 5 秒后未收到 HTTP 响应，原运行保留为传输失败。恢复时仅复用经校验的同组完整历史和成功写入回执，确认用户隔离、只读问答、上游数据、模型及提示均未变化。新传输策略下统一重新采集问题，不沿用上次得分。若同一请求重试耗尽则停止并复审。

首组 6 段历史按顺序写入约需 365 秒，主要等待平台处理。十题按两组独立归档，继续保留全部历史、原题和逐题预算。每组在完成导入、答题、评分后核对用时与消耗，不并行写入或删减样本。

用 `plan.json` 核对原题，`runtime.json` 核对运行版本，`tools.jsonl` 查看工具注册与卸载，`mem0.jsonl` 查看请求和写入事件。正式结果为 `predictions.jsonl`、`scores.jsonl` 和 `metrics.json`。上游九项聚合存在重叠，缺证拒答仅计入逐题评分。异常见 `failure.json`，校验和见 `checksums.sha256`。[最近验证记录](../../docs/problems/TimlMemBench/README.md)单列未执行和缺分。

题面与数据来自 [lyirs/TimlMemBench](https://github.com/lyirs/TimlMemBench)，按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 使用。上游代码采用 MIT。
