# 本地开发与部署

## 1. 安装 Python 依赖

```bash
uv sync
```

正文搜索需要 `ripgrep`，部署前确认 `rg --version` 可执行；Python 依赖安装不会提供该二进制。[Dockerfile](../Dockerfile)声明安装 `ripgrep`。后端只以固定参数调用搜索进程，工具契约见 [ADR 0024](adr/0024-plain-source-tools-and-inline-citations.md)。

## 2. 安装前端依赖

```bash
cd frontend
npm install
```

## 3. 配置环境变量

```bash
cp .env.example .env
```

填写主模型的 `STRUCTURED_*`、Postgres 及所需外部服务配置。直接回答与结构化决策的模型参数及覆盖方式见[环境变量说明](env.md#provider-选择与参数绑定)。

## 4. 启动 Postgres

```bash
docker compose up -d postgres
```

默认地址：

- PostgreSQL：`127.0.0.1:15432`。主机使用 `15432`，容器网络内仍为 `postgres:5432`；本地 `.env` 与测试连接使用主机端口。

默认账号密码：

- username: `postgres`
- password: `postgres`
- database: `personal_agent`

## 5. 启动后端

配置普通 owner Key 并为实例准备空白业务存储。已有前端构建产物时安装入口可启动本机服务：

```bash
uv run personal-agent web
```

默认监听 `127.0.0.1:8000`。就绪后打印浏览器地址。本机交互终端会尝试打开浏览器；SSH、非交互终端或 `--no-open` 只打印地址。当前后端切换独立于浏览器端接入。

仅启动 API 或使用后端热重载时直接运行应用工厂：

```bash
uv run uvicorn personal_agent.adapters.web.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log --reload
```

多设备连接同一个实例时，在 `PERSONAL_AGENT_WEB_ORIGINS` 声明外部 HTTPS 地址。TLS 代理保留原访问 `Host`，将流式响应传到客户端。应用使用单进程会话，实例之间使用不同访问主机名以及各自的 Postgres、图数据库、Journal 和 Artifact 目录。[Web 配置](env.md#web-鉴权与来源)

### 5.1 开发环境重启后端

上面的 `--reload` 用于监听 Python 源码变化并自动重载 worker，不等于可靠的完整重启。以下场景应显式停止旧进程再启动：

- 修改 `.env` 配置
- 安装或更新 Python 依赖
- 修改 Conversation/Application 编排、Provider、Tool registry 或其他进程内装配对象
- 页面行为与当前源码不一致，怀疑仍有旧 worker 占用 `8000` 端口

推荐步骤：

1. 在启动后端的终端中按 `Ctrl+C`，等待 Uvicorn reloader 与 worker 都退出。
2. 在 PowerShell 中确认端口没有残留监听：

```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
```

3. 如果仍能看到监听进程，先查看对应命令；确认它属于本项目后，终止旧 Uvicorn reloader 及其 worker 进程树：

```powershell
$listenerPid = (Get-NetTCPConnection -LocalPort 8000 -State Listen).OwningProcess
Get-CimInstance Win32_Process -Filter "ProcessId = $listenerPid" |
  Select-Object ProcessId, ParentProcessId, CommandLine

function Stop-ProcessTree([int] $ProcessId) {
  Get-CimInstance Win32_Process -Filter "ParentProcessId = $ProcessId" |
    ForEach-Object { Stop-ProcessTree $_.ProcessId }
  Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
}

$reloader = Get-CimInstance Win32_Process |
  Where-Object {
    $_.Name -eq "uvicorn.exe" -and
    $_.CommandLine -match "personal_agent\.adapters\.web\.api:app"
  } |
  Select-Object -First 1

if ($reloader) {
  Stop-ProcessTree $reloader.ProcessId
}
```

4. 重新启动后端：

```powershell
uv run uvicorn personal_agent.adapters.web.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log --reload
```

不要在旧实例仍占用端口时重复启动后端。Composition Root、Provider client 和 Tool registry
都在进程内装配；完整重启后，新请求才会确定使用最新定义。

### 5.2 飞书接入注意事项

当前项目使用飞书官方 Python SDK 的”长连接接收事件”模式。

### 推荐配置

飞书开发者后台：

- `权限管理`
  - `im:message.p2p_msg:readonly`
  - `im:message:send_as_bot`
- `事件与回调`
  - 订阅方式：`使用长连接接收事件`
  - 事件：`im.message.receive_v1`
- `版本管理与发布`
  - 确保以上配置已经发布生效

本地后端：

- `.env` 中配置：
  - `PERSONAL_AGENT_FEISHU_ENABLED=true`
  - `FEISHU_APP_ID`
  - `FEISHU_APP_SECRET`
- 启动后端即可，代码会在应用启动时自动拉起飞书长连接客户端

### 长连接模式的特点

- 本地开发不需要配置公网地址
- 不需要 `ngrok / frp / Cloudflare Tunnel`
- 正常情况下，`log/run.log` 中会出现：
  - `Feishu long connection startup requested`
  - `Feishu long connection thread started`
  - `connected to wss://...`
  - `Feishu long connection event accepted`
  - `Feishu reply sent`

## 6. 启动前端

```bash
cd frontend
npm run dev
```

默认地址：

- Frontend: `http://127.0.0.1:3000`

> **Windows 注意**: 端口 5173 可能被系统保留（Hyper-V/WSL 动态端口范围），导致 `EACCES` 权限错误。项目默认端口已改为 3000。如需使用其他端口：
> ```bash
> npx vite --host 127.0.0.1 --port <端口号>
> ```

## 7. 构建前端

```bash
cd frontend
npm run build
```

构建完成后，FastAPI 会自动托管 `frontend/dist`。

## 8. 验证运行结果

正式评测的命令、前置条件和证据分类见[评测执行与发布](evals/04-running-and-release.md)。

## 日志位置

当前运行日志默认写入项目根目录：

- `log/run.log`

## Docker Compose

当前 `docker-compose.yml` 包含：

- `backend`
- `frontend`
- `postgres`

先从样例生成真实环境文件并填写密钥：

```bash
cp .env.example .env
```

启动常驻服务：

```bash
docker compose up -d backend frontend postgres
```

### 从旧 Research 部署升级

从宿主机定时任务配置移除原 `research-scheduler` cron 条目。用原 Compose 项目名执行 `docker compose ps --all --orphans`，检查是否仍有 `research-worker` 或 `research-scheduler` 容器。确认其中的孤立容器均属于已退役的 Research 服务后，可以在同一项目中执行 `docker compose up -d --remove-orphans`。如还有其他应保留的服务，只停止并移除已确认的旧 Research 容器。保留 `app-data` 和 `postgres-data` 数据卷。[退役决定](adr/0062-remove-research-tools.md)

Conversation 使用本机持久卷下的 `PERSONAL_AGENT_DATA_DIR/conversation_journal`。SQLite 文件、模型原件及同一数据目录的锁随服务重启保留。旧 `interaction_runs` 归档保存在原处，新会话使用新库。客户端通过公开 `turn_id` 查询或恢复原轮次。[Conversation API](api.md#turn-查询与恢复)
