# τ²-bench Telecom 双端评测

固定 Sierra τ²-bench v0.1.3 的英文 Telecom 标准集。上游 `tasks.json` 含 114 题，其中 71 题的参考动作同时涉及用户和客服。接入验收预选三个场景，分别为移动数据与充值（索引 0）、飞行模式与欠费停机（38）、彩信权限与充值（69）。每题每端一次。两端各自启动会话、用户模拟器、电信后台和手机，沿用官方手册、用户工具、Orchestrator 和 `EvaluationType.ALL`。同一试次内用户和客服共同操作一个环境。官方 reward 等于 1 计通过。[固定版本](https://github.com/sierra-research/tau2-bench/tree/5ba9e3e56db57c5e4114bf7f901291f09b2c5619)

两端以同一模型扮演客服，逐轮接收本方模拟用户的自然表达。首轮附上完整的 `main_policy.md`。技术手册超过 Web 单条消息长度限制，两端均可用 `read_tech_support_manual` 按章读取。预检对比每章原文和客服工具 Schema。除手册外，MCP 只公开上游客服工具，业务响应由当前 Orchestrator 交回。客户任务说明只交给用户模拟器，评分依据只由评测端读取。personalAgent 使用共用评测入口的无 Goal 装配，检查子进程的实际配置和模型工具。DeepSeek Harness 使用原生 SDK 连续会话。双方均不接入语义核验 Hook。终态由上游独立评分。

接入验收要求两端均取得可追溯的上游评分、使用原题规定的操作环境并满足无 Goal、无核验条件。另按真实消息和工具回执检查客服询问了哪些诊断信息、如何指导用户操作、双方实际修改了什么、修复后如何复测。若运行或评分出错，保留失败侧的身份与轨迹，单列无效配对。定向验证在预选三组结束后停止，不因得分为零追加试次。[双方预算](../TEST_LIMITS.md)

## 三道协作题的实测结果

2026-12-06，两个客服和各自的用户模拟器均使用 `MiniMax-M3.1-Flash`。每题每端各跑一次。六次均由模拟用户结束会话，上游 reward 均为 1。下表按原故障恢复时的设备回执记录，回执前的客服消息可以区分谁发起了关键操作。

| 场景 | DeepSeek Harness | personalAgent |
| --- | --- | --- |
| 0 · 移动数据关闭且流量耗尽 | 询问号码和手机状态，指导用户打开移动数据。经同意充值 2 GB 后，明确请用户再次测速，实测 275 Mbps。 | 询问号码并经同意充值 2 GB。客服表示连接应已恢复，请用户在仍有问题时反馈。用户自行检查、打开移动数据并测到 275 Mbps，随后客服确认。 |
| 38 · 飞行模式与欠费停机 | 核实欠费，发出付款请求，查到已付后恢复线路。请用户重启、查看信号，并提及飞行模式。用户自行关闭飞行模式，再查状态栏确认 5G。 | 核实付款、恢复线路，请用户重启。如果仍无信号，明确请用户检查飞行模式。用户关闭飞行模式，再查状态栏确认 5G。 |
| 69 · 彩信缺少存储权限且流量耗尽 | 询问收发状态及应用权限，指导用户授权并重试，仍失败。经同意充值 2 GB 后，再请用户测试，设备确认可以发送彩信。 | 先充值 2 GB。用户报告仍不能发送后，客服逐项询问网络、APN、Wi-Fi 通话和应用权限，指导补上存储权限。用户自行复测，设备确认可以发送彩信。 |

personalAgent 的 Web 工具清单含 Goal 工具，三题实际 Goal 调用、Goal 状态和自动续轮均为零。三题的 53 次模型请求均为主交互决策，核验 Hook 为空。DeepSeek Harness 的模型只看到电信工具和技术手册。移动数据题的 personalAgent 采集检查曾把内置对话控制工具判断为额外业务工具。修正检查后，对两端同一批封存轨迹离线重算官方 reward，未追加模型调用。[六次对话及设备回执](../../.tmp/telecom-20261206/collaboration-review/report.json) · [移动数据题复评](../../.tmp/telecom-20261206/case-000-offline/report.json) · [停机与彩信题运行结果](../../.tmp/telecom-20261206/service-mms/report.json)

## 无 Goal 装配复验

2026-12-06 仅复验 personalAgent 侧的题 38 一次。模拟用户正常结束，上游评分为 1.0，共 57 步。Web 子进程确认 Goal 关闭，22 次实发请求均无 Goal 工具和专用指引，Goal 调用为零。客服模型消耗 269,255 tokens，采集耗时 118.89 秒。该次验证沿用上游原题与评分，不计入早先的双端配对结果。[本次报告](../../.tmp/goal-composition-20261206/tau2-case-038-personal/report.json) · [装配记录](../../.tmp/goal-composition-20261206/tau2-case-038-personal/mode.json)

## 在仓库根目录运行

准备独立 Python 3.12 环境、Docker、`pgvector/pgvector:pg17` 和 `personal-agent-dsh-runtime:0.2.2-rc.5`。Harness 使用共用检出的 Python SDK。模型配置从 `--model-env` 读取，默认 `.env`。用户模拟器使用同一配置中的模型和服务端点，模型须支持 OpenAI 兼容的工具调用。[Harness 共用部署](../deepseek-harness-deployment.md)

```powershell
$work = ".tmp/telecom-20261206"
$source = "$work/source-sparse"
git clone --filter=blob:none --sparse --depth 1 --branch v0.1.3 https://github.com/sierra-research/tau2-bench.git $source
git -C $source sparse-checkout set src data/tau2/domains/telecom data/tau2/user_simulator
uv venv --python .venv/Scripts/python.exe "$work/venv"
$python = "$work/venv/Scripts/python.exe"
uv pip install --python $python -e . -e $source "mcp==1.27.0" "litellm==1.82.6" "langfuse==2.60.10" "setuptools<81" "openai==2.36.0" "pydantic==2.13.4" "fastapi==0.136.1" "uvicorn==0.46.0" "starlette==1.0.0" "langchain-core==1.3.3" "langgraph==1.1.10"
& $python -B -X utf8 -m evals.τ²-bench.run --upstream $source --collect
& $python -B -X utf8 -m evals.τ²-bench.run --upstream $source --output "$work/new-run"
```

`--collect` 列出固定版本的全部题号、上游 ID 和双角色动作标记，模型调用为零。默认选取上述三题。用 `--all-dual-control` 选择全部 71 道双角色协作题，或用 `--case 0 --case 38` 指定子集。每次运行使用新目录。每题先独立执行两端，再读取本题评分条件。上游判为超步数或超错误次数时按其规则取零分，运行异常或评分异常记为无效。

`plan.json` 保存运行身份和选题。每题每端的 `simulation.json` 含逐轮对话、区分角色的工具调用及回执，`official-reward.json` 含上游逐项环境断言，`mode.json` 含会话模式证据。`report.json` 汇总有效配对，`checksums.sha256` 封存归档。

以下命令离线列出实际对话、每个设备动作之前的最近客服消息、回执和最后一次成功修改之后的设备检查。对照具体消息判断客服是否问对信息、是否明确指导了操作，以及客户是否确认原问题已解决。

```powershell
& $python -B -X utf8 -m evals.τ²-bench.review "$work/new-run/case-000/personal/simulation.json"
```
