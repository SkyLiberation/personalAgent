# personalAgent

personalAgent 是一个 Python 智能体运行时。工程从 `evals/` 下的公开任务出发，主要参照 DeepSeek Harness 的会话、工具和协作机制，接入能力，再用同题的模型轨迹、工作区产物和评分检验交付。[公开数据集与运行入口](docs/evals/README.md) · [DeepSeek Harness 源码对照](docs/vsDSH/README.md)

## 从公开任务理解工程

| 任务 | 在产品里检验什么 | 可核对的结果 |
| --- | --- | --- |
| LongDS Lite 多轮数据分析 | 逐轮接收新问题，读取原始数据，通过工作区和 Bash 分析后作答 | 24 题、777 个有效评分轮。报告列出五种配置的逐题得分、用量和耗时。[对照报告](docs/problems/longds/lite-24-summary.md) |
| SwarmBench 批量下载 | 模型经原生 MCP 搜索、浏览和下载文件，再提交清单 | 50 题分别统计文件内容、路径和最终 JSON 格式。可从单题回执定位失分原因。[配对报告](docs/problems/SwarmBench/README.md) |
| CooperBench 协作开发 | 两端各用自己的 Agent Teams 在共享工作区完成功能，等待成员收工后评分 | 测试入口记录父子会话和逐功能官方评分。[运行与验收](evals/CooperBench/README.md) |

## 从源码理解一次交付

Web、CLI 和飞书把用户输入交给会话服务。`AgentRuntime` 装配模型、工具、会话日志及按配置启用的工作区和子会话。每一步根据当前可见历史和工具构造模型请求。模型可以直接作答，也可以发起工具调用，执行后凭回执继续下一步。[工程架构](docs/architecture/README.md) · [代码地图](docs/architecture/code-map.md)

- **会话与上下文。** SQLite Journal 记录 Session、Turn、模型决策及工具结果。新一轮从已提交的前驱恢复历史，文件和大结果按引用重读。[会话与资源](docs/architecture/core-architecture-current-state.md#32-会话运行与主决策的现状)
- **工具与权限。** Runtime 按渠道和授权提供文件、Bash 或 MCP 工具。需要用户确认的操作绑定具体请求，恢复时读取派发状态和回执。普通答复由主模型提交，绑定检索实验的轮次另行校验交付物。[工具契约](docs/topics/tools.md) · [核验与交付](docs/topics/verification-and-completion.md)
- **规划与协作。** Plan Mode 保存送审方案及用户决定，Todo 记录进度。启用本地委派时，父会话可以启动子任务并领取结果。启用 Agent Teams 时，成员共享带依赖与版本的任务板。[Plan Mode 与 Todo](docs/adr/0075-plan-mode-and-todo.md) · [Agent Teams](docs/adr/0078-agent-teams.md)

部署使用 Python 3.11+、FastAPI、Pydantic、SQLite 和 PostgreSQL。应用内知识库、图谱与 Research 订阅的退役范围分别由两份 ADR 记录。网页、附件及获准的外部 MCP 仍可为会话提供资料。[知识管理退役](docs/adr/0061-remove-local-knowledge-management.md) · [Research 退役](docs/adr/0062-remove-research-tools.md)

## 快速开始

完整环境变量、数据库、前端、飞书和 Docker Compose 配置分别见[环境变量](docs/env.md)与[本地开发和部署](docs/deploy.md)。最短开发路径：

```bash
uv sync
docker compose up -d postgres
# 构建前端并配置 PERSONAL_AGENT_WEB_OWNER_KEY 后
uv run personal-agent web
```

默认地址为 `http://127.0.0.1:8000/`。应用工厂为仅需 API 的客户端提供独立启动方式。Web 调用契约见[后端接口](docs/api.md#web-鉴权与登录)。

常用 CLI：

```bash
uv run personal-agent entry "什么是服务降级？请给一个例子"
```

基础检查：

```bash
uv run python scripts/check_dev_spec.py
uv run python scripts/check_layers.py
uv run ruff check --select F401,F811,F821 src scripts
```

## 文档导航

- [面试材料与能力地图](docs/interview/INDEX.md)
- [项目故事与两分钟讲稿](docs/interview/01-project-story.md)
- [请求路径走查](docs/interview/02-request-walkthroughs.md)
- [运行外壳与关键能力](docs/interview/03-capability-axes.md)
- [会话历史与上下文](docs/topics/context-engineering.md)
- [证据、指标与发布资格](docs/interview/06-evidence-and-release.md)
- [工程架构与开发入口](docs/architecture/README.md)
- [接口说明](docs/api.md)
- [文档总索引](docs/README.md)
