# Gaia2 Time 会话定时任务对照

从 Meta 的 Gaia2 Time 验证集固定一题 `scenario_universe_25_wyzxe2`。用户要求订车、创建会议日历事件、立即发送一条会议提醒，并在随后四分钟内每分钟再发一次。两个 Agent 同时各收一次原始英文请求，独立操作 ARE 的 Contacts、Cabs、Calendar、Messages 和时间工具。该入口只支持这道已核对输入协议的题。[公开数据](https://huggingface.co/datasets/meta-agents-research-environments/gaia2/tree/78ea3bdbdeec2bdcd6afa5420915d8a22f23ed99/time) · [环境与评分器源码](https://github.com/facebookresearch/meta-agents-research-environments/tree/a9fd2edccb4bc7e22fbf45c8482a5fef30a2a5a4)

## 准备

从仓库根目录运行。需要项目 Python 环境、`pyarrow`、`uv`、Git、npm 和运行中的 Docker。`.env` 提供两方共同使用的 OpenAI 兼容模型配置。personalAgent 使用独立的 PostgreSQL 容器和正式 Web 入口；DeepSeek 使用固定 SDK、Node 及原生 Schedule 插件。已有 Harness 源码检出路径见[部署说明](../deepseek-harness-deployment.md)。

```powershell
$gaiaCache = Join-Path $PWD '.tmp/gaia2-schedule-20261206'
$gaiaPython = '.\.venv\Scripts\python.exe'
& $gaiaPython -m evals.gaia2_time.prepare $gaiaCache
npm.cmd install --prefix "$gaiaCache/dsh-0.2.3-alpha.3" --save-exact --no-audit --no-fund @deepseek-ai/dsh@0.2.3-alpha.3 node@24.22.3
git -C evals/agents/deepseek-harness archive --format=zip "--output=$gaiaCache/sdk-841f.zip" 841f76d3c51966375ebed9b25512ebce4ac02079 python/sdk/src
Expand-Archive -LiteralPath "$gaiaCache/sdk-841f.zip" -DestinationPath "$gaiaCache/dsh-source" -Force
```

准备命令校验原始 Parquet 的 SHA-256、上游版本和行 ID，再生成去除参考事件的独立运行材料。双方获得相同的 40 个 ARE 工具以及各自的原生会话工具。订车、日历和给联系人的短信写入模拟应用。面向提问人的会话答复保存在各产品的会话记录里。文件附件、任意命令和开放网络均不在本题工具范围内。

## 采集与评分

三条命令依次执行，每次指定新的输出目录。预检只启动双方产品、核对题面和工具，不花模型额度。`capture` 使用真实模型。每方从原题递交起观察 600 秒，宿主在首答后保持运行。每轮预算见[测试限制](../TEST_LIMITS.md)。

```powershell
& $gaiaPython -m evals.gaia2_time.run preflight --cache $gaiaCache --output "$gaiaCache/preflight"
& $gaiaPython -m evals.gaia2_time.run capture --cache $gaiaCache --output "$gaiaCache/capture"
& $gaiaPython -m evals.gaia2_time.run grade --cache $gaiaCache --capture "$gaiaCache/capture" --output "$gaiaCache/grade"
```

`capture.json` 记录两侧采集资格，`checksums.json` 固定封存内容。每侧的 `agent.json`、`host/` 与 `world/` 保存模型及工具记录、会话投递和 ARE 实际事件。原题评分在封存后执行，评分模型取自同一 `--model-env` 指定的文件，默认使用仓库的 `.env`。`grade/comparison.json` 给出两侧结果及有效配对数。执行或评分环境失效时保留原因。原题失败且评分可用时仍属于有效样本。

读取结果时同时核对上游整题判定、五条提醒的收件人和时间，以及是否实际出现 Schedule 到期后的新会话轮。`schedule_outcome` 按本次目标计算，personalAgent 须通过原题，且覆盖 Harness 实际命中的提醒时窗。有效配对数为零或缺少提醒语义评分时，这项记为不可用。评分目录保存判分适配器源码、每方实际使用的评分模型和校验和。

ARE 的原生等待工具可以推进模拟时钟，两侧均可使用。间隔应结合 ARE 事件时间与墙钟时间解读。单题只衡量本题用户结果。改期、取消、重启恢复及三种目标会话各有独立验收条件。[设计与验证边界](../../docs/optimization/to_verify/conversation-schedule.md)
