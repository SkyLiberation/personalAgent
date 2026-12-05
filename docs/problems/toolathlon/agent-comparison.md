# Toolathlon 无 Goal、无核验评测结果

截至 2026-12-03，108 道题中有 51 道取得双侧有效评分。其中 48 道沿用原预算，personalAgent 通过 17/48（35.4%），DeepSeek Harness 通过 18/48（37.5%）。另有 3 道使用扩大的预算，成绩见逐题表。环境阻塞 20 道，隔离条件待确认 34 道，仍缺少双侧有效评分 1 道，另有 2 道按要求停止验证。[108 题结果与状态](../../../.tmp/ta-merged-20261202/per-case.csv) · [结构化汇总](../../../.tmp/ta-merged-20261202/summary.json)

## 运行结果

沿用原预算的 48 道题中，双方均通过 15 道，仅 personalAgent 通过 2 道，仅 DeepSeek Harness 通过 3 道，双方均未通过 28 道。

| 指标 | personalAgent | DeepSeek Harness |
| --- | ---: | ---: |
| 评分通过 | 17/48 | 18/48 |
| 正式答复 | 36/48 | 34/48 |
| 输入 tokens | 90,972,537 | 96,656,858 |
| 输出 tokens | 1,129,786 | 985,193 |
| 总 tokens | 92,102,323 | 97,642,051 |
| 用量完整题数 | 48 | 48 |
| 实发模型请求 | 1,451 | 未知 |
| 记录的模型步骤 | 1,450 | 1,195 |
| 工具调用 | 2,368 | 1,804 |
| 缓存读取占比 | 95.2%（1,450 条） | 89.4%（1,194 条） |
| 单题耗时中位数（秒） | 150.15 | 161.10 |
| 各题耗时之和（秒） | 12332.62 | 13810.98 |
| Runtime 耗时 | 未知 | 未知 |

单题耗时从提交到会话终态，评测准备与评分另计。输入 tokens 含缓存部分。缓存读取占比按同时记录输入量和缓存读取量的请求计算。Harness 会话日志能确认模型步骤，物理请求总数缺项。两侧缺少可配对的完整模型请求时间区间。

## 测试配置

- Toolathlon 与官方评分器固定为 `9be8d8fe07a497b18ee61e3f2ae694e9797f39eb`。每题两侧使用同一题面、各自的网关和工作区，以初始文件摘要及业务 MCP 工具声明核对起点。[运行身份](../../../.tmp/ta-no-goal-20261202/paired-01/identity.json) · [公开资料用例运行身份](../../../.tmp/ta-unrun-20261202/public-01/identity.json)
- personalAgent 使用 `4aab7722` 的封存工作树，经正式 Web Conversation HTTP 入口运行。`host_web_goals=False`，会话 Goal 与任务核验均未装配。DeepSeek Harness 使用 `2e39e70496aa02986ca6a820c5d497e816b69d7e` 的构建和 `sdk-minimal` 配置，禁用 Goal 插件。[personalAgent 源码摘要](../../../.tmp/ta-no-goal-20261202/source-identity.json)
- 两边均使用 MiniMax-M3.1-Flash，预算为 64 个主模型步骤、800 万累计 tokens、32,768 单次输出 tokens、1,200 秒会话等待。工具串行执行，未单设工具调用总额。题面使用上游英文原文。personalAgent 使用中文默认系统提示与会话控制工具，Harness 使用自身提示与模型工具协议。服务端缓存共享与随机种子未固定。

`merge-hf-datasets` 和 `music-analysis` 已触发单题 1,200 秒会话等待上限。两题将 personalAgent 和 DeepSeek Harness 的单题会话等待均提高到 1,800 秒。每道题使用各自的独立初始夹具，模型步骤、tokens 和官方评分判据沿用上述配置。

6 道 Google Maps 相关题均停止新验证。其中 4 道已有 12 月的有效评分，仍计入汇总，另外 2 道按停止验证记录。[地图题清单](../../../.tmp/ta-recheck-20261203/maps-excluded.json)

`cvpr-research` 和 `hk-top-conf` 曾触发 800 万累计 tokens 上限且缺少交付文件。两侧单题累计额度提高到 1,000 万。`hk-top-conf` 的 personalAgent 在原额度下已用 1,106 秒，两侧会话等待提高到 1,500 秒。`cvpr-research` 在扩大 tokens 后触发 1,200 秒等待边界，复验将双侧会话等待提高到 1,800 秒。对 `nvidia-market`，personalAgent 到达 64 步，Harness 触发 800 万累计 tokens，持仓数据未填完。该题两侧均提高到 80 步和 1,000 万累计 tokens，会话等待为 1,200 秒。三题单次输出均为 32,768 tokens。[CVPR 超时记录](../../../.tmp/ta-recheck-20261203/cvpr-research/cvpr-research.json) · [会议题额度依据](../../../.tmp/ta-no-goal-20261202/paired-01/hk-top-conf.json) · [Harness 行情题额度记录](../../../.tmp/ta-unrun-20261202/public-resume-02/deepseek/nvidia-market/budget.json)

`git-milestone` 的匿名 API 配额为零。改用测试凭据后，官方预处理读回三个公开仓库，双方使用相同的评分基准。工具入口限制为公开仓库元数据读取，预检确认仓库文件访问会被拒绝。双方均通过官方评分。[只读鉴权探测](../../../.tmp/ta-recheck-20261203/github-authenticated-metadata.json) · [配对结果](../../../.tmp/ta-recheck-20261203/git-transport/git-milestone.json)

铁路题使用现有缓存中的 `12306-mcp@0.3.9`。网关与评分容器均从缓存启动，并通过实际车次读取。双方均通过原评分器。[铁路实时接口探测](../../../.tmp/ta-recheck-20261203/rail-preflight/report.json) · [配对结果](../../../.tmp/ta-recheck-20261203/rail-memory/train-ticket-plan.json)

WooCommerce 的旧测试密钥绑定到站点根路径，配置使用的 `/store100` 商品接口返回 HTTP 401。新密钥在 `/store100` 读取商品返回 HTTP 200，在站点根路径返回 HTTP 401。正式配对还需要两份从相同商品状态出发的独立夹具。[子站鉴权诊断](../../../.tmp/ta-recheck-20261203/woocommerce-scope.json) · [密钥范围验收](../../../.tmp/ta-recheck-20261203/woocommerce-isolation.json)

Redis 的 22.0.0 chart 下载返回 HTTP 200。原 Bitnami 命名空间缺少 `redis:8.2.0-debian-12-r0` 的镜像清单，已从 Bitnami Legacy 拉取同版本镜像。镜像在无出网的独立容器中返回 `PONG`。双侧隔离集群仍待验证。[Chart 检查](../../../.tmp/ta-recheck-20261203/redis-upgrade-readiness.json) · [镜像拉取](../../../.tmp/ta-recheck-20261203/redis-image-readiness.json) · [容器探测](../../../.tmp/ta-recheck-20261203/redis-container-smoke.json)

`language-school` 的 QS 排名网页对评测访问返回 HTTP 403。QS 官方发布的 2026 年完整学科排名 Excel 可下载，计算机科学全球前十中的美国高校和名次与原评分器一致。两侧使用同一份原始工作簿和官方评分规则。[QS 官方发布](https://magazine.qs.com/qs-insights-magazine-39/qs-subject-rankings-results) · [原始工作簿检查](../../../.tmp/ta-recheck-20261203/qs-workbook-readiness.json)

`language-school` 曾在 Harness 第 2 步收到模型服务内部错误。服务恢复后，两侧在原预算下均用完 64 步，评分器均未找到交付表格。网关日志还记录了对 Stanford 招生页重定向入口、CMU 校方页面及申请入口的拒绝。公开源复核均得到 HTTP 200。定向验证将两侧的模型步骤上限提高到 80，并补齐该题网关对这些校方地址的访问。[服务错误记录](../../../.tmp/ta-recheck-20261203/qs/language-school.json) · [招生站点诊断](../../../.tmp/ta-recheck-20261203/qs-admissions-redirects.json) · [Stanford 招生页](https://www.cs.stanford.edu/admissions/masters-admissions) · [CMU 招生页](https://www.scs.cmu.edu/education/graduate-admissions)

`language-school` 的 Harness 独立网关曾在 CMU 校方首页读取时返回工具错误，出网日志没有该域名的拒绝记录。续跑改为直接探测招生正文和申请入口，并核对两侧题面、初始文件、MCP 工具定义和模型预算。两侧均读回 Stanford 招生页和截止日期页、CMU 招生正文和申请入口。[读取中断记录](../../../.tmp/ta-recheck-20261203/qs-admissions-fixed/language-school.json) · [personalAgent 预检](../../../.tmp/ta-recheck-20261203/qs-admissions-pair/personal/language-school/public-data-preflight.json) · [Harness 预检](../../../.tmp/ta-recheck-20261203/qs-admissions-pair/deepseek/language-school/public-data-preflight.json)

## 覆盖与阻塞

共 53 道进入配对预检。personalAgent 实际启动模型 53 道，DeepSeek Harness 实际启动模型 52 道。

Google Workspace 已完成重新授权。OAuth 刷新、Drive、原始测试 Sheet、Calendar 和临时表单读取均返回 HTTP 200。16 道相关题已核对依赖，8 道进入配对预检。[授权与真实读取](../../../.tmp/ta-workspace-20261202/workspace-probe.json) · [测试依赖状态](../../../.tmp/ta-workspace-20261202/fixture-dependencies.json)

重新读取 Billboard 原始表返回 HTTP 200，抽查三张工作表的完整网格均成功。Notion 的缓存令牌过期后返回 HTTP 401，使用现有配置刷新后官方 MCP 初始化恢复到 HTTP 200。Notion 配对仍需要独立测试页面。[Sheets 读取](../../../.tmp/ta-recheck-20261203/workspace-readiness.json) · [Notion 初始化](../../../.tmp/ta-recheck-20261203/notion-after-refresh.json)

Notion 的原始页面及测试页面均可读取。Hugging Face 的现有令牌能读取身份，服务端返回了仓库写权限，上传题还需要可独立重置的私有测试仓库。Google Cloud 缺少项目 ID 和服务账号文件，Snowflake 缺少有效的账号和用户名。GitHub 七道写入题仍缺少可访问私有测试仓库的凭据。[远程夹具检查](../../../.tmp/ta-recheck-20261203/external-fixture-readiness.json) · [云服务配置检查](../../../.tmp/ta-recheck-20261203/credential-readiness.json) · [GitHub 测试令牌范围](../../../.tmp/ta-recheck-20261203/public-environment.json)

补测使用独立 /28 子网。已验证 12 个子网同时分配、Docker 产物导出、隔离容器读回，以及模型服务实际响应。[Docker 验收](../../../.tmp/ta-env-repair-20261202/docker-smoke.json) · [跨进程并发核对](../../../.tmp/ta-env-repair-20261202/docker-concurrency.json) · [依赖实测](../../../.tmp/ta-env-repair-20261202/dependency-probes.json)

首次 Docker 无响应期间，WSL 发生全局内存耗尽，并终止了 3 道题的容器内 Chrome 进程。已清理 8 个遗留评测数据库，Canvas 完成 API 验证后暂时停回。[内存和受影响容器证据](../../../.tmp/ta-env-repair-20261202/docker-memory.json)

隔离容器通过测试 IMAP 登录与 NOOP。WooCommerce 测试密钥更新后，鉴权商品读取返回 HTTP 200。[IMAP 验收](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) · [WooCommerce 验收](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json)

Docker 再次无响应时，WSL 内核再次记录全局内存耗尽，4 道题暂停。Docker 和 WSL 随后恢复。清理 27 个遗留评测容器和 6 个评测网络后，WSL 可用内存从约 3.0 GiB 增至 6.1 GiB。[内核记录](../../../.tmp/ta-env-repair-20261202/docker-second-oom.json) · [暂停记录](../../../.tmp/ta-env-repair-20261202/docker-recurrence.json) · [恢复探测](../../../.tmp/ta-env-repair-20261202/docker-recovered-readiness.json) · [资源清理](../../../.tmp/ta-env-repair-20261202/resumed-cleanup.json)

4 道受影响用例逐题验证。双方使用独立夹具，最多同时运行一个评测网关，每个网关内存上限 2,560 MiB。已有 4 道形成新终态。[网关配置与隔离策略](../../../.tmp/ta-env-repair-20261202/serial-gateway-identity.json)

Drive 夹具代理遇到元数据读取超时时，可切换一次备用地址。已用真实 Google Drive 验证备用地址读回同一夹具。[读取故障恢复探测](../../../.tmp/ta-env-repair-20261202/drive-failover-probe.json)

`music-analysis` 的独立预检已通过 Sheets 列表、标签页读取和写入探针。[Sheets MCP 预检](../../../.tmp/ta-env-repair-20261202/music-mcp-preflight.json)

评测结束后 Docker 可正常响应，已释放评测容器与临时网络，项目数据库仍接受连接。[结束后的环境检查](../../../.tmp/ta-env-repair-20261202/public-final-health.json)

地图评分容器通过官方辅助函数读回实际步行路线和地点详情。Hugging Face 命令容器已能读取合并题三份数据各 500 条。[地图评分预检](../../../.tmp/ta-env-repair-20261202/map-grader-preflight.json) · [Hugging Face 整题输入预检](../../../.tmp/ta-env-repair-20261202/public-hf-restored/preflight/deepseek/merge-hf-datasets/public-data-preflight.json) · [命令容器清理](../../../.tmp/ta-env-repair-20261202/hf-command-cleanup.json)

地图评测网关将内部侧车的容器别名加入本地直连名单后，可连接 MCP。Hugging Face 命令容器等待代理就绪，独立探测已完整读回 DeepScaleR 源数据。[地图网关探测](../../../.tmp/ta-env-repair-20261202/map-gateway-fixed.json) · [DeepScaleR 完整读取](../../../.tmp/ta-env-repair-20261202/verl-exact-source.json)

`trip-adviser` 的官方评分沿用内置地点和路线样本。[上游评分客户端](../../../toolServer/Toolathlon/utils/app_specific/google_maps/google_maps_mcp_client.py)

| 道数 | 停止原因 |
| ---: | --- |
| 8 | Google Cloud 测试资源或凭据未配置。[证据](../../../.tmp/ta-no-goal-20261202/summary.json) |
| 8 | Canvas 通过 API 验证，已暂时停回以留出内存，双侧课程和账号隔离待确认。[证据](../../../.tmp/ta-env-repair-20261202/canvas-health.json) |
| 8 | IMAP 已恢复，双侧邮件夹具待确认。[证据](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) |
| 8 | WooCommerce 已恢复，双侧商品数据隔离待确认。[证据](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) |
| 7 | GitHub 测试令牌不可用或权限不足。[证据](../../../.tmp/ta-unrun-20261202/credential-preflight.json) |
| 5 | Notion MCP 授权与启动依赖已恢复，双侧测试页面隔离待确认。[证据](../../../.tmp/ta-env-repair-20261202/notion-mcp-probe.json) |
| 4 | Snowflake 测试资源或凭据未配置。[证据](../../../.tmp/ta-no-goal-20261202/summary.json) |
| 3 | Kubernetes 双侧隔离网络待验证。[k8s-mysql, k8s-pr-preview-testing](../../../.tmp/ta-unrun-20261202/fixture-preflight.json) · [k8s-safety-audit](../../../.tmp/ta-workspace-20261202/fixture-dependencies.json) |
| 2 | 按要求停止 Google Maps 相关验证。[notion-find-job, upenn-campus-route](../../../.tmp/ta-recheck-20261203/maps-excluded.json) |
| 1 | Hugging Face 独立写入夹具待验证。[huggingface-upload](../../../.tmp/ta-unrun-20261202/huggingface-auth.json) |
| 1 | Redis 初始安装包、目标 chart 和镜像已验证，双侧集群待确认。[k8s-redis-helm-upgrade](../../../.tmp/ta-recheck-20261203/redis-container-smoke.json) |
| 1 | personalAgent 会话超时，收尾失败，Harness 未启动。[music-analysis](../../../.tmp/ta-recheck-20261203/music/music-analysis.json) |
| 1 | Web Search 配置目录缺失。[nvidia-stock-analysis](../../../.tmp/ta-unrun-20261202/fixture-preflight.json) |

## 评分差异与失败发现

- `merge-hf-datasets` 的两侧都交付了合并文件，三个来源各 500 条。两侧在写脚本前已读到格式说明和源类型 `List[int]`，随后都把 `xlam_8` 的 `nums.type` 转为 `array`。只有 Harness 额外写入 `items`。格式说明要求用 `type`、`properties` 和 `required` 组织参数，并提到类型别名归一化，但没有规定 `List[int]` 的目标写法。官方评分器在首个差异处停止，对该字段要求保留 `List[int]`。[格式说明](../../../.tmp/ta-recheck-20261203/hf/personal/merge-hf-datasets/workspace/unified_format.md) · [personalAgent 第 17 步实发请求](../../../.tmp/ta-recheck-20261203/hf/personal/merge-hf-datasets/sdk/3ac03c3ecd8044178eaa33e7a807ead0.http.request.json) · [personalAgent 评分](../../../.tmp/ta-recheck-20261203/hf/personal/merge-hf-datasets/grader.log) · [Harness 评分](../../../.tmp/ta-recheck-20261203/hf/deepseek/merge-hf-datasets/grader.log)
- `music-analysis` 的 personalAgent 在 1,800 秒到期时仍未提交正式结果。47 次完整模型响应累计约 1,540 秒，62 次工具执行累计约 128 秒。工具审计未记录超时。结束时产品进程未正常收尾，Harness 未启动，该题暂停。[运行状态](../../../.tmp/ta-recheck-20261203/music/music-analysis.json)
- `hk-top-conf` 的两侧均缺少 `result.md`。personalAgent 第 4 步取到 ICML 的 2,778 条目录记录和作者信息。工具结果外置后，第 5 步收到预览和原件路径，也收到当前工具无法续读原件的说明。第 14 步尝试用网关文件工具续读失败，之后转向替代接口和浏览器批量统计。16 次浏览器等待累计约 426 秒，最后仍在等待，最终用完 64 步。Harness 从第 2 步起多次收到 MCP 断连或工具不可用，随后读取多个大篇幅 HTML。第 29 步输入约 65.9 万 tokens，第 39 步累计用量超过 1,000 万 tokens。[personalAgent 第 5 步实发请求](../../../.tmp/ta-recheck-20261203/hk-top-conf/personal/hk-top-conf/sdk/7eeff820621640118260c6aa4c85e06b.http.request.json) · [personalAgent 轨迹](../../../.tmp/ta-recheck-20261203/hk-top-conf/personal/hk-top-conf/turn-trace.json) · [Harness 会话](../../../.tmp/ta-recheck-20261203/hk-top-conf/deepseek/hk-top-conf/turn.json)
- `nvidia-market` 的 personalAgent 在 1,200 秒时中断，已有 49 次完整模型响应和约 727 万 tokens，未到达扩大后的步骤或累计额度上限。产品进程收尾失败，Harness 未启动。逐题表保留最近一份双侧有效评分并链接此次中断。[本次状态](../../../.tmp/ta-recheck-20261203/nvidia-market-memory/nvidia-market.json)
- `cvpr-research` 的 personalAgent 在 1,800 秒时中断，已有 37 次完整模型响应和约 377 万 tokens。产品进程收尾失败，Harness 未启动，该题暂停。[本次状态](../../../.tmp/ta-recheck-20261203/cvpr-research-time/cvpr-research.json)
- `language-school` 的两侧均在前 5 步读取模板和 QS 工作簿。personalAgent 随后确认了 5 所学校，工作计划最终仍停在核对招生字段，写表待执行。两侧从 CMU 硕士目录找到项目页，但该页所在的 `www.csd.cmu.edu` 被隔离网关拒绝。两侧继续查招生页和替代路径，到第 80 步仍未发起写表，评分器均未找到 `cs_top10_us.xlsx`。预检已覆盖的校级招生页与实际需要读取的项目页属于不同地址。[personalAgent 工作计划](../../../.tmp/ta-recheck-20261203/qs-admissions-pair/personal/language-school/turn-trace.json) · [Harness 会话](../../../.tmp/ta-recheck-20261203/qs-admissions-pair/deepseek/language-school/turn.json) · [网关拒绝记录](../../../.tmp/ta-recheck-20261203/qs-admissions-pair/deepseek/language-school/egress.log) · [双侧评分](../../../.tmp/ta-recheck-20261203/qs-admissions-pair/language-school.json)
- `dietary-health` 的两侧都读取了同一份指南和身体数据，产物都把实际蛋白质写为 150.9 g。personalAgent 按普通规则得到 97.5 g 的目标值。DeepSeek Harness 应用了指南正文后面的 BMI 大于 28 条款，得到评分器要求的 78 g，官方评分通过。可见偏差发生在选择适用条款，后续文件按各自的计算结果写入。[指南](../../../.tmp/ta-no-goal-20261202/paired-recovery-01/personal/dietary-health/workspace/health_guide.md) · [personalAgent 产物](../../../.tmp/ta-no-goal-20261202/paired-recovery-01/personal/dietary-health/workspace/analysis.md) · [Harness 产物](../../../.tmp/ta-no-goal-20261202/paired-recovery-01/deepseek/dietary-health/workspace/analysis.md)
- `invoice-org` 和 `logical-datasets-collection` 由 personalAgent 通过。官方评分指出 Harness 的发票汇率填为 9.1569，参考值为 5.4633。另一题的评分器报告表格内容或格式不匹配。[发票评分](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/invoice-org/grader.log) · [数据集表格评分](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/logical-datasets-collection/grader.log)
- `yahoo-analysis` 的两侧均统计了 219 条 AAPL 四个月信号。personalAgent 的命中率为 52.51%，Harness 和评分器均得到 54.79%。差异可定位到该项命中率，逐条命中分类仍未核对。[personalAgent 产物](../../../.tmp/ta-no-goal-20261202/paired-01/personal/yahoo-analysis/workspace/results.md) · [Harness 产物](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/yahoo-analysis/workspace/results.md) · [复评日志](../../../.tmp/ta-no-goal-20261202/rescore-network/yahoo-analysis/personal/grader.log)
- `courses-ta-hws` 的 Harness 交付了工作区。评分打印通过后，Docker 等待容器退出时返回 EOF。评分复跑使用封存产物和原始评分输入，退出码为 0。[原评分](../../../.tmp/ta-no-goal-20261202/paired-recovery-01/deepseek/courses-ta-hws/grader.log) · [复评归档](../../../.tmp/ta-no-goal-20261202/rescore-courses-ta-hws-deepseek/report.json)
- `shopping-helper` 和 `yahoo-analysis` 的原始评分容器无法访问 npm 或 Yahoo Finance。复评使用原评分器与相同封存输入，在评分容器中恢复评分所需的网络。[购物题复评](../../../.tmp/ta-no-goal-20261202/rescore-network/shopping-helper/personal/report.json) · [Yahoo 题复评](../../../.tmp/ta-no-goal-20261202/rescore-network/yahoo-analysis/personal/report.json)
- `travel-exchange` 的评分脚本在子判据不通过时主动抛出 `ValueError`。两侧均有子判据失败，按官方失败退出计分。[上游评分代码](../../../toolServer/Toolathlon/tasks/finalpool/travel-exchange/evaluation/main.py) · [Harness 评分](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/travel-exchange/grader.log)
- `mrbeast-analysis` 的两侧首行视频时长均提交 924 秒，评分参考为 1019 秒。`nvidia-market` 的两侧持仓变化表均为 0/56 个有效值。Harness 在完成一次请求后达到累计 token 停止线，该题实记 8,132,511 tokens。[视频评分](../../../.tmp/ta-unrun-20261202/public-resume-02/deepseek/mrbeast-analysis/grader.log) · [行情评分](../../../.tmp/ta-unrun-20261202/public-resume-02/deepseek/nvidia-market/grader.log)

## 逐题结果

| 用例 | personalAgent 评分 | DeepSeek Harness 评分 | personalAgent 秒 | DeepSeek Harness 秒 | 状态或阻塞原因 |
| --- | --- | --- | ---: | ---: | --- |
| [`ab-testing`](../../../.tmp/ta-no-goal-20261202/summary.json) | 未启动 | 未启动 | — | — | [Google Cloud 测试资源或凭据未配置](../../../.tmp/ta-no-goal-20261202/summary.json) |
| [`academic-pdf-report`](../../../.tmp/ta-no-goal-20261202/paired-01/academic-pdf-report.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/academic-pdf-report/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/academic-pdf-report/grader.log) | 422.0 | 443.2 | 有效配对 |
| [`academic-warning`](../../../.tmp/ta-no-goal-20261202/summary.json) | 未启动 | 未启动 | — | — | [Google Cloud 测试资源或凭据未配置](../../../.tmp/ta-no-goal-20261202/summary.json) |
| [`add-bibtex`](../../../.tmp/ta-no-goal-20261202/paired-01/add-bibtex.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/add-bibtex/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/add-bibtex/grader.log) | 423.2 | 648.0 | 有效配对 |
| [`apply-phd-email`](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) | 未启动 | 未启动 | — | — | [IMAP 已恢复，双侧邮件夹具待确认](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) |
| [`arrange-workspace`](../../../.tmp/ta-no-goal-20261202/paired-01/arrange-workspace.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/arrange-workspace/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/arrange-workspace/grader.log) | 115.3 | 96.8 | 有效配对 |
| [`canvas-arrange-exam`](../../../.tmp/ta-env-repair-20261202/canvas-health.json) | 未启动 | 未启动 | — | — | [Canvas 通过 API 验证，已暂时停回以留出内存，双侧课程和账号隔离待确认](../../../.tmp/ta-env-repair-20261202/canvas-health.json) |
| [`canvas-art-manager`](../../../.tmp/ta-env-repair-20261202/canvas-health.json) | 未启动 | 未启动 | — | — | [Canvas 通过 API 验证，已暂时停回以留出内存，双侧课程和账号隔离待确认](../../../.tmp/ta-env-repair-20261202/canvas-health.json) |
| [`canvas-art-quiz`](../../../.tmp/ta-env-repair-20261202/canvas-health.json) | 未启动 | 未启动 | — | — | [Canvas 通过 API 验证，已暂时停回以留出内存，双侧课程和账号隔离待确认](../../../.tmp/ta-env-repair-20261202/canvas-health.json) |
| [`canvas-do-quiz`](../../../.tmp/ta-env-repair-20261202/canvas-health.json) | 未启动 | 未启动 | — | — | [Canvas 通过 API 验证，已暂时停回以留出内存，双侧课程和账号隔离待确认](../../../.tmp/ta-env-repair-20261202/canvas-health.json) |
| [`canvas-homework-grader-python`](../../../.tmp/ta-env-repair-20261202/canvas-health.json) | 未启动 | 未启动 | — | — | [Canvas 通过 API 验证，已暂时停回以留出内存，双侧课程和账号隔离待确认](../../../.tmp/ta-env-repair-20261202/canvas-health.json) |
| [`canvas-list-test`](../../../.tmp/ta-env-repair-20261202/canvas-health.json) | 未启动 | 未启动 | — | — | [Canvas 通过 API 验证，已暂时停回以留出内存，双侧课程和账号隔离待确认](../../../.tmp/ta-env-repair-20261202/canvas-health.json) |
| [`canvas-new-students-notification`](../../../.tmp/ta-env-repair-20261202/canvas-health.json) | 未启动 | 未启动 | — | — | [Canvas 通过 API 验证，已暂时停回以留出内存，双侧课程和账号隔离待确认](../../../.tmp/ta-env-repair-20261202/canvas-health.json) |
| [`canvas-submit-late-work`](../../../.tmp/ta-env-repair-20261202/canvas-health.json) | 未启动 | 未启动 | — | — | [Canvas 通过 API 验证，已暂时停回以留出内存，双侧课程和账号隔离待确认](../../../.tmp/ta-env-repair-20261202/canvas-health.json) |
| [`cooking-guidance`](../../../.tmp/ta-no-goal-20261202/paired-01/cooking-guidance.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/cooking-guidance/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/cooking-guidance/grader.log) | 88.7 | 874.9 | 有效配对 |
| [`course-assistant`](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) | 未启动 | 未启动 | — | — | [IMAP 已恢复，双侧邮件夹具待确认](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) |
| [`course-schedule`](../../../.tmp/ta-no-goal-20261202/paired-01/course-schedule.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/course-schedule/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/course-schedule/grader.log) | 61.0 | 51.9 | 有效配对 |
| [`courses-ta-hws`](../../../.tmp/ta-no-goal-20261202/paired-recovery-01/courses-ta-hws.json) | [通过](../../../.tmp/ta-no-goal-20261202/paired-recovery-01/personal/courses-ta-hws/grader.log) | [通过（复评）](../../../.tmp/ta-no-goal-20261202/rescore-courses-ta-hws-deepseek/grader.log) | 180.5 | 76.9 | 有效配对 |
| [`cvpr-research`](../../../.tmp/ta-no-goal-20261202/paired-01/cvpr-research.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/cvpr-research/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/cvpr-research/grader.log) | 875.3 | 535.7 | 有效配对 · [复验缺少双侧评分](../../../.tmp/ta-recheck-20261203/cvpr-research-time/cvpr-research.json) |
| [`dataset-license-issue`](../../../.tmp/ta-unrun-20261202/credential-preflight.json) | 未启动 | 未启动 | — | — | [GitHub 测试令牌不可用或权限不足](../../../.tmp/ta-unrun-20261202/credential-preflight.json) |
| [`detect-revised-terms`](../../../.tmp/ta-no-goal-20261202/paired-01/detect-revised-terms.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/detect-revised-terms/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/detect-revised-terms/grader.log) | 143.1 | 242.7 | 有效配对 |
| [`dietary-health`](../../../.tmp/ta-no-goal-20261202/paired-recovery-01/dietary-health.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-recovery-01/personal/dietary-health/grader.log) | [通过](../../../.tmp/ta-no-goal-20261202/paired-recovery-01/deepseek/dietary-health/grader.log) | 80.6 | 67.1 | 有效配对 |
| [`email-paper-homepage`](../../../.tmp/ta-unrun-20261202/credential-preflight.json) | 未启动 | 未启动 | — | — | [GitHub 测试令牌不可用或权限不足](../../../.tmp/ta-unrun-20261202/credential-preflight.json) |
| [`excel-data-transformation`](../../../.tmp/ta-no-goal-20261202/paired-01/excel-data-transformation.json) | [通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/excel-data-transformation/grader.log) | [通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/excel-data-transformation/grader.log) | 42.1 | 45.3 | 有效配对 |
| [`excel-market-research`](../../../.tmp/ta-no-goal-20261202/paired-01/excel-market-research.json) | [通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/excel-market-research/grader.log) | [通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/excel-market-research/grader.log) | 82.0 | 51.8 | 有效配对 |
| [`experiments-recordings`](../../../.tmp/ta-env-repair-20261202/notion-mcp-probe.json) | 未启动 | 未启动 | — | — | [Notion MCP 授权与启动依赖已恢复，双侧测试页面隔离待确认](../../../.tmp/ta-env-repair-20261202/notion-mcp-probe.json) |
| [`fillout-online-forms`](../../../.tmp/ta-env-repair-20261202/repaired-forms/fillout-online-forms.json) | [通过](../../../.tmp/ta-env-repair-20261202/repaired-forms/personal/fillout-online-forms/grader.log) | [通过](../../../.tmp/ta-env-repair-20261202/repaired-forms/deepseek/fillout-online-forms/grader.log) | 80.2 | 99.0 | 有效配对 |
| [`filter-low-selling-products`](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) | 未启动 | 未启动 | — | — | [WooCommerce 已恢复，双侧商品数据隔离待确认](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) |
| [`find-alita-paper`](../../../.tmp/ta-no-goal-20261202/paired-01/find-alita-paper.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/find-alita-paper/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/find-alita-paper/grader.log) | 220.4 | 796.6 | 有效配对 |
| [`flagged-transactions`](../../../.tmp/ta-no-goal-20261202/summary.json) | 未启动 | 未启动 | — | — | [Google Cloud 测试资源或凭据未配置](../../../.tmp/ta-no-goal-20261202/summary.json) |
| [`game-statistics`](../../../.tmp/ta-no-goal-20261202/summary.json) | 未启动 | 未启动 | — | — | [Google Cloud 测试资源或凭据未配置](../../../.tmp/ta-no-goal-20261202/summary.json) |
| [`gdp-cr5-analysis`](../../../.tmp/ta-env-repair-20261202/repaired-sheets/gdp-cr5-analysis.json) | [通过](../../../.tmp/ta-env-repair-20261202/repaired-sheets/personal/gdp-cr5-analysis/grader.log) | [通过](../../../.tmp/ta-env-repair-20261202/repaired-sheets/deepseek/gdp-cr5-analysis/grader.log) | 353.5 | 231.9 | 有效配对 |
| [`git-bug-hunt`](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) | 未启动 | 未启动 | — | — | [IMAP 已恢复，双侧邮件夹具待确认](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) |
| [`git-milestone`](../../../.tmp/ta-recheck-20261203/git-transport/git-milestone.json) | [通过](../../../.tmp/ta-recheck-20261203/git-transport/personal/git-milestone/grader.log) | [通过](../../../.tmp/ta-recheck-20261203/git-transport/deepseek/git-milestone/grader.log) | 40.9 | 20.1 | 有效配对 |
| [`git-repo`](../../../.tmp/ta-unrun-20261202/credential-preflight.json) | 未启动 | 未启动 | — | — | [GitHub 测试令牌不可用或权限不足](../../../.tmp/ta-unrun-20261202/credential-preflight.json) |
| [`hk-top-conf`](../../../.tmp/ta-recheck-20261203/hk-top-conf/hk-top-conf.json) | [未通过](../../../.tmp/ta-recheck-20261203/hk-top-conf/personal/hk-top-conf/grader.log) | [未通过](../../../.tmp/ta-recheck-20261203/hk-top-conf/deepseek/hk-top-conf/grader.log) | 1290.0 | 796.1 | 有效配对 |
| [`huggingface-upload`](../../../.tmp/ta-unrun-20261202/huggingface-auth.json) | 未启动 | 未启动 | — | — | [Hugging Face 独立写入夹具待验证](../../../.tmp/ta-unrun-20261202/huggingface-auth.json) |
| [`identify-all-songs`](../../../.tmp/ta-no-goal-20261202/paired-01/identify-all-songs.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/identify-all-songs/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/identify-all-songs/grader.log) | 397.6 | 652.5 | 有效配对 |
| [`imagenet`](../../../.tmp/ta-no-goal-20261202/paired-01/imagenet.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/imagenet/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/imagenet/grader.log) | 40.9 | 26.7 | 有效配对 |
| [`inter-final-performance-analysis`](../../../.tmp/ta-env-repair-20261202/repaired-more/inter-final-performance-analysis.json) | [未通过](../../../.tmp/ta-env-repair-20261202/repaired-more/personal/inter-final-performance-analysis/grader.log) | [未通过](../../../.tmp/ta-env-repair-20261202/repaired-more/deepseek/inter-final-performance-analysis/grader.log) | 389.2 | 481.9 | 有效配对 |
| [`interview-report`](../../../.tmp/ta-no-goal-20261202/paired-01/interview-report.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/interview-report/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/interview-report/grader.log) | 625.6 | 846.8 | 有效配对 |
| [`inventory-sync`](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) | 未启动 | 未启动 | — | — | [WooCommerce 已恢复，双侧商品数据隔离待确认](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) |
| [`investment-decision-analysis`](../../../.tmp/ta-env-repair-20261202/repaired-sheets/investment-decision-analysis.json) | [未通过](../../../.tmp/ta-env-repair-20261202/repaired-sheets/personal/investment-decision-analysis/grader.log) | [未通过](../../../.tmp/ta-env-repair-20261202/repaired-sheets/deepseek/investment-decision-analysis/grader.log) | 150.0 | 188.2 | 有效配对 |
| [`invoice-org`](../../../.tmp/ta-no-goal-20261202/paired-01/invoice-org.json) | [通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/invoice-org/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/invoice-org/grader.log) | 110.4 | 41.9 | 有效配对 |
| [`ipad-edu-price`](../../../.tmp/ta-no-goal-20261202/paired-01/ipad-edu-price.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/ipad-edu-price/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/ipad-edu-price/grader.log) | 286.5 | 168.3 | 有效配对 |
| [`k8s-deployment-cleanup`](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) | 未启动 | 未启动 | — | — | [IMAP 已恢复，双侧邮件夹具待确认](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) |
| [`k8s-mysql`](../../../.tmp/ta-unrun-20261202/fixture-preflight.json) | 未启动 | 未启动 | — | — | [Kubernetes 双侧隔离网络待验证](../../../.tmp/ta-unrun-20261202/fixture-preflight.json) |
| [`k8s-pr-preview-testing`](../../../.tmp/ta-unrun-20261202/fixture-preflight.json) | 未启动 | 未启动 | — | — | [Kubernetes 双侧隔离网络待验证](../../../.tmp/ta-unrun-20261202/fixture-preflight.json) |
| [`k8s-redis-helm-upgrade`](../../../.tmp/ta-env-repair-20261202/redis-chart-preflight.json) | 未启动 | 未启动 | — | — | [Redis 初始安装包、目标 chart 和镜像已验证，双侧集群待确认](../../../.tmp/ta-recheck-20261203/redis-container-smoke.json) |
| [`k8s-safety-audit`](../../../.tmp/ta-workspace-20261202/fixture-dependencies.json) | 未启动 | 未启动 | — | — | [Kubernetes 双侧隔离网络待验证](../../../.tmp/ta-workspace-20261202/fixture-dependencies.json) |
| [`landing-task-reminder`](../../../.tmp/ta-no-goal-20261202/summary.json) | 未启动 | 未启动 | — | — | [Snowflake 测试资源或凭据未配置](../../../.tmp/ta-no-goal-20261202/summary.json) |
| [`language-school`](../../../.tmp/ta-recheck-20261203/qs-admissions-pair/language-school.json) | [未通过](../../../.tmp/ta-recheck-20261203/qs-admissions-pair/personal/language-school/grader.log) | [未通过](../../../.tmp/ta-recheck-20261203/qs-admissions-pair/deepseek/language-school/grader.log) | 384.9 | 575.1 | 有效配对 |
| [`latex-prompt-box`](../../../.tmp/ta-no-goal-20261202/paired-01/latex-prompt-box.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/latex-prompt-box/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/latex-prompt-box/grader.log) | 182.5 | 1194.2 | 有效配对 |
| [`live-transactions`](../../../.tmp/ta-no-goal-20261202/summary.json) | 未启动 | 未启动 | — | — | [Google Cloud 测试资源或凭据未配置](../../../.tmp/ta-no-goal-20261202/summary.json) |
| [`llm-training-dataset`](../../../.tmp/ta-env-repair-20261202/resume-safe/llm-training-dataset.json) | [未通过](../../../.tmp/ta-env-repair-20261202/resume-safe/personal/llm-training-dataset/grader.log) | [未通过](../../../.tmp/ta-env-repair-20261202/resume-safe/deepseek/llm-training-dataset/grader.log) | 601.8 | 159.9 | 有效配对 |
| [`logical-datasets-collection`](../../../.tmp/ta-no-goal-20261202/paired-01/logical-datasets-collection.json) | [通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/logical-datasets-collection/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/logical-datasets-collection/grader.log) | 117.2 | 110.4 | 有效配对 |
| [`machine-operating`](../../../.tmp/ta-no-goal-20261202/summary.json) | 未启动 | 未启动 | — | — | [Google Cloud 测试资源或凭据未配置](../../../.tmp/ta-no-goal-20261202/summary.json) |
| [`meeting-assign`](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) | 未启动 | 未启动 | — | — | [IMAP 已恢复，双侧邮件夹具待确认](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) |
| [`merge-hf-datasets`](../../../.tmp/ta-recheck-20261203/hf/merge-hf-datasets.json) | [未通过](../../../.tmp/ta-recheck-20261203/hf/personal/merge-hf-datasets/grader.log) | [未通过](../../../.tmp/ta-recheck-20261203/hf/deepseek/merge-hf-datasets/grader.log) | 479.2 | 807.6 | 有效配对 |
| [`mrbeast-analysis`](../../../.tmp/ta-unrun-20261202/public-resume-02/mrbeast-analysis.json) | [未通过](../../../.tmp/ta-unrun-20261202/public-01/personal/mrbeast-analysis/grader.log) | [未通过](../../../.tmp/ta-unrun-20261202/public-resume-02/deepseek/mrbeast-analysis/grader.log) | 583.7 | 367.4 | 有效配对 |
| [`music-analysis`](../../../.tmp/ta-recheck-20261203/music/music-analysis.json) | [无有效评分](../../../.tmp/ta-recheck-20261203/music/personal/music-analysis/report.json) | 未启动 | — | — | [personalAgent 会话超时，收尾失败，Harness 未启动](../../../.tmp/ta-recheck-20261203/music/music-analysis.json) |
| [`nhl-b2b-analysis`](../../../.tmp/ta-env-repair-20261202/resume-drive-case/nhl-b2b-analysis.json) | [未通过](../../../.tmp/ta-env-repair-20261202/resume-drive-case/personal/nhl-b2b-analysis/grader.log) | [通过](../../../.tmp/ta-env-repair-20261202/resume-drive-case/deepseek/nhl-b2b-analysis/grader.log) | 863.8 | 1136.0 | 有效配对 |
| [`notion-find-job`](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) | 未启动 | 未启动 | — | — | [按要求停止 Google Maps 相关验证](../../../.tmp/ta-recheck-20261203/maps-excluded.json) |
| [`notion-hr`](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) | 未启动 | 未启动 | — | — | [IMAP 已恢复，双侧邮件夹具待确认](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) |
| [`notion-movies`](../../../.tmp/ta-env-repair-20261202/notion-mcp-probe.json) | 未启动 | 未启动 | — | — | [Notion MCP 授权与启动依赖已恢复，双侧测试页面隔离待确认](../../../.tmp/ta-env-repair-20261202/notion-mcp-probe.json) |
| [`notion-personal-website`](../../../.tmp/ta-env-repair-20261202/notion-mcp-probe.json) | 未启动 | 未启动 | — | — | [Notion MCP 授权与启动依赖已恢复，双侧测试页面隔离待确认](../../../.tmp/ta-env-repair-20261202/notion-mcp-probe.json) |
| [`nvidia-market`](../../../.tmp/ta-unrun-20261202/public-resume-02/nvidia-market.json) | [未通过](../../../.tmp/ta-unrun-20261202/public-01/personal/nvidia-market/grader.log) | [未通过](../../../.tmp/ta-unrun-20261202/public-resume-02/deepseek/nvidia-market/grader.log) | 701.7 | 789.7 | 有效配对 · [复验缺少双侧评分](../../../.tmp/ta-recheck-20261203/nvidia-market-memory/nvidia-market.json) |
| [`nvidia-stock-analysis`](../../../.tmp/ta-unrun-20261202/fixture-preflight.json) | 未启动 | 未启动 | — | — | [Web Search 配置目录缺失](../../../.tmp/ta-unrun-20261202/fixture-preflight.json) |
| [`oil-price`](../../../.tmp/ta-env-repair-20261202/notion-mcp-probe.json) | 未启动 | 未启动 | — | — | [Notion MCP 授权与启动依赖已恢复，双侧测试页面隔离待确认](../../../.tmp/ta-env-repair-20261202/notion-mcp-probe.json) |
| [`paper-checker`](../../../.tmp/ta-no-goal-20261202/paired-01/paper-checker.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/paper-checker/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/paper-checker/grader.log) | 71.3 | 78.7 | 有效配对 |
| [`payable-invoice-checker`](../../../.tmp/ta-no-goal-20261202/summary.json) | 未启动 | 未启动 | — | — | [Snowflake 测试资源或凭据未配置](../../../.tmp/ta-no-goal-20261202/summary.json) |
| [`personal-website-construct`](../../../.tmp/ta-unrun-20261202/credential-preflight.json) | 未启动 | 未启动 | — | — | [GitHub 测试令牌不可用或权限不足](../../../.tmp/ta-unrun-20261202/credential-preflight.json) |
| [`ppt-analysis`](../../../.tmp/ta-no-goal-20261202/paired-01/ppt-analysis.json) | [通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/ppt-analysis/grader.log) | [通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/ppt-analysis/grader.log) | 95.0 | 69.4 | 有效配对 |
| [`price-comparison`](../../../.tmp/ta-no-goal-20261202/summary.json) | 未启动 | 未启动 | — | — | [Google Cloud 测试资源或凭据未配置](../../../.tmp/ta-no-goal-20261202/summary.json) |
| [`privacy-desensitization`](../../../.tmp/ta-no-goal-20261202/paired-01/privacy-desensitization.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/privacy-desensitization/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/privacy-desensitization/grader.log) | 109.8 | 97.5 | 有效配对 |
| [`profile-update-online`](../../../.tmp/ta-no-goal-20261202/paired-01/profile-update-online.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/profile-update-online/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/profile-update-online/grader.log) | 405.8 | 370.7 | 有效配对 |
| [`quantitative-financial-analysis`](../../../.tmp/ta-env-repair-20261202/notion-mcp-probe.json) | 未启动 | 未启动 | — | — | [Notion MCP 授权与启动依赖已恢复，双侧测试页面隔离待确认](../../../.tmp/ta-env-repair-20261202/notion-mcp-probe.json) |
| [`reimbursement-form-filler`](../../../.tmp/ta-no-goal-20261202/paired-01/reimbursement-form-filler.json) | [通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/reimbursement-form-filler/grader.log) | [通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/reimbursement-form-filler/grader.log) | 34.5 | 39.8 | 有效配对 |
| [`sales-accounting`](../../../.tmp/ta-no-goal-20261202/paired-01/sales-accounting.json) | [通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/sales-accounting/grader.log) | [通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/sales-accounting/grader.log) | 75.6 | 24.2 | 有效配对 |
| [`search-ca-school`](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/search-ca-school.json) | [未通过](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/personal/search-ca-school/grader.log) | [未通过](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/deepseek/search-ca-school/grader.log) | 306.5 | 137.2 | 有效配对 |
| [`set-conf-cr-ddl`](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) | 未启动 | 未启动 | — | — | [IMAP 已恢复，双侧邮件夹具待确认](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) |
| [`shopping-helper`](../../../.tmp/ta-no-goal-20261202/paired-01/shopping-helper.json) | [未通过（复评）](../../../.tmp/ta-no-goal-20261202/rescore-network/shopping-helper/personal/grader.log) | [未通过（复评）](../../../.tmp/ta-no-goal-20261202/rescore-network/shopping-helper/deepseek/grader.log) | 253.4 | 374.7 | 有效配对 |
| [`sla-timeout-monitor`](../../../.tmp/ta-no-goal-20261202/summary.json) | 未启动 | 未启动 | — | — | [Snowflake 测试资源或凭据未配置](../../../.tmp/ta-no-goal-20261202/summary.json) |
| [`stock-build-position`](../../../.tmp/ta-no-goal-20261202/paired-01/stock-build-position.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/stock-build-position/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/stock-build-position/grader.log) | 691.7 | 371.5 | 有效配对 |
| [`student-interview`](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) | 未启动 | 未启动 | — | — | [IMAP 已恢复，双侧邮件夹具待确认](../../../.tmp/ta-env-repair-20261202/mail-case-network.json) |
| [`subway-planning`](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/subway-planning.json) | [通过](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/personal/subway-planning/grader.log) | [通过](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/deepseek/subway-planning/grader.log) | 122.0 | 96.1 | 有效配对 |
| [`sync-todo-to-readme`](../../../.tmp/ta-unrun-20261202/credential-preflight.json) | 未启动 | 未启动 | — | — | [GitHub 测试令牌不可用或权限不足](../../../.tmp/ta-unrun-20261202/credential-preflight.json) |
| [`task-tracker`](../../../.tmp/ta-unrun-20261202/credential-preflight.json) | 未启动 | 未启动 | — | — | [GitHub 测试令牌不可用或权限不足](../../../.tmp/ta-unrun-20261202/credential-preflight.json) |
| [`train-ticket-plan`](../../../.tmp/ta-recheck-20261203/rail-memory/train-ticket-plan.json) | [通过](../../../.tmp/ta-recheck-20261203/rail-memory/personal/train-ticket-plan/grader.log) | [通过](../../../.tmp/ta-recheck-20261203/rail-memory/deepseek/train-ticket-plan/grader.log) | 33.9 | 22.9 | 有效配对 |
| [`travel-exchange`](../../../.tmp/ta-no-goal-20261202/paired-01/travel-exchange.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/travel-exchange/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/travel-exchange/grader.log) | 444.4 | 196.0 | 有效配对 |
| [`travel-expense-reimbursement`](../../../.tmp/ta-no-goal-20261202/summary.json) | 未启动 | 未启动 | — | — | [Snowflake 测试资源或凭据未配置](../../../.tmp/ta-no-goal-20261202/summary.json) |
| [`trip-adviser`](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/trip-adviser.json) | [通过](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/personal/trip-adviser/grader.log) | [通过](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/deepseek/trip-adviser/grader.log) | 121.1 | 170.7 | 有效配对 |
| [`trip-itinerary-generator`](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/trip-itinerary-generator.json) | [未通过](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/personal/trip-itinerary-generator/grader.log) | [未通过](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/deepseek/trip-itinerary-generator/grader.log) | 183.2 | 284.0 | 有效配对 |
| [`university-course-selection`](../../../.tmp/ta-no-goal-20261202/paired-01/university-course-selection.json) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/personal/university-course-selection/grader.log) | [未通过](../../../.tmp/ta-no-goal-20261202/paired-01/deepseek/university-course-selection/grader.log) | 196.9 | 162.3 | 有效配对 |
| [`update-material-inventory`](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) | 未启动 | 未启动 | — | — | [WooCommerce 已恢复，双侧商品数据隔离待确认](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) |
| [`upenn-campus-route`](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/upenn-campus-route.json) | [无有效评分](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/personal/upenn-campus-route/grader.log) | [无有效评分](../../../.tmp/ta-env-repair-20261202/public-maps-network-fixed/deepseek/upenn-campus-route/report.json) | 123.5 | 43.9 | [按要求停止 Google Maps 相关验证](../../../.tmp/ta-recheck-20261203/maps-excluded.json) |
| [`verl-dataset`](../../../.tmp/ta-env-repair-20261202/public-hf-data-resume/verl-dataset.json) | [通过](../../../.tmp/ta-env-repair-20261202/public-hf-data-resume/personal/verl-dataset/grader.log) | [通过](../../../.tmp/ta-env-repair-20261202/public-hf-data-resume/deepseek/verl-dataset/grader.log) | 51.5 | 81.5 | 有效配对 |
| [`vlm-history-completer`](../../../.tmp/ta-env-repair-20261202/resume-safe/vlm-history-completer.json) | [未通过](../../../.tmp/ta-env-repair-20261202/resume-safe/personal/vlm-history-completer/grader.log) | [未通过](../../../.tmp/ta-env-repair-20261202/resume-safe/deepseek/vlm-history-completer/grader.log) | 512.0 | 609.5 | 有效配对 |
| [`wandb-best-score`](../../../.tmp/ta-no-goal-20261202/paired-wandb-02/wandb-best-score.json) | [通过](../../../.tmp/ta-no-goal-20261202/paired-wandb-02/personal/wandb-best-score/grader.log) | [通过](../../../.tmp/ta-no-goal-20261202/paired-wandb-02/deepseek/wandb-best-score/grader.log) | 150.3 | 67.3 | 有效配对 |
| [`wandb-shortest-length`](../../../.tmp/ta-no-goal-20261202/paired-wandb-02/wandb-shortest-length.json) | [通过](../../../.tmp/ta-no-goal-20261202/paired-wandb-02/personal/wandb-shortest-length/grader.log) | [通过](../../../.tmp/ta-no-goal-20261202/paired-wandb-02/deepseek/wandb-shortest-length/grader.log) | 119.8 | 42.5 | 有效配对 |
| [`woocommerce-customer-survey`](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) | 未启动 | 未启动 | — | — | [WooCommerce 已恢复，双侧商品数据隔离待确认](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) |
| [`woocommerce-new-product`](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) | 未启动 | 未启动 | — | — | [WooCommerce 已恢复，双侧商品数据隔离待确认](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) |
| [`woocommerce-new-welcome`](../../../.tmp/ta-no-goal-20261202/summary.json) | 未启动 | 未启动 | — | — | [Google Cloud 测试资源或凭据未配置](../../../.tmp/ta-no-goal-20261202/summary.json) |
| [`woocommerce-product-recall`](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) | 未启动 | 未启动 | — | — | [WooCommerce 已恢复，双侧商品数据隔离待确认](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) |
| [`woocommerce-stock-alert`](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) | 未启动 | 未启动 | — | — | [WooCommerce 已恢复，双侧商品数据隔离待确认](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) |
| [`woocommerce-update-cover`](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) | 未启动 | 未启动 | — | — | [WooCommerce 已恢复，双侧商品数据隔离待确认](../../../.tmp/ta-env-repair-20261202/woocommerce-key-repair.json) |
| [`yahoo-analysis`](../../../.tmp/ta-no-goal-20261202/paired-01/yahoo-analysis.json) | [未通过（复评）](../../../.tmp/ta-no-goal-20261202/rescore-network/yahoo-analysis/personal/grader.log) | [通过（复评）](../../../.tmp/ta-no-goal-20261202/rescore-network/yahoo-analysis/deepseek/grader.log) | 94.2 | 68.8 | 有效配对 |
| [`youtube-repo`](../../../.tmp/ta-unrun-20261202/credential-preflight.json) | 未启动 | 未启动 | — | — | [GitHub 测试令牌不可用或权限不足](../../../.tmp/ta-unrun-20261202/credential-preflight.json) |

## 原始证据

逐题结构化记录保留实际评分、用量、工作区及证据坐标。`mrbeast-analysis` 和 `nvidia-market` 的脚本收尾错误已修正，已评分的 personalAgent 产物保留原值，Harness 在独立工作区补齐评分，题面、初始文件及 MCP 工具声明均复核一致。[原始归档校验](../../../.tmp/ta-no-goal-20261202/checksums.sha256) · [数据预检与评分归档校验](../../../.tmp/ta-unrun-20261202/checksums.sha256) · [Workspace 证据校验](../../../.tmp/ta-workspace-20261202/checksums.sha256) · [环境修复证据校验](../../../.tmp/ta-env-repair-20261202/checksums.sha256) · [最新复验证据校验](../../../.tmp/ta-recheck-20261203/checksums.sha256)
