# DeepSeek Harness 怎样为不同会话装配运行时？

同一台 Web Host 上，普通开发会话能读写文件、安排明天复查，精简会话只开放其中一部分能力。换到评测环境，同一个 `bash` 名字又可能对应跨调用保留状态的终端。排查时先看**宿主启动了哪些服务**，再看**当前 Agent 绑定了哪套 preset**，最后看**工具把操作交给了哪个执行环境**。

本文依据 DeepSeek Harness 提交 `841f76d3c51966375ebed9b25512ebce4ac02079`，讨论从进程启动到会话释放的装配与生命周期。单个 Turn 内何时请求模型、派发工具和停止，见[Agent 主循环](agent-loop.md)。

## 1. 两个聊天窗口连着同一台 Host，为什么其中一个没有定时工具？

用户在标准开发会话中说“明早继续检查部署”，模型可以调用 `schedule_create`。同一用户在精简会话中提出相同要求，模型请求里却可能连这个名字都没有。从启动到本步声明，可以这样追踪。

| 时刻 | 谁负责 | 在这个例子中查什么 |
| --- | --- | --- |
| 进程启动 | `app-boot` 合并 profile 选中的 bundle 和补丁，交给 Cordis Loader 激活插件与依赖 | 看生效配置中是否装配了宿主 `schedule` 服务，具备持久化任务和按时投递的能力。 |
| 创建或恢复 Agent | preset 注册表把选中的插件组合绑定到 Agent 作用域 | Web 的 `standard`、`cordis` 和 `ptc` 挂载 `tool-schedule`，`minimal` 省略它。这个差异足以解释同一 Host 上的不同表现。 |
| 准备本次模型请求 | 工具系统从这个 Agent 选用的注册表取得可见声明 | 核对当步是否真的声明了 `schedule_create`。工具在宿主安装目录中存在，只能证明代码可供加载。 |

多个 Agent 可以共享宿主的调度服务与 Agent Loop，同时拥有不同的工具、提示词和技能。排查时先定位差异发生在哪一层，再决定检查 Host 配置、preset 绑定还是该步的模型请求。[启动入口](../../evals/agents/deepseek-harness/packages/boot/app-boot/src/index.ts) · [Web 宿主组合](../../evals/agents/deepseek-harness/packages/bundle/web-app/cordis.patch.yml) · [standard](../../evals/agents/deepseek-harness/packages/bundle/web-app/presets/standard.patch.yml) · [minimal](../../evals/agents/deepseek-harness/packages/bundle/web-app/presets/minimal.patch.yml) · [当步工具声明](tool.md)

## 2. 把构建搬到 SSH 主机，为什么文件读取也要一起换？

以“远端构建脚本写出 `out/result.json`，随后由 `read` 读取”为例。即使本地和远端碰巧都有同名目录，模型调用时给出同一个路径，也可能读到两份不同的文件。Harness 为相关操作定义了可替换的服务接口。

| 业务动作 | 工具依赖的服务 | 切到 POSIX SSH 执行时的归属 |
| --- | --- | --- |
| 查找、读取或修改构建结果 | `ctx.fs` | `fs-ssh` 解析远端路径、读取远端文件。`read` 仍通过文件系统接口取内容。 |
| 运行构建进程、使用终端 | `ctx.subprocess` | `subprocess-ssh` 在远端查找程序、启动进程并传回输出。 |
| 按当前策略限制脚本的文件操作 | `ctx.sandbox` | `sandbox-ssh` 在同一执行主机落实进程的文件边界。 |

这组提供方围绕同一个 SSH 连接装配，Harness 主进程可以留在本地。如果只让某条命令通过 SSH 运行，同时让文件工具继续使用本地提供方，读写仍会落在两个文件系统上。这是组合时需要对齐的执行位置，与模型使用什么工具名无关。[read 工具](../../evals/agents/deepseek-harness/packages/fs/tool-fs/src/read.ts) · [文件系统服务契约](../../evals/agents/deepseek-harness/packages/fs/fs/src/index.ts) · [SSH 提供方与服务映射](../../evals/agents/deepseek-harness/packages/ssh/README.zh.md)

## 3. 为什么上一次 Bash 设置的变量，这一次有时还在？

| 用户正在做什么 | 运行方式 | 下次调用能继承什么 |
| --- | --- | --- |
| 分别运行两条独立检查命令 | 普通 `tool-bash` 按命令启动执行 | 仓库上的文件可以继续读取。前一进程的导出变量、函数及 `cd` 没有保存在新进程里。 |
| 在同一个 Agent 中持续做数据分析 | 持久 Bash 为每个 Agent 维护隔离的 shell，串行执行其命令 | 后续命令可以使用已有工作目录和导出变量。`exit`、超时或取消可重置 shell，恢复对话不能据此推断旧进程仍在。 |
| 模型想用一段程序循环调用已开放的工具 | 装配 PTC 时，程序通过运行时传入的函数调用工具。Node 后端的异步函数体使用新进程，REPL 可按显式所有者保留进程 | 需要分别核对工具绑定和程序状态的所有者。给模型 Bash 工具并不会自动提供这组函数。 |

本工程 LongDS 就用配置做了这个选择。`write_profile` 在普通变体加入 `bash-sandbox` 和 `tool-bash`，关闭持久终端。启用持久 Bash 时保留该执行器，另行配置超时。两种变体都可插入同一个评测步数限制插件。判断某题能否依赖跨命令状态，应看生成的 profile。[评测装配](../../evals/deepseek_runtime.py) · [持久 Bash 的状态与重置](../../evals/agents/deepseek-harness/packages/shell/tool-bash-persistent/README.zh.md) · [PTC 执行模式](../../evals/agents/deepseek-harness/packages/ptc-runtime/README.zh.md)

## 4. 管理员更新了 preset，已经在跑的任务会突然换工具吗？

假设管理员给 `standard` 的**预设定义**增加技能，或从配置中撤下了这份定义。运行中的 Agent 持有绑定时那一代的引用。注册表可以让旧代退役，等最后一个使用者释放才销毁插件树。具体插件在运行期间更新自己的工具目录，仍遵循[工具的步前刷新规则](tool.md)。

| 场景 | 可观察的结果 |
| --- | --- |
| 更新后新建会话 | 绑定当前可用定义。已经绑定旧代的活跃 Agent 可以把手头工作做完。 |
| 空白会话显式改选 preset | 首轮开始前允许切换。已继承旧代的子作用域继续持有旧代。注册表测试分别断言父作用域变为 `minimal`、子作用域仍为 `standard`，也单独检查首轮开始后拒绝改选。 |
| Host 重启后恢复旧会话 | 会话日志保存稳定的 preset ID。恢复时用这个 ID 查**当前定义**。定义缺失会拒绝恢复，之前用过的那一代插件树不会随会话日志归档。 |
| 新 preset 引用了缺失的插件 | 该定义显示故障，新绑定失败。上游测试同时验证健康的 `standard` 仍能挂载。启动阶段的必需宿主插件失败则会使整个启动失败。 |

作用域负责注册的可见性和清理，释放时撤销它拥有的注册与监听。插件代码能访问哪些文件、在哪台机器启动进程，则由执行提供方和沙箱落实。恢复时也需要分别核对会话记录、当前 preset 和仍然存活的外部资源。[作用域生命周期](../../evals/agents/deepseek-harness/packages/core/scope/README.zh.md) · [preset 版本与恢复](../../evals/agents/deepseek-harness/packages/preset/agent-preset-registry/README.zh.md) · [注册表测试](../../evals/agents/deepseek-harness/packages/preset/agent-preset-registry/tests/registry.spec.ts) · [启动失败处理](../../evals/agents/deepseek-harness/packages/boot/app-boot/README.zh.md)
