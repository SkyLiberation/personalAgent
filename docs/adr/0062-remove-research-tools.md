# ADR 0062 退役应用内 Research

状态为已接受。2026-12-01 按用户要求继续移除研究工具。

## 依据与范围

上次正式附件问答的模型请求同时声明了 Research 订阅、运行和简报读取。这些定义来自通用工具注册表，与该用户任务无关。Research 还从独立 Web、CLI 和调度器接收请求。退役前的正式入口记录证明这些入口曾生成简报、创建订阅及将运行排队。[对话请求](../../.tmp/knowledge-retirement-verification/report.json) · [退役前的一次性研究](../../.tmp/research-tool-retirement-research-target/report.json) · [退役前的订阅排队](../../.tmp/research-tool-retirement-web/report.json)

删除 Research 订阅、运行、简报、反馈、阶段执行以及专用队列工具，移除其内置 Procedure。按后续要求同步删除独立 Web 和 CLI 入口、飞书简报反馈、调度与后台队列、研究服务、存储和专用模型资源。网页与企业资料工具仍可独立读取来源。GPT Researcher 属于独立的 A2A 委派，检索实验属于授权评测能力。

## 实施与验收

从组合根撤下工具和业务装配，同时停止模型曝光、清单投影和直接派发。删除相关入口、配置和部署任务。运行时使用的通用审计、会话和 Artifact 存储各有独立消费者。退役代码不在既有数据库执行清理，历史审计和评测原件保留。撤回使用相同版本的代码和部署配置。

前端源码没有 Research 入口。删除已失效的 Research 专用测试命令及其专用依赖，界面代码无需调整。

以前显式启用 Research 工具组的部署配置需要删除该组。读取已保存的会话时从工具配置快照忽略 Research 和个人知识的退役组，实际历史调用仍按原记录呈现。重新派发时沿用当前注册表和权限校验。通用 Procedure 目录不再接受启用已退役定义。

验收覆盖正式 Web 的工具和能力清单、16 个旧工具名拒绝、旧 Research 接口返回 404、CLI 与 Compose 无调度和 worker 入口、新数据库无 Research 或后台队列业务表。真实模型用正式附件和网页入口按来源给出测试事实。检查内置 Procedure、历史普通对话、静态依赖和文档引用。

## 验证结果

- 正式 Web 对 16 个退役工具的直接调用全部拒绝，10 个旧 Research 方法和路径均返回 404。新 Postgres 没有创建 7 张研究业务表或 1 张后台队列表。[实测记录](../../.tmp/research-backend-retirement/report.json)
- 一次真实模型对话通过网页和附件准确取得两项独立事实，注明对应网页和文件来源，原轮可恢复。5 次实际模型请求均没有退役工具。[实测记录](../../.tmp/research-backend-retirement/report.json)
- 归档普通轮次加入两个退役工具组后仍可只读恢复。隔离数据库保留两条旧 Procedure 记录，当前目录隐藏它们，试运行和重新部署均被拒绝。[历史边界检查](../../.tmp/research-tool-retirement-archived/report.json)
- CLI 核对退役的一次性研究、订阅、调度和 worker 命令均不存在。Compose 仅剩 Web 后端、前端和 Postgres，独立检索实验入口依然可加载。完整发布矩阵未执行。
- 新建 Python 环境按锁文件安装后通过依赖检查。Galileo 的 3 项策略各复跑 3 道缓存题，指标及诊断排序保持一致。此检查验证依赖清理对保留评测入口的影响。[离线记录](../../.tmp/research-retirement-dependencies-20261201/)
