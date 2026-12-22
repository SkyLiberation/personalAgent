# 工具扩展与主循环解耦

问题编号 `CONVERSATION-TOOL-EXTENSION-001`。本方案面向给 personalAgent 接工具的开发者。业务服务负责完成操作，工具工厂把操作描述给模型并绑定到服务，主循环按本步已声明的操作调度。普通工具已有这条路径。本次优化把 Skill、文件和 MCP 加载器散落在主循环中的专属规则收回各自模块。首片用网页搜索核对普通路径，用 LongDS 的 Skill 加载验证迁移，第二片用邮件搜索与读信验证远端路径。本文记录设计和剩余验收。现行步骤绑定、限流、回执和 MCP 连接由 [ADR 0060](../../adr/0060-tool-binding-and-mcp-source.md) 和[既有实施记录](../completed/tool-binding-and-mcp-runtime.md)拥有。

## 2026-12-13 能力边界与持久事实

在 [ADR 0085](../../adr/0085-runtime-modules.md) 的会话装配上继续。决策见 [ADR 0086](../../adr/0086-capability-records.md)。改前工作树及对照记录保存在 [.tmp/seam-ownership-1213](../../../.tmp/seam-ownership-1213/)。下节固定版本的 Shell、工具声明与步骤绑定仍适用。本轮另核对 [Jobs 服务](../../../evals/agents/deepseek-harness/packages/jobs/jobs/src/index.ts) 和 [作业工具](../../../evals/agents/deepseek-harness/packages/jobs/tool-jobs/src/index.ts)。采用按能力供给声明操作、按执行规格调用提供方、独立管理作业。现有作业只有 Bash 一类执行源，继续用其类型和原有延迟工作标识。

| 问题与可核对依据 | 修改与删除 | 判据 |
| --- | --- | --- |
| R9 用 `rg 'experiment_records|AcceptedBashToolRequest|CommandRecord'` 核对会话记录、预算、压缩和恢复。新增持久工具会迫使多处解释命令状态。 | 每项受理携带自身类型化事实。受理身份、修订和事务归会话，命令、回执、资源及计费投影归各能力。删除实验的并列可写列表和公共命令联合。 | 公共流程不按执行类型分支。恢复、取消、未知、预算、绑定与可见资源语义不变，写入仍在同一修订内。 |
| R10 子任务准入解析 Bash 参数，结果轮准入维护工具名。 | 定义贡献时绑定委派约束和结果读取资格。会话仍检查父任务、预设、租约和本步绑定。主动读取回执和主动推送保持不同。 | 允许与拒绝子会话分别对照请求及文件，后台工作只结清一次。 |
| R11 Bash 同时负责执行、作业控制和生命周期，后端接收整份产品命令。 | 组合根装配独立作业控制和工作者。执行器只读冻结规格，保留部署、沙箱、身份、期限和摘要检查。Skill 只接收脚本输入根。删除服务转发和旧命令入口。 | 对照前后台真实进程、工作区编辑、过期、原回执恢复与未知阻塞。执行提供方不依赖产品命令。 |
| R12 禁用 bwrap 后，两份本地实际首请求仍有 Bash，均受理后返回 sandbox_unavailable。 | 提供方声明可用性。不可用时不披露新执行及脚本入口，保留已受理记录和回执核对。 | 重放工作区和作业配置，首请求无 Bash，强提零受理、零启动。可用配置声明保持。 |

R9 至 R11 按内部重构和内部存储契约变更核对。R12 只修复确定性能力投影，依据为 [两种配置的实际请求和响应](../../../.tmp/seam-ownership-1213/base-unavailable.json)。在 Ubuntu 使用同一批归档附件响应、临时 PostgreSQL、受控 HTTP 与真实沙箱，逐版本各跑一轮下节的 13 种配置、六个恢复窗口、父子授权、后台作业与不可用反事实。核对原始请求、绑定、接手区间、回执及副作用，复查层次、静态检查和引用。额外诊断只证明所经边界，新增付费调用为零。出现非预期请求、重复启动、权限或恢复偏差即停止对应切片并修正。未覆盖的真实实验恢复和混批仍按下文登记。整体复审要求可用性和历史核对相互独立，原请求绑定不能被当前定义替换，未决历史不能依赖已安装策略。

补充验证两个边界。第一，原本可用的本地进程在四个不同阶段中断，恢复前撤去执行器，分别检查未启动零派发、无回执只核对、已结清复用和未知保留。第二，临时材料绑定到独立检索部署，指定不存在的本地 Docker 套接字。经正式受理后观察真实后端失败，前后各一次，检查原命令、失败事实、回执及重开后的绑定。仅作故障诊断，不据此判断实验成功交付或真实模型表现。另以授权子会话强提后台执行，检查共享文件未写入。对运行中的本地后台进程，按同一作业号查询、请求取消并读取终态，不允许以取消受理替代进程终态。

### R9 至 R12 实施记录

2026-12-13。已按 [ADR 0086](../../adr/0086-capability-records.md)替换内部契约。详见[代码地图](../../architecture/code-map.md#受信任模块装配)和[工具说明](../../topics/tools.md)。在本机保存[基线](../../../.tmp/seam-ownership-1213/base/src/personal_agent/)、[结构对照](../../../.tmp/seam-ownership-1213/structure.json)和[运行对照](../../../.tmp/seam-ownership-1213/comparison-final.json)。所有计数相对于本轮起点的工作树。

- [结构检查](../../../.tmp/seam-ownership-1213/structure.py)对九个通用会话文件搜索四类受理记录、原命令联合与实验记录等指定符号，命中行由 33 降至 0。原生执行、输入和持久进程三个模块引用产品命令的行数由 22 降至 0。Bash 服务移除五个作业控制与启停方法。生产和评测 Python 共涉及 57 个文件，新增 14 个、删除 1 个，净增 304 行。增加的代码用于独立契约、能力投影和执行快照完整性检查。新增持久类型仍须修改解码联合，新增普通工具无需增加持久类型。
- [请求与行为对照](../../../.tmp/seam-ownership-1213/check_results.py)使用本地 Ubuntu、临时 PostgreSQL、归档响应及受控 HTTP。四次附件请求逐字节一致。13 组配置的首请求、共 29 次工具声明和 5 项受理身份核对通过。初轮后台配置先注册作业工具，导致声明顺序变化。已恢复原注册顺序并复核。六个窗口覆盖草稿恢复、过期、绑定变化、缺回执、已结清和未知。两种子预设、后台输出、目标开关、两个 Web 启动器与本地 MCP 另行核对。
- [撤去执行器](../../../.tmp/seam-ownership-1213/verified-loss-recovery.json)后，已结清零调用，缺回执和未知各按原规格核对一次，未知仍阻止切换，未启动没有派发。两种[启动时不可用配置](../../../.tmp/seam-ownership-1213/verified-unavailable.json)无 Bash 声明，强提均零受理。独立作业控制可读取历史任务。[取消过程](../../../.tmp/seam-ownership-1213/final-cancel.trace)记录同一作业从运行、请求停止到最终取消。授权子会话强提后台执行在参数校验时已拒绝，共享文件未写入，此例没有到达网关。
- [实验故障诊断](../../../.tmp/seam-ownership-1213/final-experiment.trace)在原、现版本各受理一次开发实验，实际产生后端失败，重开均能读取原命令、执行失败与失败回执。诊断端点随后按请求上限停止响应，未完成实验交付。评测证据读取器解析了五份当前轨迹。未覆盖成功的完整实验、实验中断后继续运行、旧版存档读取或真实模型混批。未执行公开数据集 Product E2E，不能据此推断质量或性能提升。

## 2026-12-12 工具装配与持久受理

本轮是内部重构。基点为 `d53aa7d66b3e` 的实际工作树，含会话事件、父子预设和主循环调整。[源码快照](../../../.tmp/capability-seams-20261212/base/src/personal_agent/)按文件保留改前身份。前六节的早期方案、验证及尚缺原件沿用原日期。跨模块决定见 [ADR 0083](../../adr/0083-tool-contributions.md)。

| 需求与约束 | 变更和删除 | 保持行为的判据 |
| --- | --- | --- |
| R6 工具接入只声明一次。当前两处会话分别构造持久策略，通用准入再按四种参数选请求。 | 组合根同时登记定义、可选步骤行为与持久策略。父子会话从相同来源按原权限装配。具体策略在原事务中冻结请求。删除通用类型分流和重复策略名单。 | `rg` 检查通用准入中四个具体请求类型降到零。对同一请求核对原决定、作用域、绑定、摘要、接手区间与回执。旧绑定不能执行替换工具。 |
| R7 Bash 声明和工作区生命周期各有唯一责任。原持久策略从 Schema 反推后台参数，组合根解释作业记录。 | Bash 消费方生成参数和沙箱指引。工作区沿用执行锁，委托 Bash 检查未决执行和退出。删除组合根的记录检查与参数反查。 | 同配置前后台声明保持。未启动过期零派发，结清复用回执，缺回执只核对原命令。未知执行不能放行关闭。 |
| R8 Web 可替换。应用内直接构造两种读取和三种搜索实现。 | 读取与搜索分别显式注入。网络、供应商响应解析归 Infra。删除运行时可变提供方列表、旧导出和抓取对 FastAPI 异常的依赖。 | 两种搜索装配的声明、策略相同，关闭搜索仍有读取。沿用现有错误分类、空结果和正文提取语义。 |

对照 [DeepSeek Harness 设计](../../../evals/agents/deepseek-harness/.agents/notes/implemented/architecture/2026-06-13-capability-seams.md) 的 `da0d9842537f4ce472691d53ad9467eaa5a0b0a8`。从 [基础组合](../../../evals/agents/deepseek-harness/packages/bundle/base/cordis.patch.yml) 跟踪 [Shell 契约](../../../evals/agents/deepseek-harness/packages/shell/shell/src/index.ts)、[沙箱执行器](../../../evals/agents/deepseek-harness/packages/shell/bash-sandbox/src/index.ts) 和 [工具注册](../../../evals/agents/deepseek-harness/packages/shell/tool-bash/src/index.ts)。工具按 Jobs 可用性构造参数，原步骤按 [定义身份](../../../evals/agents/deepseek-harness/packages/core/tools/src/step.ts) 检查。采用共同装配、独立实现和本步绑定。沿用本工程明确授权及持久回执，前台超时不改为后台。参考 [Web 选择逻辑](../../../evals/agents/deepseek-harness/packages/web/web/src/index.ts)，本工程固定部署每项只选择一个实现，无需热注册。

**验收与复审。** 在 `.tmp/capability-seams-20261212` 保存对照。按 [两轮附件轨迹](../../../.tmp/event-domains-20261212/host.py) 的四次真实响应重放一次，核对全量请求、调用配对、计量和结果。使用临时数据库和本机 HTTP 端点对照 Web 两种搜索与禁用、Bash 受理及恢复、工作区编辑和 Artifact 写入。每配置每版本一次，故障窗口独立计数。沿用第 6 节封存原件的证据边界，额外受控输入只作工程诊断。模型和真实供应商新增请求预算均为零。核对依赖、静态检查和引用。若发生权限、执行次数、原始请求或恢复差异，停止相应切片并查明原因，不能以新旧入口并行处理。既有实验恢复与混批原件缺口单列。

文件读取定义和历史权限校验一起登记。校验依赖当前会话，在会话创建时绑定。补充内置 Skill 加载、正文 404 及同名不同定义的隔离对照。后者用另一套提示词重开未派发的请求，只检查工具绑定失配时能否阻止派发。父子共用定义后，用本地委派入口对照允许和未允许 Bash 的两个子会话预设，按子请求与共享目录的实际结果核对。后台配置另派发一次真实本地作业，按返回的作业号取回输出，核对内部通知与模型结果的可见性。

整体复审发现两个约束。已受理操作即使本步不可见仍须核对原有执行，不能靠当前可见工具判断历史未决状态。工作区读写共用一个步骤处理者，只有编辑需要持久受理。按操作组关联可选策略并保留独立的历史事实判定，以免引入双写或重复注册。身份、预设、权限、审计、模型选择和最终交付不变。没有独立生产消费者需要新增进程框架。仅替换内部路径，不迁移历史数据。

### 2026-12-13 实施与验证

R6 至 R8 已完成本轮内部重构对照。签收范围限于下表。本文早期检索实验和混批的原件缺口仍保留，未使用本轮受控输入替补。

| 边界 | 改前和改后各运行一次的结果 |
| --- | --- |
| 历史会话输入 | 经正式 `AgentRuntime`、临时 PostgreSQL 和本机 HTTP 服务回放两轮附件任务。4 份出站请求逐字节相同，调用顺序、计量、修订及答复相同。两个金额分别为 240 和 360。 |
| 装配与受理 | 13 组隔离场景共 29 份模型请求的工具声明一致。内置 Skill 加载成功。5 个持久请求的作用域、操作绑定、参数摘要一致，逐条核对各自的决定来源、接手区间和回执。任务盘由 Bash 写入，读取后编辑一次，再由 Bash 回读新值并关闭工作区。 |
| Web | AnySearch、Tavily 和 SerpAPI 各向本机服务发送 1 次搜索，声明相同。禁用搜索时仍有读取，旧调用按原 ID 拒绝，搜索实收为零。空结果成功，搜索 403 属于权限错误。内置 HTML 与 Firecrawl 分别返回预期正文，正文 404 保持不可恢复错误。 |
| 预设和后台作业 | 两组子会话均经父会话启动并等候结果。允许 Bash 时子会话在共享目录写出校验值，只允许读取时同一调用被拒绝且未生成文件。前台配置没有后台字段和作业工具。后台配置实跑 1 个作业，按作业号取回成功回执和输出文件引用，内部通知未进入工具正文。 |
| 6 个恢复窗口 | 在正式执行经过对应位置时复制隔离目录，以新 Runtime 重开。未启动已过期、同名定义改变两组均拒绝且派发为零。已结清复用回执，缺回执只核对原命令一次。退出未知时拒绝沙箱切换，核对一次后仍为未知。草稿已写未记回执时找回原件，写入总共 1 次。 |

[逐项对照](../../../.tmp/capability-seams-20261212/comparison.json) · [源码变动与依赖检查](../../../.tmp/capability-seams-20261212/audit.json) · [回放入口](../../../.tmp/capability-seams-20261212/launch.sh)

**成本与约束。** 对改前工作树，45 个 Python 文件有变化，新增 18 个、删除 5 个，共净增 153 行。通用受理、持久策略索引及会话工具三个文件合计由 707 行降至 384 行。通用受理直接依赖的具体请求类型从 4 个降至 0 个。代价是定位具体策略和供应商多一次模块跳转。组合根不再查看作业候选，持久策略不再探测模型参数。应用抓取包移除对网络请求、HTML 解析及 FastAPI 的直接依赖。12 个顶层包的 28 条直接依赖边未变，原包间门禁保持。

**复核方式。** 在仓库根以 `wsl -d Ubuntu -- bash .tmp/capability-seams-20261212/launch.sh host target` 运行目标组。脚本参数依次可选 `host`、`scenarios`、`recovery`、`child`、`background` 以及 `base`、`target`。用仓库虚拟环境执行该目录的 `compare.py` 和 `audit.py`。运行期间修正了回放服务的 SSE 分隔和模拟端点容量，委派对照为每个预设独立分配数据库和足够的共享额度。模型与供应商响应来自本机，未新增真实模型请求。诊断证明装配和执行边界，不作产品评分或发布依据。

`scripts/check_layers.py`、`scripts/check_dev_spec.py`、`ruff check --select F401,F811,F821 src scripts`、`compileall -q src scripts` 和本轮路径的 `git diff --check` 通过。新增和修改的本地链接与锚点可达。所涉文档原有 41 处本机历史归档链接缺文件，全仓差异检查另报 `evals/CooperBench/README.md` 末尾空行。保留这些既有记录与工作树改动。

## 1. 哪些变化需要动主循环

接一个已有传输的普通 MCP 查询，只需开放部署映射。普通本地工具也有可用的默认路径。例如 `web_search` 在工具工厂声明输入与治理，在组合根注册，Conversation 通过工具 Port 调用。工程约束出现在另一类变化上。以 `load_skill` 为例，修改一次 Skill 加载语义，需要同时找到目录藏在哪里、什么时候把说明发给模型、批内是否去重、脚本何时发布。这些职责曾分布在同一个主循环类的四个不同方法。[组合根](../../../src/personal_agent/orchestration/runtime.py) · [会话主循环](../../../src/personal_agent/application/conversation/turn_loop.py) · [Skill 实施记录](../completed/skill-loading-refactor.md)

基线为 2026-12-01 的工作树，包含应用内知识管理退役改动。Git 基点为 `d17db563c55e`，实际读取的 `service.py` SHA-256 为 `dff3d3486ffeaa3ee5d6a80cf818022d7c6b5df3ad1014dadfba8b4ab899d103`。以下指标计数直接提及某个标识的不同方法，含方法内闭包，各行有重叠。它衡量开发者要查找的范围；质量、延迟和用量由独立证据说明。

| 标识 | 当前方法数 | 代表性职责 |
| --- | ---: | --- |
| `LOAD_SKILL_CAPABILITY` | 4 | 请求提示、能力筛选、批内去重例外、执行后脚本发布 |
| `FILE_READ_CAPABILITIES` | 3 | 历史原件识别、资源准入、读取回执 |
| `MCP_LOAD_BRANCH` | 2 | 加载资格复核、产生选择回执 |
| `WORKSPACE_CHANGES` | 4 | 曝光、待确认返回、预算、交付证据 |
| `bash`、`retrieval_experiment`、`write_artifact` 字符串 | 8、4、2 | 执行许可、已接受请求、期限、恢复和回执 |

从仓库根在 PowerShell 执行下列只读命令可复现。实施后还要审读调用方，计数不能靠改名或把条件集中搬进另一个文件降到零。

```powershell
@'
import ast
from pathlib import Path

source = Path("src/personal_agent/application/conversation/service.py")
tree = ast.parse(source.read_text(encoding="utf-8"))
service = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ConversationService")
keys = ("LOAD_SKILL_CAPABILITY", "FILE_READ_CAPABILITIES", "MCP_LOAD_BRANCH",
        "WORKSPACE_CHANGES", "bash", "retrieval_experiment", "write_artifact")
for key in keys:
    methods = [f.name for f in service.body if isinstance(f, ast.FunctionDef) and any(
        (isinstance(n, ast.Name) and n.id == key) or (isinstance(n, ast.Constant) and n.value == key)
        for n in ast.walk(f))]
    print(key, len(methods), *methods)
'@ | .\.venv\Scripts\python.exe -
```

## 2. 从 DeepSeek Harness 采用什么

对照本地提交 `841f76d3c51966375ebed9b25512ebce4ac02079` 的原生工具路径。

| DeepSeek Harness 的实现 | personalAgent 的采用决定 |
| --- | --- |
| 调度工具插件用 `ctx.inject(['schedule'], registerScheduleTools)` 取得宿主调度服务。以 `schedule_list` 为例，工具声明分页参数、只读并发、结果和执行函数，执行函数把请求交给 `ctx.schedule.list`。公用管线取本步捕获的定义，调用 `tool.execute(exec.arguments, exec)`。[调度工具插件](../../../evals/agents/deepseek-harness/packages/schedule/tool-schedule/src/index.ts) · [执行管线](../../../evals/agents/deepseek-harness/packages/core/tools/src/pipeline.ts) | 采用“装配时绑定服务，调用时执行定义”。Python 组合根显式把服务传给工具工厂。服务实现、模型接口和通用调度可以独立修改。沿用现有注册表和 Gateway。 |
| 文件插件用 `defineTool` 一起贡献参数、并发判断、执行和输出。普通说明放在工具及参数描述里。已有工具若需要动态指引，注册工具时一并注册，隐藏或撤下原定义时指引随之退出。[read.ts](../../../evals/agents/deepseek-harness/packages/fs/tool-fs/src/read.ts) · [作者契约](../../../evals/agents/deepseek-harness/packages/core/tools/src/contracts.ts) · [注册与指引](../../../evals/agents/deepseek-harness/packages/core/tools/src/index.ts) | 普通工具复用现有 `ToolDefinition` 与 `ToolResultContract`。Skill、MCP 从同一次步骤装配提供现有目录和加载操作。工具作者只在有真实消费点时增加专属行为。 |
| `ToolStep.capture` 固定当步声明。请求组装与执行读取同一份定义，当前注册表已换对象时，旧步骤不能按名字调用替代品。[step.ts](../../../evals/agents/deepseek-harness/packages/core/tools/src/step.ts) · [执行入口](../../../evals/agents/deepseek-harness/packages/core/tools/src/index.ts) | 复用已封存的 `ModelActionDefinition`、`ModelToolBranch`、`ToolBindingIdentity`。同进程按已绑定分支执行；重启按原步骤记录和当前授权判定能否恢复。Python 回调只活在进程内。 |
| 批处理管线统一处理顺序、并发和独占屏障。MCP 客户端把发现的远端操作包装成可注册定义，执行函数调用 `client.callTool`。目录和加载器由 MCP 插件提供。[batch.ts](../../../evals/agents/deepseek-harness/packages/core/tools/src/batch.ts) · [MCP 工具适配](../../../evals/agents/deepseek-harness/packages/mcp/mcp-client/src/tools.ts) · [加载器](../../../evals/agents/deepseek-harness/packages/mcp/mcp-client/src/tool-loading.ts) | 沿用 `MCPToolSource` 与 `build_mcp_tool` 生成绑定，远端操作与本地工具走同一个 Gateway。连接、远端名称和传输错误由来源处理。迁移范围是会话里的加载资格与选择回执。保留本工程现有批次屏障、任务作用域和按契约摘要重建选择的语义。 |

## 3. 目标架构与调用契约

沿用[当前架构](../../architecture/README.md)的 Application Port 与组合根。两个工具入口在装配时绑定各自的执行者。每次模型决策从已授权定义生成步骤视图。图中展开网页搜索和邮件查询，二者共用步骤绑定、Gateway 和配对回执。

```mermaid
flowchart TD
    W["网页工具工厂绑定搜索服务"] --> R["ToolExecutor 提供工具定义"]
    M["MCP 来源绑定已映射的远端操作"] --> R
    R --> S["本步获准动作与原绑定"]
    S --> L["模型选择操作与参数"]
    L --> A["主循环按原步骤准入并调度"]
    S --> A
    A --> G["Gateway 核对绑定与当前策略"]
    G -->|网页搜索定义| P["WebSearchProvider.search"]
    G -->|邮件工具定义| E["MCP 来源调用远端操作"]
    G -->|策略拒绝| J["按原调用 ID 返回结果"]
    P --> J
    E --> J
```

**R1 普通工具保持短路径。** 会话通过 [InteractionToolPort](../../../src/personal_agent/application/conversation/ports.py) 取得获准定义。模型提交工具名和参数后，本地按原步骤解码、检查和调度。Gateway 交给已绑定的 `definition.execute(arguments, context)`。图中两条成功路径表示不同定义各自绑定的函数，Gateway 只调用这一个接口。正常无故障时一次派发、一次配对返回。可重试错误沿用各工具已有的策略。[注册表](../../../src/personal_agent/governance/registry.py) · [Gateway](../../../src/personal_agent/governance/gateway.py)

以用户要求“查找某个项目的官方发布说明”为例。模型若选择网页搜索，只需要提交搜索词和条数。后续开发改在哪里，取决于需求改变哪份契约。

| 开发需求 | 修改位置与交接 | 如何判断改动收在了正确位置 |
| --- | --- | --- |
| 切换已有搜索供应商 | [组合根](../../../src/personal_agent/orchestration/web.py) 在搜索可用时选择实现，注入 `build_web_search_tool`。[提供方](../../../src/personal_agent/infra/web/)各自把远端响应转为 `WebSearchResult`，通过[应用端口](../../../src/personal_agent/application/capture/ports.py)交给工具。 | 切到另一个已配置且可用的实现，只改变配置。模型仍看到 `tool_web_search` 和相同参数，工具体照常调用 `provider.search(query, limit=limit)`。供应商返回的数据可以不同。 |
| 调整搜索结果的呈现 | `WEB_SEARCH_RESULT` 拥有输出校验和渲染。搜索工具把结果及来源交给现有返回路径。[网页搜索工厂](../../../src/personal_agent/tools/web_search.py) | 用同一份已取得的搜索结果重新渲染，能改变展示，新增搜索请求数为零。若新增模型可见业务字段，另按接口变更验收。 |
| 在已有邮件 MCP 连接上开放读信 | 前提是服务端已提供读信且部署允许。为该操作配置映射，由 `MCPToolSource` 发现，`build_mcp_tool` 生成含原绑定的执行定义。搜索和读信分别授权。[来源](../../../src/personal_agent/plugins/mcp/client/source.py) · [工具适配](../../../src/personal_agent/plugins/mcp/client/tools.py) | 无需写邮件专用 Python 工具或在 Loop 增加名称分支。按需模式先提交加载回执，后一步才可调用。已撤销的搜索不能抵达远端，仍获准的读信可独立曝光。 |

当能力还需要改变当步说明或批次处理方式时，开发者才需要实现 R2。例如加载 Skill 后要交付脚本引用，这部分行为由 Skill 模块随加载操作提供。

**R2 专属行为随操作装配。** 在 `application/conversation` 放置步骤装配入口，建议命名为 `tool_step.py`。由组合根注入具名的会话能力实现；`tools/` 只实现工具适配，[Kernel 定义](../../../src/personal_agent/kernel/contracts/tool.py)只拥有可共享的契约。Conversation 的模型声明、动态指引和解码都消费同一次装配结果。注册表仍独占可执行定义。步骤索引只引用原绑定，随本步销毁。以下签名描述目标接口，类型名为候选。

| 接口 | 输入与返回值 | 约束 |
| --- | --- | --- |
| `capture(context) → ToolStep` | 用现有入口、主体、任务、Goal、工作区及经策略筛选的定义，产出有序动作、已启用分支和带版本的指引。 | 默认投影覆盖普通工具。能力实现只收窄可见范围；Skill 目录、MCP 短目录须跟随最终可见动作。动作重名、分支所有者不唯一，在装配或当步生成时明确拒绝。 |
| `step.bind(invocation) → BoundToolCall 或 DecisionFeedback` | 按封存的模型动作和原始参数唯一选择已声明的 `ModelToolBranch.variant`，编译成 `ToolCallProposal`，保留该分支的实际绑定和处理方式。 | 模型不能填写后端、主体或处理器名。文件门面拥有路径分支编译，通用解码器保留协议、ID 和混批检查。拒绝沿原 ID 返回，禁止试另一个后端。 |
| `bound` 的执行方式 | 普通分支由已有 Port 执行。专属分支只取得该业务需要的窄接口；业务结果交回现有 `ActionObservation`、`DecisionFeedback` 或已登记的待确认对象。 | 分支和执行方式在同次装配中配对，默认路径无自定义回调。已声明的专属处理器缺失时关闭该动作。专属处理器不能跳过额度、获得裸 MCP 客户端或提交最终答复。 |

### 开发者如何接入一项能力

| 接入动作 | 开发者实际需要提供什么 | 公共管线怎样处理 |
| --- | --- | --- |
| 接一个和 `web_search` 同类的只读查询 | 在现有工厂定义名称、参数、治理属性、执行与返回值，在组合根注册。会话侧新增专属方法数为 0。 | 本步从获准定义自动生成模型声明。正常无故障时，一次工具调用对应一次物理派发、一份原 ID 的结果、零项确认和零条持久命令。 |
| 接入现有的 `load_skill` | Skill 模块拿当前可见目录生成原目录提示，给本分支声明“同批相同参数仍分别处理”，提供加载结果处理函数。组合根装配这一份实现。 | 在构建模型请求时一次取齐声明和指引。额度与分组沿原入口执行，实际加载由 Gateway 派发，Skill 实现校验返回名称与来源并发布脚本，主循环统一提交结果。重复调用沿用原提示和回执。 |
| 给现有文件工具接入同类只读来源 | 文件能力贡献一个来源，声明其可用条件、合法路径根、已有目标绑定以及参数编译函数，在文件模块装配一次。具体资源权限仍由来源执行端判断。 | 用同一批来源生成工具参数、选择调用分支并判定批内调度方式。详见本节的文件来源契约。 |
| 给已接入的 MCP 服务开放另一个查询 | 服务端提供 Schema 与执行，部署映射决定允许的操作、风险及曝光方式。来源适配器沿现有机制生成工具定义。 | 直接曝光和按需加载共用同一物理绑定。已提交的加载回执只影响后续步骤的曝光，调用时仍经过原 Gateway。 |

**R5 工具作者只维护属于本能力的变化。** 组合根在构造已有执行定义时同时装配必要的会话行为。普通声明沿默认路径进入会话。像 Skill 和 MCP 目录这样的动态说明，由会话能力根据最终可见的动作投影，和对应操作一起出现或隐藏。按原版本和位置组装提示。接一个普通工具不要求实现一串空回调。验证和渲染延续现有 `ToolResultContract`，实际脚本发布、外部写入和最终业务回执由各自执行端持有，渲染可重做。[现有普通工具](../../../src/personal_agent/tools/web_search.py) · [结果契约](../../../src/personal_agent/kernel/contracts/tool_result.py)

以实际发给模型的请求为界，只封存一份步骤视图。若历史准备阶段刷新了输入，就用刷新后的授权与目录重新投影，再封存。具名能力从组合根拿到自己的窄 Port，在属于自己的声明上附带处理方式，默认分支直接持有原工具绑定。MCP 加载器这类本地合成动作只从已授权的来源目录派生。发出请求后才出现的新工具，在下一步曝光。

### 一次调用中哪些事实冻结，哪些事实重新核对

| 要回答的问题 | 权威来源与使用时机 | 示例 |
| --- | --- | --- |
| 本步向模型提供了哪种操作，参数是什么含义 | 从原模型请求记录恢复 `ModelActionDefinition` 及其分支。模型只交回调用名和参数，运行时取出该步已配对的绑定。 | 请求发出后才开放工作区，旧步骤调用 `/tmp/结果.txt` 时仍按原调用 ID 拒绝。下一步可重新声明它。 |
| 现在能否对这个对象执行这个操作 | Gateway 按原绑定执行当前工具策略。资源执行端依据当前主体、任务与资源的权威事实核对目标。展示材料和执行读取复用同一套授权来源，执行端读取当前结果。 | 声明了附件读取，但具体引用已失去授权，拒绝该引用。其他仍获授权的附件继续可读。跨主体、撤权、同名换契约分别验收。 |
| 已经做过的写操作产生了什么结果 | 有持久命令时按原命令摘要找业务回执，已派发且终态未知时按原恢复协议处理。 | 写入已经完成、随后渲染失败，重启后复用执行回执，物理写入总数保持 1。 |

同进程派发须与原步骤绑定匹配。跨进程先处理已登记的业务命令，否则才按原请求及调用 ID 重建进程内处理方式。MCP 运行中刷新按原来源和代际检查，进程重建沿现有 `accepts_recorded` 对同一稳定契约的规则，并重新授权。定义变化或缺少原处理方式时不得凭同名替换。MCP 来源继续在实际派发处持锁核对并登记在途调用。以上均可在原一次模型工具调用内完成。[注册表](../../../src/personal_agent/governance/registry.py) · [绑定契约](../../../src/personal_agent/kernel/contracts/tool.py) · [MCP 派发边界](../../../src/personal_agent/plugins/mcp/client/source.py) · [MCP 回放](../../../.tmp/tool-contract-m2/report.json)

**R3 共用规则留在最窄的现有责任边界。** Loop 拥有模型决策、重复 ID、批次与额度、等待和下一步；Gateway 拥有逐次策略、限流、期限、允许的重试与审计。普通附件读取在准入后直接调用。跨确认、持久执行或不可安全重复的业务才登记确切请求。回执的通用配对与有界呈现继续复用 [tool_results.py](../../../src/personal_agent/application/conversation/tool_results.py)。实际业务写入先由 owner 留存事实，再渲染给模型。渲染、断线重连和重启都无权重发已登记且结果未知的写。

### 具体能力放在哪里

| 能力 | 由能力自己提供 | 主循环消费什么 |
| --- | --- | --- |
| 普通本地或 MCP 查询 | 现有参数、治理属性、执行和结果契约。 | 用统一路径，输入额度一次，按原 ID 返回。 |
| `load_skill` | [Skill 模块](../../../src/personal_agent/application/conversation/skills.py)根据当前目录贡献说明和版本，声明本步重复加载的既有语义，校验返回名称与来源，按原授权准备脚本并产生可提交引用。实际加载经 Gateway，脚本发布在执行阶段。 | 最终可见工具所带的指引、该分支的去重声明和配对结果。脚本失败的反馈及已写文件的准入边界保持现状。 |
| `tool_read_file`、`tool_edit` | 文件模块根据本步获准来源，按操作各生成一份模型声明，同一份定义负责解释模型返回的路径。文件地址与物理执行的分工见下一节。 | 按已选分支的并发属性调度，混批中仅现行安全读取允许逐项解码。 |
| MCP 按需加载 | [加载模块](../../../src/personal_agent/plugins/mcp/client/loading.py)从来源目录及已提交任务回执贡献加载器，本地核对整组选择，产生 `MCPLoadReceipt`。普通远端调用仍由来源适配器经 Gateway 执行。 | 提交加载回执后下一步才可见；同批未声明调用、撤权、同名改契约均不产生远端业务调用。 |
| 工作区变更 | [WorkspaceChangeService](../../../src/personal_agent/application/conversation/workspace_changes.py)贡献可见条件和准备动作，要求独占提交，按原命令摘要登记确认。已确认派发仍通过工作区 Port 和受治理 Gateway。 | 收到已登记的待确认对象后，沿已有 Web 等待与续跑入口返回。批准前零写入；重复确认返还同一业务事实。 |
| Bash、写 Artifact、检索实验 | 在各自用例附近绑定原有类型化请求、前置许可、期限、命令及回执恢复。[现有准入](../../../src/personal_agent/application/conversation/tool_admission.py)继续拥有合法登记入口。Bash 需要的 Goal 审阅仍在原批次位置进行，可合并同批审阅。 | 只对已分配额度且即将实际派发的组做必要登记；若前组超时未结清，后组不登记也不派发。原 Artifact 写回执继续先于展示持久化。 |

### 文件读取如何借鉴 DeepSeek Harness

**R4 文件地址的解释由文件模块拥有。** 用户既能单独读附件，也能比较附件与任务工作区产物。DeepSeek 在发模型请求前把附件引用映射到当前执行环境能读的路径，映射失败时只说明这份已上传附件的可达性。`read` 统一依赖 `ctx.fs`，通过它解析路径、读取内容。本工程采用这两处职责划分。这里的“当前环境”指本步文件工具可访问的范围，覆盖 Artifact 服务及已授权的任务工作区。已有正式 Web 样本在没有 Bash 工具时从两份附件正确读出验证码，因此保留独立的 Artifact 读取路径。[DeepSeek 附件路径映射](../../../evals/agents/deepseek-harness/packages/llm/llm/src/index.ts) · [无可读地址时的提示](../../../evals/agents/deepseek-harness/packages/llm/llm/src/content.ts) · [文件工具的服务依赖](../../../evals/agents/deepseek-harness/packages/fs/tool-fs/src/read-target.ts) · [无 Bash 的附件样本](../../../.tmp/knowledge-retirement-verification/report.json)

**开发者在一处定义每种来源的地址和读取方式。** 在 `application/conversation` 的文件模块收拢现有的路径声明和分支编译，由组合根装配到步骤工具视图。每步从同一组已授权分支生成 `tool_read_file` 的参数范围和材料指引。模型返回后，由原步骤的文件定义把调用绑定到既有 Tool Port。路径解析只产生类型化调用，实际 I/O 留在已有执行端。本切片需要的接口限于两件事。

| 调用时机 | 文件模块回答什么 | 执行边界 |
| --- | --- | --- |
| 发请求前，准备已可见的材料 | 对当前工具可读的文本附件，用 `artifact_file_path(ref)` 生成地址，保留原文件名。工具外置结果沿用 `tool-output/...`。任务工作区可用时，才在读取声明中加入 `/tmp/...`。 | 引用可见性先于路径生成。已可见材料的读取方式按当步可用操作表达。若所有合法读取方式都不可用，只说明材料状态。不可见材料连名称也不披露。 |
| 收到 `tool_read_file(file_path, ...)` | 对 `artifacts/...` 和 `tool-output/...`，用现有 `resolve_artifact_file` 将地址精确匹配到允许的 `ResourceRef`。对 `/tmp/...`，绑定本步的 `workspace_read`，沿用 `workspace_read_command`。 | 分支决定原有授权、并发与回执。Artifact 执行前复核主体与资源，工作区分支经受治理的 Bash 路径执行。未知地址、未声明来源或撤权均按原调用 ID 拒绝，不改试同名文件。 |

例如“对比我上传的验收单和你刚生成的结果文件”。模型持 `artifacts/art_…` 和 `/tmp/结果.txt` 分别调用 `tool_read_file`。附件由 Artifact 读取，任务盘文件由工作区文件能力读取。Bash 可以停用，两份已授权文件仍可读。用 Python 处理附件时，Bash 通过当前输入清单另行只读挂载。[资源路径与匹配](../../../src/personal_agent/application/artifacts/models.py) · [Bash 输入映射](../../../src/personal_agent/application/conversation/resource_projection.py) · [工作区读取](../../../src/personal_agent/application/conversation/workspace_file_tools.py)

#### 文件来源的作者契约

现版 `ModelToolBranch.variant` 在公共模型中枚举了 `direct` 和五个文件分支。文件声明在 `model_actions.py` 拼装路径，正常解码在 `bind_tool_call` 选择分支，局部解码另调 `wants_workspace_file` 排除工作区。历史 Goal 审阅优先使用已接受的 Bash 参数，没有已接受请求时会走 `decode_bash_call`。仅迁移正常解码，新增来源仍需维护公共枚举，混批和历史解释也可能与正常路径不同。[公共分支模型](../../../src/personal_agent/capabilities/contracts/model.py) · [声明与混批解码](../../../src/personal_agent/application/conversation/model_actions.py) · [分支编译](../../../src/personal_agent/application/conversation/tool_requests.py) · 历史消费者（旧版 `src/personal_agent/application/conversation/goal_compliance_history.py`）

**目标接口。** `FileReadSource` 是候选的文件模块内类型。文件模块在构建本步工具时，只从已开放的物理目标组装来源。下面用现有工作区分支说明作者实际填写的内容。省略了适配函数的具体类型标注。这个对象留在进程内。

```python
workspace_source = FileReadSource(
    key=WORKSPACE_READ_V1,
    roots=(BASH_TEMP_DIR + "/",),
    target=authorized_bash,
    compile_read=compile_workspace_read,
)
```

其中 `key` 是由文件模块定义的、带契约版本的类型化分支标识，`authorized_bash` 是本步经过筛选的工具目标，`compile_workspace_read` 使用现有 `ReadFileArguments` 和 `workspace_read_command`。Artifact 来源同样声明 `artifacts/`、`tool-output/` 两个根并引用已有读取目标。根只能匹配完整路径段，同一动作的来源对同一路径有重叠时拒绝装配。模型可见的路径范围从这些根生成，绑定也只在该步声明的根中匹配。材料的可见性和确切 `ResourceRef` 仍由资源模块核对。查找来源与编译请求均不读取文件。

公共 `ModelToolBranch` 保留物理 `ToolBindingIdentity` 和调度属性，把列举具体来源的 `variant` 改为受格式约束的类型化分支键，由对应操作校验已装配的合法值。直接工具沿用一个默认键。文件操作在现有原请求记录中封存分支键、当步路径根映射与物理绑定，实时凭据及 Python 函数只由当前进程持有。跨进程恢复必须找到契约版本匹配的来源。解释相同参数的语义变化须改变分支版本，即使对模型的 JSON Schema 相同。来源键描述“怎样把这次模型调用编译成后端请求”，不能替代物理绑定，也不能授权具体文件。内部协议在该切片一次替换，沿用原版本回放旧轨迹，不迁移旧数据。

| 消费者 | 统一后的决定 |
| --- | --- |
| 完整解码、单项错误与批内调度 | 共享原操作的来源选择，按所选物理分支取得只读、重试与调度属性。仅在已有错误的批次中判断能否留下合法调用：原协议允许的独立读取可以部分成功，含写、工作区独占分支或无法证明可独立处理时，维持原整批拒绝条件。无错误批次仍按原分组与独占屏障执行。 |
| 历史展示与重新执行 | 有已接受参数或终态回执时优先读原记录。确实要重建参数时使用原步骤、调用 ID 和同版本编译器。历史展示不派发。准备重新执行时另做当前授权，缺原契约时停止，不尝试同名实现。 |
| 后续开发 | 先用现有 Artifact 和工作区两种来源落地。假设将来接企业网盘，且该部署已有网盘端口和授权机制，作者只新增来源、执行适配及装配。公共分支类型、主循环、通用解码器无需增加网盘名称。只读来源不会随之获得编辑入口。 |

验收复用下表第二片，另核对两个反事实。其一，移除 Bash 后，原附件样本仍能逐项回答并指明来源，对工作区路径的请求产生零次 Bash 派发。其二，读同名附件和临时文件时，在一侧失去授权后不能返回另一侧内容。两种来源同时可读时，各自的回执须匹配路径、内容与原调用 ID。比较同一封存调用序列，文件绑定新增模型请求数为零。读取提示属于模型可见内容，当前附件渲染主要按媒体类型生成地址，若需要改变“可见但无可读路径”时的提示，先取得该状态的实际模型输入，并按模型可见变更独立回放。普通路径按原 SDK 请求等价验收。[现有附件渲染](../../../src/personal_agent/application/conversation/interaction_projection.py) · [附件正式结果](../../../.tmp/tool-contract-files-target/report.json) · [分支与拒绝回放](../../../.tmp/tool-contract-registry-20261130/t1-t3-target.json)

## 4. 切换顺序、删除项与验收

每个切片一次替换该职责的全部生产者和消费者。测试目标数据使用独立目录；原版轨迹以原版本解释，用真实阶段输入比较用户可见行为。内部协议可随切片更新，不设计旧数据转换、双写或新旧路由开关。Web、CLI、飞书沿同一组合根；普通直调和 workflow 入口继续遵守各自的曝光限制。

本轮以 `4aab7722c20c` 为代码基线，使用本地同版本 DeepSeek Harness 中的步骤捕获、执行函数绑定和按需加载作实现对照。三个切片共用一份封存的步骤声明。文件来源版本与路径根随声明记录，运行中使用与该声明配对的能力；已接受的持久请求继续由 Journal 持有。启动实现前沿下表锁定用例和反事实，已有原始文件缺失时记录实际可回放范围。

附件没有可用读取操作的例外使用同一 Web 附件任务、仅开启会话控制的配置。基线原请求 `05b9277315004c99b9926d5badfd1800` 没有文件读取或 Bash，却仍标出两个 `file_path`。在这条路径上改为沿用文件名与大小模板。验收要求可见附件保留两份元数据、请求没有无效读取地址、物理读取为零，用户答复不得声称已取得验证码。正常可读附件继续比较原请求形状和用户结果。

`files_and_artifacts` 仍是文件门面的部署开关。开启门面后，Artifact 读取目标和任务 Bash 分别决定各自的分支。用现有工作区真实阶段输入移除 Artifact 目标，核对工作区读取仍可独立编译，并且不能读取附件路径。关闭文件组后仅存 Bash 的显式操作。

| 切片 | 迁移与删除 | 通过判据 |
| --- | --- | --- |
| **一：普通路径和 Skill**（R1、R2） | 以 `web_search` 的现有装配为普通路径对照。迁移 Skill 的目录、去重例外、结果与脚本处理，从 `_build_decision_request`、`_effective_capabilities`、`_execute_actions`、`_execute_one` 删除具名判断。 | 上述 AST 计数对 Skill 为 4 → 0。两份 LongDS 加载前后输入重建出的 SDK 工具顺序、Schema、目录位置和内容、回执角色及 ID 与基线一致。复用脚本引用、内联、外置和脚本失败的原判据。相同封存决策序列新增模型请求数及确认数均为 0。[Skill 回放](../completed/skill-loading-refactor.md) · [结果边界](../../../.tmp/tool-contract-t5/result-boundaries.json) |
| **二：文件读取与 MCP 加载器**（R1–R4） | 收拢 `model_actions.py` 与 `tool_requests.py` 的读／编分支选择和部分解码判据，迁出 Service 的文件准入、呈现及 MCP 加载特判。引导、准入和实际执行共用原步骤绑定；直接和按需仍使用同一服务配置。 | 文件类和加载器的上述计数分别为 3 → 0、2 → 0。正式附件原样本的两个码各归原文件；越权零读取，工作区分支维持独占，回执 ID 与批次屏障一致。复核邮件 SDK 序列、任务切换、撤权、重启与同名换 Schema；旧步骤远端实收为 0。可获得的两份原混批回放单独计，三份原件缺失保留缺口。[附件](../../../.tmp/knowledge-retirement-verification/report.json) · [混批](../../../.tmp/tool-contract-registry-20261130/t1-t3-target.json) · [MCP](../../../.tmp/tool-contract-m2/report.json) |
| **三：工作区确认与持久执行**（R2、R3） | 把准备清单和持久请求登记交给各自能力，删除 Loop 中相应的工具名集合、参数类型表和多个位置对同一工具的分流。保留原用户确认入口、Goal 审阅、执行事实、额度记账和 Completion。 | 实际批准用例中检查原位置到目标位置、批准前零写入、批准后一次；丢响应仍为 `unknown`，重复批准或重启不再移动。重复读取已落的 Artifact 回执时物理写入总数为 1。对 Bash 和实验分别用原冻结请求对照接受摘要、作用域、次数、已有命令恢复及逾期未派发；缺相应真实原件的分支单列，不能用文件移动样本代验。[正式审批](../../../.tmp/knowledge-retirement-workspace-approve/report.json) · [五种故障窗口](../../../.tmp/mcp-tool-contract-20261130/workspace-m3-report.json) · [实验恢复边界](verify_results/research-experiment.md) |

每个切片比较同一输入、同一配置、同一权限和预算。结构验收同时看原类、通用解码器和新协作者：普通工具没有实施专属方法；专属规则可从其能力入口读完；新增同类操作无需往公共管线添加工具名。一旦只把原条件链换了文件，结构收益不成立。SDK 请求比较覆盖声明顺序、描述、参数、动态消息及成功和拒绝回执，排除另行生成的物理时间和传输 ID。权限、用户确认、持久恢复另外执行表中对应拒绝或故障场景。发现模型输入或用户结果发生语义变化时，停止按内部重构验收，回到原正式入口定向复核。

### 开发流程的验收

R5 随原切片验证。下表是候选实现的验收工单。已有证据各有用途。正式 Web 请求中的工具名能验证曝光，邮件回放的远端实收和原调用 ID 能验证派发，LongDS 的前后两份原始请求能验证 Skill 目录和回执。网页搜索、邮件查询和 Skill 加载均可独立于研究订阅运行。研究订阅已停用，不列入样本、前置配置或通过条件。

| 切片与工单 | 操作与验收 |
| --- | --- |
| 一，切换网页搜索服务 | 在隔离配置中沿生产组合根分别装配已支持的 AnySearch 和 Tavily，固定任务、权限和其余工具配置，比较两次生成的 `tool_web_search` 名称、描述、输入 Schema、并发和重试属性。再单独关闭搜索，两次都可见的 `tool_web_read` 应继续可见，旧搜索调用按原 ID 拒绝，Provider 收到零请求。该项验收装配和曝光，供应商检索质量另行评估。[双工具可见的 Web 样本](../../../.tmp/knowledge-retirement-verification/report.json) · [关闭搜索的历史请求记录](verify_results/prompt-language-mimo.md#禁用搜索的独立配置验证) |
| 一，迁出 Skill 专属判断 | 用原 Skill 加载前后请求验证目录次序、位置、调用 ID 和成功原文。禁用 Skill 后该步同时失去操作和目录，启用后由下一份有效声明产生二者。主循环四处具名判断降至零，对普通搜索工具新增的专属方法数为零。[LongDS 步骤回放](../../../.tmp/skill-projection-20261130/target.json) |
| 二，给文件工具装回工作区读取 | 在候选隔离装配中只提供 Artifact，回放已有附件输入。随后仅加入现有工作区来源和物理目标，用已有工作区样本回放。两次装配共用同一版主循环、通用解码及公共模型。可用来源增加后声明与绑定同时生效。部分读取的原 ID、含写错误批的整批拒绝、独占屏障和历史 Bash 请求约束分别对照原件。交付时审查公共类型中具体文件分支枚举项 5 → 0，不能把名单挪到共用解码器。 |
| 二，用邮件搜索与读信验证同一执行管线 | 在隔离邮件服务回放原调用。直接曝光和按需加载两组都应按序实收 `emails-search_emails`、`emails-read_email` 各一次，两份结果分别匹配原调用 ID，加载本身产生零次远端业务调用。再分别回放同批未曝光、已撤销搜索、同名换 Schema 三个反事实，受拒操作的远端实收均为零。撤销搜索后的合法读信仍可见。原公开题的上游评分用于核对用户结果，两种曝光配置分别与各自基线比较。[派发与拒绝回放](../../../.tmp/tool-contract-m2/report.json) · [原公开题及评分](../../../.tmp/mcp-tool-contract-20261130/mail-isolation/original-m2-summary.json) |
| 三，文件确已写入但回执展示失败 | 使用原写入和重启样本，比对恢复出的执行回执与物理派发次数。展示失败、重复确认或状态未知按各业务原判据验收。[写入回执](../../../.tmp/tool-contract-t5/result-boundaries.json) · [工作区故障窗口](../../../.tmp/mcp-tool-contract-20261130/workspace-m3-report.json) |

## 5. 成本、停止与撤回

每步增加的是进程内只读索引及少量专属实现；它替换现有重复筛选和具名分支。复用原装配、Gateway、Journal、预算、业务回执和确认服务。普通工具的业务代码只需工具定义，已授权的只读调用不额外生成持久命令。Cordis 动态插件市场、通用前后置钩子链、PTC 和改变 MCP 默认曝光方式均没有本问题的消费者。

若第一片不能同时做到 Skill 四处判断退出主循环、既有 SDK 输入等价、公共路径零新增模型调用，就停止扩展接口，保留已证实的工具绑定机制。后续某一切片若出现越权读取、同名旧定义被派发或重复写入，撤回该切片，使用原代码、配置及其数据目录。邮件原题曾出现按需组 34 次模型请求、直接曝光组 20 次，每组一次；该对照改变的是曝光方式，本设计不据此承诺降低 token 或墙钟耗时。[曝光对照](../../../.tmp/mcp-tool-contract-20261130/mail-isolation/original-m2-summary.json)

## 6. 本轮接入与验证

三个切片已接入 Web、CLI 和飞书复用的组合根，现行步骤职责见 [ADR 0060](../../adr/0060-tool-binding-and-mcp-source.md)。按第 1 节统计，Skill、文件读取、MCP 加载和工作区变更分别从 4、3、2、4 降至 0，`bash`、`retrieval_experiment`、`write_artifact` 分别从 8、4、2 降至 0。公共模型的五个文件分支枚举已替换为受约束的版本键。普通工具继续只注册执行定义。

| 边界 | 本轮证据 |
| --- | --- |
| 普通工具与 Skill | 隔离装配中 AnySearch 与 Tavily 的模型声明与治理属性一致，各派发一次并原 ID 配对。关闭搜索保留 `tool_web_read`，旧搜索按原 ID 拒绝，Provider 实收为零。两份 LongDS 原请求及其设置变体共 12 份，10 份 SDK 请求与 `4aab7722c20c` 一致。两个额度耗尽变体移除了附件的不可用路径，仍保留元数据、工具契约和 Skill 回执。另有脚本、外置及同批加载等五组执行边界与基线一致。 [搜索装配](../../../.tmp/conversation-tool-contributions-replays-20261201/web-switch-r3-target.json) · [LongDS 对照](../../../.tmp/conversation-tool-contributions-replays-20261201/skill-production-r3/target.json) · [Skill 执行](../../../.tmp/conversation-tool-contributions-replays-20261201/skill-boundaries-final-r3-target.json) |
| 文件 | 真实 Web 附件任务逐项返回两份验收单的验证码及文件名。仅开启会话控制时，真实 Web 请求保留两份文件的名称和大小，省去读取地址，物理读取为零。六个工作区原调用与四个附件读取原调用按记录重建；两份可取得的混批保持原 ID 和结果。无合法分支的调用可以在所有候选均为独立读取时单独拒绝。存在工作区执行可能的错误批次维持整批拒绝。 [正常附件](../../../.tmp/conversation-tool-contributions-20261201/files/report.json) · [无读取入口](../../../.tmp/conversation-tool-contributions-20261201/attachment-without-reads-target/report.json) · [文件来源及权限反事实](../../../.tmp/conversation-tool-contributions-20261201/file-source-selection.json) |
| MCP | 从真实邮件阶段输入回放八组共 28 份 SDK 请求，逐份与基线一致。直接与按需组均按原 ID 派发搜索、读信各一次。加载本身无远端业务调用。未曝光、撤权、跨主体和同名换 Schema 的旧调用远端实收均为零，撤销搜索后的获准读信仍成功。 [邮件回放](../../../.tmp/conversation-tool-contributions-replays-20261201/mail-comparison-final-r3.json) |
| 工作区确认与持久执行 | 真实 Web 确认样本首次耗尽 Goal 提交预算，随后两次通过批准前零写入、批准后仅移动一次及重复批准。另执行五个故障窗口，已派发但丢失回执时返回 `unknown`，未重复移动。封存 Bash 请求的未派发过期、已结清、恢复丢回执三组与基线一致。Artifact 写入后模拟渲染失败并重开，复用同一回执，物理写入总数为 1。 [工作区确认](../../../.tmp/conversation-tool-contributions-20261201/workspace-approve-final/report.json) · [恢复窗口](../../../.tmp/conversation-tool-contributions-20261201/workspace-faults/report.json) · [断线前未确认](../../../.tmp/conversation-tool-contributions-20261201/workspace-offline-before-confirmation/report.json) · [Bash 回放](../../../.tmp/conversation-tool-contributions-replays-20261201/frozen-bash-recovery.json) · [Artifact 回放](../../../.tmp/conversation-tool-contributions-replays-20261201/durable-result-boundaries.json) |

三份原混批输入缺失。检索实验的真实旧归档只有部署绑定，没有执行记录，冻结命令、逾期和重启回放仍缺证据。回放用本地服务及原阶段输出验证契约，用户结果以实际调用真实模型的用例为准。[实验归档盘点](../../../.tmp/conversation-tool-contributions-replays-20261201/experiment-archive-inventory.json)

`apply-phd-email` 用原题、真实模型和新建隔离邮件服务各运行一轮。直接曝光和按需加载均通过原评分脚本，搜索与读信在两组都各成功一次。两次分别消耗 16 和 25 次模型请求，历史同配置样本为 20 和 34 次。每组仅一个样本。评测环境先后受 Windows 宿主端口映射和临时目录路径长度限制，改在邮件容器的网络环境检查连通，并缩短临时路径后跑通。服务无外网出口，外部收件人被拒绝。[原题对照](../../../.tmp/ctm-20261201/upstream-summary.json)

工程检查通过 `ruff check --select F401,F811,F821 src scripts`、`scripts/check_layers.py`、`scripts/check_dev_spec.py`、`compileall -q src scripts` 和 `git diff --check`。真实工作区用例通过 `evals.Toolathlon.workspace_case --scenario approve` 运行，邮件原题通过 `run_isolated.py eager on-demand` 运行。运行脚本、原请求和原评分保存在各证据目录。
