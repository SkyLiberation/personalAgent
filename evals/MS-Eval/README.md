# MS-Eval 单题验证

`arxiv-survey-presentation` 要求从模拟 arXiv 数据和研究方法指南整理文献，交付 `Survey_Data.xlsx` 和 `NLP_Survey.pptx`。本入口固定 [MS-Eval `4c1bbd3`](https://github.com/LINs-lab/MS-Eval/tree/4c1bbd3dc0d736623bba563e56cfd8666f85daac) 及其 [Toolathlon-Gym `872ebef` 原题、原件和评分器](https://github.com/Danield21/toolathlon_gym/tree/872ebef73f170a565136d4521ddb02b41872362e/tasks/finalpool/arxiv-survey-presentation)。

## 范围与验收

| 编号 | 需求 | 验收 |
| --- | --- | --- |
| `MS-1` | 以同一未改写题面运行 DeepSeek Harness 和关闭 Goal、Goal Verifier、Answer Verifier 的 personalAgent，各一次。 | 归档相同题面摘要、模型配置、两边的独立会话、实发工具声明和终态。personalAgent 的 Web 装配快照须确认三项关闭。 |
| `MS-2` | 两边从同一初始状态开始，只访问本题材料和同一份工具清单。 | 核对原件摘要、模拟指南读取、模拟 arXiv 元数据和 LaTeX 查询、两类 Office 文件读写、工作区互相隔离，以及评分目录和外网不可达。未通过预检时暂停实跑。 |
| `MS-3` | 使用原评分器评估实际工作区文件。 | Agent 运行后封存产物，以同一上游程序评分，保存子项、退出状态和校验和。原题包含委派要求，文件评分与委派观察分别报告。 |

数据集入口负责材料、外部工具装配和归档。上游维护初始数据库与评分语义。personalAgent 沿用 [Conversation HTTP 共用入口](../conversation_http.py) 和评测开关，DeepSeek Harness 沿用 [隔离运行器](../deepseek_runtime.py)。两个 Agent 使用独立的模拟 arXiv 服务和工作区。工具容器禁用外网，仅接收本题初始工作区和模拟网页。评分在模型运行结束后以单独容器处理产物。运行项仅接在 `evals/` 内。

两侧沿用同一个经 `--model-env` 选择的模型及服务方。每侧最多 64 个主模型步骤、800 万累计 token、32,768 单次输出 token、串行工具、无独立工具调用总次数上限。HTTP 或 SDK 等待上限为 1,200 秒。若任一预检失败，停止对应新会话启动。完成本题每侧一次后结束采集。评分聚焦上游发布的文件检查项。该运行不计算 MS-Eval 的 `DA`、`OU` 或 `MSQ`，也不作为 personalAgent 的发布验证。

## 准备

从仓库根执行。单题镜像复用固定摘要的 Toolathlon 基础镜像，从固定的 Gym 源码构建 arXiv、LaTeX、Playwright、Excel 和 PowerPoint 服务。浏览器仅能访问题内模拟网页，原件通过只读工作区工具读取。两边均使用此工具子集，原版 Kimi-Code 的本地执行与委派能力不在本轮装配范围内。

```powershell
git clone https://github.com/LINs-lab/MS-Eval.git .tmp/ms-eval/upstream
git -C .tmp/ms-eval/upstream checkout --detach 4c1bbd3dc0d736623bba563e56cfd8666f85daac
git -C .tmp/ms-eval/upstream submodule update --init toolathlon_gym
$gym = (Resolve-Path .tmp/ms-eval/upstream/toolathlon_gym).Path
docker build --build-context "gym=$gym" -t personal-agent-ms-eval:872ebef -f evals/MS-Eval/Dockerfile evals/MS-Eval
```

DeepSeek Harness 使用 [共用部署](../deepseek-harness-deployment.md) 的 `personal-agent-dsh-runtime:0.2.2-rc.5` 镜像和 SDK 检出。

## 运行

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m evals.MS-Eval.run --upstream .tmp/ms-eval/upstream --collect
.\.venv\Scripts\python.exe -B -X utf8 -m evals.MS-Eval.run --upstream .tmp/ms-eval/upstream --preflight-only --output .tmp/ms-eval/preflight-01
.\.venv\Scripts\python.exe -B -X utf8 -m evals.MS-Eval.run --upstream .tmp/ms-eval/upstream --model-env .env --output .tmp/ms-eval/run-01
```

每次使用新输出目录。`plan.json` 记录输入、代码和预算，`report.json` 记录两侧终态和评分。各侧目录保存工具预检、交付物、实发请求或会话事件和 `official-grader.log`。`checksums.sha256` 绑定封存文件。可用 `--task-image` 和 `--harness-image` 指定相同执行契约的镜像。

## 2026-12-01 定向验证

使用 `MiniMax-M3.1-Flash` 和同一上游题面，两边各完成 1 次，共 1 组有效文件评分。实际模型请求均包含预检确认的 21 个题内 MCP 工具。personalAgent 运行快照确认 Goal、Goal Verifier、Answer Verifier 均关闭。

| Agent | 上游文件评分 | 主模型步骤 | 运行耗时 |
| --- | ---: | ---: | ---: |
| DeepSeek Harness | 37/37 | 39 | 89.70 秒 |
| personalAgent | 37/37 | 43 | 148.02 秒 |

两边均交付一个含三张工作表的 Excel 文件和一个含九页幻灯片的 PowerPoint 文件。两份工作簿的汇总值列均为字面值。运行耗时包括各侧 Agent 启动，单次样本只报告实测结果。评测使用双方共有的题内工具子集，未验证子智能体委派。personalAgent 使用 `4aab772` 上的当前工作树，补丁摘要随运行归档。

本地归档位于 `.tmp/ms-eval-20261201/run-01/`，校验清单 SHA-256 为 `01eb6f17a351b24801ce01d5a9e94cb9f32016a7dc9df132ee4b18c05d6bd95f`。

## 子智能体委派验证

原题要求把两份最终文件的写入交给指定子智能体。每个文件可以由同一个或不同的子智能体完成。同一文件的写入归属于唯一子会话，父会话和其他子会话不能写入该文件。依据实际会话、委派回执、子会话工具结果和最终文件检查，分别记录两个文件的写入归属及上游文件评分。

本轮对 DeepSeek Harness 独立执行一次原题。复用上次的题内工具与隔离预检，在 SDK profile 装配上游进程内委派和结果控制工具。模型、工具数据和评分器沿用上次配置。整棵会话树共享 800 万 token 和 64 个主模型步骤，单次模型输出上限为 32,768 token，运行等待上限为 1,200 秒。最多两名子智能体同时运行。若委派能力、轨迹或文件证据缺失，按实际阶段记录。委派写入检查覆盖原题的交付约束，`DA`、`OU` 和 `MSQ` 不在本轮评分范围内。

personalAgent 继续使用关闭 Goal、Goal Verifier、Answer Verifier 的正式 Web 进程。先核对启用委派后的已注册能力是否能接收本题子任务并写入同一工作区。若唯一注册能力只提供外部研究报告，本轮记录为委派能力不可达，同时保留上次文件评分。

首轮 DeepSeek Harness 已取得两份文件的唯一子会话写入证据。父会话和两个子会话分别用掉 21、11、32 个模型步骤，树级 64 步上限在父会话形成最终答复前耗尽。独立接续一次复跑，把树级步骤上限从 64 提到 96，给子级收尾与父级交付留出额度。保留原题、模型、工具、数据、token 和时间上限以及原评分器。首轮结果独立保留。复跑完成后停止新增试次。

| DeepSeek Harness 步骤上限 | 文件写入归属 | 上游文件评分 | 父会话终态 |
| --- | ---: | ---: | --- |
| 64 | 2/2 | 36/37 | `blocked`，达到步骤上限 |
| 96 | 2/2 | 37/37 | `PI_AI_ERROR`，会话树累计 89 步 |

两轮均在查过 5 篇论文的 LaTeX 后指派写入。`excel-writer` 独立写入 `Survey_Data.xlsx`，`pptx-writer` 独立写入 `NLP_Survey.pptx`。父会话和其他子会话未对这两份文件发起写入。原 37/37 的单智能体样本由父会话写入两份文件，写入归属检查拒绝该样本。首轮 Excel 的方法列缺少上游判据要求的 `Self-Consistency` 表述。复跑两份文件通过全部上游检查，两轮父会话均未返回最终答复。

personalAgent 的正式 Web 能力清单确认，启用委派后只注册 `gpt_researcher` A2A 研究报告能力。当前装配没有可写入本题共享工作区的子智能体，记录为委派能力不可达。本次能力预检未发起模型调用。上次 37/37 的文件评分来自无委派运行。

本地归档位于 `.tmp/ms-delegation-20261201/`。`deepseek-01` 和 `deepseek-02` 保存父子会话、工作区与上游评分，`ownership-01-final` 和 `ownership-02` 保存写入归属审计，`personal-01` 保存正式 Web 能力清单。采集和审计各有独立校验清单。
