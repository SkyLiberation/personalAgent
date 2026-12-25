# 本地开发与部署

在仓库根目录操作。首次启动需要 uv、Node.js、npm、Docker Compose 和可用的模型凭据。完整应用使用构建后的前端，单独开发前端时再启动 [Vite](#6-启动前端)。

[安装依赖](#1-安装-python-依赖) · [配置模型](#3-配置环境变量) · [启动应用](#5-启动后端) · [容器部署](#docker-compose)

## 1. 安装 Python 依赖

```bash
uv sync
```

正文搜索依赖 `ripgrep`，请用 `rg --version` 检查。容器镜像由 [Dockerfile](../Dockerfile) 安装该工具。

## 2. 安装前端依赖

```bash
npm --prefix frontend install
```

## 3. 配置环境变量

仅在还没有 `.env` 时复制[示例配置](../.env.example)，保留已有实例的凭据。

```bash
cp .env.example .env
```

- 沿用示例中的 MiniMax 模型时填写 `MINIMAX_API_KEY`。切换模型时按[提供方配置](env.md#provider-选择与参数绑定)同步设置 `STRUCTURED_*`。
- 为本机应用设置 `PERSONAL_AGENT_WEB_OWNER_KEY`。示例里的 `PERSONAL_AGENT_POSTGRES_URL` 对应下方 Compose 数据库。
- 默认使用原生工具。批量调用 MCP 时可以按[插件配置](env.md#运行时插件)选用 PTC。

## 4. 启动 Postgres

```bash
docker compose up -d postgres
```

Compose 将主机的 `127.0.0.1:15432` 转发到容器的 `postgres:5432`。样例用户名和密码均为 `postgres`，数据库名为 `personal_agent`。[Compose 配置](../docker-compose.yml)

## 5. 启动后端

本机首次启动或修改前端后，先[构建前端](#7-构建前端)，再启动应用。

```bash
uv run personal-agent web
```

默认监听 `127.0.0.1:8000`。就绪后打印浏览器地址。本机交互终端会尝试打开浏览器；SSH、非交互终端或 `--no-open` 只打印地址。

仅启动 API 或使用后端热重载时直接运行应用工厂：

```bash
uv run uvicorn personal_agent.adapters.web.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log --reload
```

多设备连接同一个实例时，在 `PERSONAL_AGENT_WEB_ORIGINS` 声明外部 HTTPS 地址。TLS 代理保留原访问 `Host`，将流式响应传到客户端。应用使用单进程会话，实例之间使用不同访问主机名以及各自的 Postgres、Journal 和 Artifact 存储。[Web 配置](env.md#web-鉴权与来源)

### 5.1 开发环境重启后端

Uvicorn 的 `--reload` 监听 Python 源文件。修改环境变量、依赖或部署配置后，在启动终端按 `Ctrl+C`，待进程退出，再运行上面的启动命令。Windows 可用以下命令核对监听端口及进程 ID：

```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
```

### 5.2 飞书接入注意事项

在飞书开发者后台授予应用 `im:message.p2p_msg:readonly` 和 `im:message:send_as_bot` 权限。事件订阅方式选「使用长连接接收事件」，订阅 `im.message.receive_v1` 并发布版本。

填写[飞书配置](env.md#飞书配置)后启动 Web 服务。SDK 通过出站长连接接收消息，启动、收件和回复记录写入运行日志。

## 6. 启动前端

```bash
npm --prefix frontend run dev
```

默认开发地址为 `http://127.0.0.1:3000`。

如端口已占用，可运行 `npm --prefix frontend run dev -- --port <端口号>`。使用 Vite 代理时，将实际开发来源写入 [Web 鉴权配置](env.md#web-鉴权与来源)。

## 7. 构建前端

```bash
npm --prefix frontend run build
```

构建完成后，FastAPI 会自动托管 `frontend/dist`。

## 8. 验证运行结果

浏览器打开 `http://127.0.0.1:8000/`，使用已配置的访问密钥登录，发送一个简短问题并检查答复。只验证命令行对话时可以在仓库根目录运行以下命令。

```bash
uv run personal-agent entry "什么是服务降级？请给一个例子"
```

正式评测的命令、前置条件和证据分类见[评测执行与发布](evals/04-running-and-release.md)。

## 日志位置

默认运行日志为 `log/run.log`，路径相对于仓库根目录。

## Docker Compose

使用第 3 节准备的 `.env` 和项目根目录的 [Compose 配置](../docker-compose.yml)启动常驻服务：

```bash
docker compose up -d backend frontend postgres
```

`app-data` 持久化会话 Journal 和 Artifact，`postgres-data` 持久化数据库。重启后，客户端使用原 `turn_id` [查询或恢复会话轮次](api.md#turn-查询与恢复)。
