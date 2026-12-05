# DeepSeek Harness 怎样把最终文件交给用户，又怎样说明本轮改了什么？

用户说“生成十一月对账报告，把 PDF 给我，并说明你改了哪些文件”。Agent 可能写了 `reconcile.py`，运行它生成 `out/十一月对账.pdf`，还留下调试日志。用户想打开的是 PDF，想审阅的却可能是脚本里退款符号的修改。Agent 通过交付声明告诉用户该打开哪份文件。宿主另外记录工作区的变化，让用户审阅那一轮改过的内容。

本文依据 DeepSeek Harness 提交 `841f76d3c51966375ebed9b25512ebce4ac02079`。下文的报告用于串起流程，二进制文件声明、已有未提交改动的处理均有单独的上游测试。页面行为以装配正式 Web 交付界面为前提。

## 1. Bash 已经生成 PDF，用户什么时候能看到交付卡片？

| 时刻 | Harness 怎么处理 | 已经能证明什么 |
| --- | --- | --- |
| 生成程序结束 | Bash 返回进程结果，PDF 可能出现在工作目录、共享临时目录或进程私有目录 | 退出码可以说明程序如何结束。要确认 PDF 可交付，还需从 Session 的文件系统找到它。 |
| Agent 调用 `present`，传入 `files: [{ path: "out/十一月对账.pdf", description: "十一月对账报告" }]` | 工具在调用方尚未结束的 Turn 中，按会话当前目录解析路径，逐项检查普通文件并返回绝对路径。最终路径分量为符号链接、文件缺失、目标为目录等情况会失败。 | 文件可以由 Bash、文件工具或用户事先创建。一个批次中有无效文件时，该批不会发布成功声明。 |
| 工具流水线给出最终成功结果 | 负责该调用的 `present` 实例追加 `deliverables/presented`，记录轮次、调用标识、路径和可选说明 | 历史中可以查到哪个会话在哪一轮把哪份文件选为交付物。之后工作目录改变也能定位原来的绝对路径。 |
| 这一轮结束 | Web 在轮次结尾汇总已声明的文件，用户可以点击预览，具备桌面支持时还可用默认应用打开 | 若业务流程要求用户先看草稿再回答，而本轮正阻塞等待，可以在提问前的消息中提供文件链接，让用户提前打开。 |

`present` 需要文件对 Session 的文件系统可见。工作区外可访问的普通文件也可声明。如果生成程序写进了进程私有的 `/tmp`，要先把文件放到两方都能访问的位置。上游测试给 `报告.docx` 写入少量二进制字节，断言声明成功、`readBytes` 从未被调用。这验证了它只检查文件元数据，不会把文档内容复制成附件。[present 实现](../../evals/agents/deepseek-harness/packages/deliverables/tool-present/src/index.ts) · [二进制与失败用例](../../evals/agents/deepseek-harness/packages/deliverables/tool-present/tests/present.spec.ts) · [Web 展示时机](../../evals/agents/deepseek-harness/packages/client/ui-deliverables/README.zh.md)

## 2. 工具一度成功、程序后来失败，谁可以在自己的会话里声明交付？

| 业务场景 | 可观察的处理结果 |
| --- | --- |
| 文件检查通过，但工具的执行后策略拦截最终结果 | 本次调用返回失败，会话不会出现这次交付事件。上游测试分别断言工具失败、交付事件缺失。 |
| 模型程序嵌套调用 `present` 成功，之后另一个程序步骤出错 | 已结束的内层调用已经声明交付，外层失败不会撤销它。应分别查看 PDF 的声明和程序后续失败的步骤。 |
| 子 Agent 做好了报告，父 Agent 负责回复用户 | 子会话的声明归子会话。父 Agent 取得文件路径、确认自己的文件系统也能访问后，要在父会话调用 `present`，主聊天才有自己的交付声明。 |
| 次日重新打开昨天的交付卡片 | 卡片保存的路径指向当前源文件。原地覆盖后，打开的是新内容。原文件被移走或删除后可能无法打开。Session ZIP 导出保留声明，重建原版报告仍需要相应文件内容。 |

例如报告要用于月末签字，即使昨天的会话仍可回放，“昨天声明过这个路径”和“今天打开的文件字节与昨天一致”也是两个独立的核对项。[声明归属与导出边界](../../evals/agents/deepseek-harness/packages/deliverables/tool-present/README.zh.md) · [子 Agent 返回父会话](subagent.md)

## 3. 用户问“这轮改了哪些文件”，为什么不能直接展示 `git status`？

假设在 Agent 开始前，用户已经手工修改了 `b.txt`，还新建了一份未跟踪的笔记。此时仓库本身就有改动。若把结束时的 `git status` 全部列为本轮成果，会把用户早先的工作也算进去。

宿主为有工作目录的顶层会话在 Turn 开始时建立基线，结束时再取一次工作树快照。Git 使用私有索引和临时对象目录。两端相同的既有改动不会因为仍未提交就列入本轮。先前已有改动的文件在本轮被继续修改时，只比较本轮前后的版本。轮内若有人同时修改同一仓库，那部分变化也可能出现。因此，改动卡片能回答“该时间段文件发生了什么净变化”，逐项归因还需结合工具记录。[快照与比较](../../evals/agents/deepseek-harness/packages/deliverables/workspace-changes/src/recorder.ts) · [已有未提交文件的测试](../../evals/agents/deepseek-harness/packages/deliverables/workspace-changes/tests/plugin.spec.ts)

| 文件在哪里、怎样写入 | 记录方式与可见范围 |
| --- | --- |
| 仓库快照覆盖的文件，由脚本或文件工具写入 | 比较该轮前后两棵快照，可见新增、修改、删除等净变化。某个文件改过又改回原样时，通常不会出现。 |
| 被 Git 忽略、在仓库外，或工作目录没有 Git 仓库 | 对支持的 `write`、`edit`、`apply_patch`、`str_replace_editor`，在首次变更前捕获目标，结束时再读一次。快照范围外只由 shell 生成的文件可能不在清单中。 |
| 进程写到临时目录，或生成大文件、二进制文件 | 仓库以外的系统临时文件通常排除。过大文件与二进制文件的逐行对比有边界。即使没有文本 diff，可访问的最终 PDF 仍可单独 `present`。 |
| 子 Agent 在自己的工作区修改文件 | 记录器跳过子 Agent 会话。父轮能否观察到某处变化，取决于该路径是否处于父轮的观察范围。 |

[快照与文件工具捕获规则](../../evals/agents/deepseek-harness/packages/deliverables/workspace-changes/README.zh.md) · [文件捕获实现](../../evals/agents/deepseek-harness/packages/deliverables/workspace-changes/src/capture.ts)

## 4. 用户回看旧会话，哪些内容还查得到？

| 用户问什么 | 去哪里查 | 保存边界 |
| --- | --- | --- |
| “上次给我的文件叫什么？” | 会话中 `deliverables/presented` 的文件列表 | 路径和说明可随会话恢复。打开时依赖当前文件仍可访问。 |
| “退款符号在那一轮从哪一行改成了哪一行？” | 改动卡片打开该轮的 review。Host 按 `sessionId` 和宣告事件序号取摘要，再按文件项取前后对比 | `workspace/changes` 事件本身只记录轮号。摘要、快照或文件副本随当前 Host 上的 Session 存活。Host 重启后，旧事件本身无法重建那次逐行对比。 |
| “现在交付目录里的脚本到底写了什么？” | 从文件预览打开当前源文件 | 当前内容可包含后来轮次的修改。要回答上一行的问题，必须打开当轮 review。 |

回到对账例子，PDF 可以只出现在交付卡片，脚本可以只出现在改动卡片，也可能两处都出现。两份清单分别由“Agent 选择交付什么”和“宿主在这一轮观察到什么”决定。[改动记录的生命周期](../../evals/agents/deepseek-harness/packages/deliverables/workspace-changes/README.zh.md) · [交付预览与改动审阅](../../evals/agents/deepseek-harness/packages/client/ui-deliverables/README.zh.md)
