# ADR 0105　系统提示插件独立装配

2026-12-18。提示声明和恢复由 [ADR 0113](0113-prompt-assembly.md) 更新。调整 [ADR 0094](0094-core-runtime-plugins.md) 的 C2。替换内部插件声明和临时绑定入口。清单中的 `hooks` 只统计 Agent 同步扩展，`prompt_providers` 独立统计提示提供方。保留既有模型输入、版本、工具权限和历史恢复契约，无数据迁移。

## 问题与依据

在 1701b38d 加[改前工作树](../../.tmp/system-1218/before/personal_agent/)的 `src/personal_agent` 中执行 `rg -l 'PromptExtension|PromptSources|def prompt_sections' application orchestration`。插件通过 Agent 事件注册内容，提示服务通过驱动回调再取回内容，清单靠检查 Hook 的实际类型统计来源。修改提示提供方的生命周期需要同时理解 Pluggy、事件选择、驱动和组装器。仅把组装函数挪入独立文件仍会保留此依赖。

本地 DSH 版本 `9e7a0955611d0ce6ad198b8b750cbb90ee1d120b`。[基础配置](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/bundle/base/cordis.patch.yml#L546)装配独立服务。[注册与释放](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/index.ts#L549)和[组装](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/index.ts#L695)在服务内部完成，先选作用域再调用提供方。[循环](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L295)捕获本步工具，使用同一组装结果处理系统指令与动态上下文。[接纳规则](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/admission.ts#L87)对照已提交区块决定更新。

## 决定与验收

| 项目 | 采用方式和防护 | 验收 |
| --- | --- | --- |
| P1 声明 | 预设直接声明提示提供方，主驱动和每次子激活各绑定一份不可变的来源集合。动态角色只扩展当前子激活的用户上下文。Agent 事件仅负责同步控制与观察。 | 无旧提示 Hook 和来源回调。对照四个预设清单，提示计数独立，其他贡献保持原值。 |
| P2 作用域 | 受信任宿主通过提示服务临时注册，按主体、会话或轮次筛选，主服务的临时提供方不传给子激活。每步取一次提供方快照，退出后不再影响新步骤。 | 同一组原始排队输入核对静态和动态来源、先筛选后求值、同序排序、解绑和重复名称拒绝。失败时不发送模型请求。 |
| P3 组装 | 系统区、步骤信息和来源版本在本步组装，历史选取后补齐缺失状态。沿用预设声明顺序、同级重名报错、原文保真、步骤工具快照和持久模型原件。 | 比较改前与目标的重启、续轮、规划、注入和补充请求，核对实际角色、文本、工具和版本。通过真实 Web 委派核对东仓 731、西仓 286、成员提示隔离、回执和释放。 |

本工程的模型调用已经持久化原始请求，工具由 tools 插件唯一授权。初次拆分仅接收已渲染正文。现行[区块协议](0113-prompt-assembly.md)在服务内选择作用域并插值，沿用已有工具声明和请求原件。固定正文与同优先级顺序避免改变请求和缓存前缀。候选若改变了消息、可用工具、重试原件或作用域，先定位最早偏差，无法保持则撤回对应改动。

[本地验证目录](../../.tmp/system-1218/)保存改前源码与独立运行。离线回放使用真实双仓轨迹的输入和历史副本，接收端返回 HTTP 400 以截获出站请求。另执行真实模型 Web 任务、分层与导入检查、文档和差异检查。

## 验证结果

对照改前快照，上述检索命中的生产文件从 11 个降至 0 个。[生产差异](../../.tmp/system-1218/production.patch)涉及 14 个文件，增加 138 行、删除 80 行。新增代码主要处理注册与关闭、按作用域筛选和预设绑定校验。删除旧 Hook 类型、Pluggy 入口和循环转交的来源回调。[分层门禁](../../scripts/check_layers.py)限制提示服务和 Agent 事件相互依赖。

- P1　[四个预设](../../.tmp/system-1218/web/inventory.json)逐项对照[改前清单](../../.tmp/system-1218/inventory-before/inventory.json)，仅扣除 `hooks` 中原先重复统计的提示提供方，插件、工具与成员保持一致。
- P2　[作用域回放](../../.tmp/system-1218/scope.py)验证主体和会话不匹配时跳过求值，同序保持声明顺序，字面量、解绑和重名拒绝符合预期。重复名称未产生出站请求。[关闭后注册](../../.tmp/system-1218/inbox-new.log)被拒绝。[成员隔离回放](../../.tmp/system-1218/isolation.py)使用西仓实发轨迹中的列举和委派调用。在主驱动临时添加区块，另注册不匹配轮次的提供方。三个主请求均只出现预期附加区块，[子请求](../../.tmp/system-1218/child-host/1-2.request)与原请求的完整 JSON 相等。前两次诊断分别重复写入流式序号、未启动后台调度，修正回放脚本后取得上述结果。
- P3　[请求对照](../../.tmp/system-1218/compare.py)覆盖重启、历史续轮、规划、补充和注入、提示作用域五组，各两份请求，10/10 字节相同。按轮次核对持久请求版本，含复用的历史记录共 22 份，全部一致。接收端的 HTTP 400 是截获后的预定停止点。

### 真实 Web 委派

[运行脚本](../../.tmp/system-1218/current.py)通过正式 Web 入口调用 MiniMax-M3.1-Flash。两个用户任务分别返回东仓 731、西仓 286。[回执审计](../../.tmp/system-1218/web/receipt-audit.json)核对成员选择、商品、工具调用与结果配对、仓库隔离和服务释放。共 17 份出站请求，按两个主预设和两个子预设分别与[改前真实轨迹](../../.tmp/store-1218/web/sdk/)对照，首条系统消息和工具声明完全相同。

**严格调用次数检查未通过。** [原始断言](../../.tmp/system-1218/audit.py)要求每仓一次查询，实际两仓各两次。四次只读调用分别来自四个独立模型响应。东仓在收到首次回执后再次调用，西仓在收到主驱动追问后再次调用。[逐次核对](../../.tmp/system-1218/receipts.py)确认了来源和回执。两次真实运行中的委派文字有差异，不能据此归因于提示注册，亦不能声称成本持平。保留原始失败，未改提示或工具策略。

工程检查使用仓库虚拟环境运行 `scripts/check_layers.py`、`ruff check --select F401,F811,F821 src scripts`、`scripts/check_dev_spec.py` 和 `git diff --check`。以上证据限定于开发工作树，未执行发布评测。
