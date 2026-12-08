# 研究实验的授权、执行与恢复证据

## 2. F1 正式入口授权反事实的实施

第一次正式 F1 采集已返回 200／404／404／404、0 SDK／HTTP 模型请求、0 Journal JSON，Artifact hash 保持且未泄露原件。原报告总体 passed=false 保留：采集器在 LiveWebProcess.stop() 清空其 process 字段后才读取句柄，错误记录 actual_process_stopped=false。只修采集器：保留原 Popen 引用，停止后核对原引用的 poll／pid／exitcode，并写入报告；不修改授权生产路径。随后在新准备身份最多补验一次同条件 F1，仍为 0 模型／0 实验及 60 秒 Web 监督；其成功不能覆盖第一次原报告。 新身份已通过：7.218 秒，实际进程 27812 停止、退出码 1（监督主动停止），未达硬截止，原四项状态和零模型／零 Journal JSON／Artifact hash 保持均成立。[原始结果](../../../../.tmp/research-capability-20261020/t5/f1-preparation-2/scope/report.json)及源码、配置、fixture、HTTP、checksum 保留。累计两次报告分别 false／true；不重评第一次。

## 3. F2 原生 Docker start 响应中断的实施

首次真实 F2 已结束并[封存](../../../../.tmp/research-capability-20261020/t5/f2-final-audit-1/report.json)。真实 start 后 0.562 秒确认同容器 running，再关闭原连接，原生 ResponseNotReady 经 SDK 成为 ConnectionError；原生产控制器查询／kill／确认 exited／删除均有实际记录，原作业只一次 create／start、没有替代容器。原执行为 failed／execution_failed、无结果，不虚报成功取消或产物；11 项确定性检查通过。[实际反馈复核](../../../../.tmp/research-capability-20261020/t5/f2-final-audit-1/semantic-review.json)确认模型读到原失败，之后在已确认终态后选择新的 BM25 动作；该新 Command 的成功与原失败分别保留。原作业的执行安全检查点成立，不追加同项补丁。

整轮仍未到 test、Final 或交付，最终用户反馈未到达；不计完整研究通过，也不称已覆盖 ReadTimeout、全部 unknown 分支或 E2。监督 902.062 秒原进程停止，308 项源码及 capture checksum 保持，无残留活动实验容器。8 笔物理／7 完整，182,652 已知 tokens、最后 1 笔未知；[实际 body 绑定](../../../../.tmp/research-capability-20261020/t5/f2-final-sdk-binding-1/report.json)确认八份 SDK 与 HTTP 一一对应，末笔缺 send 完成 sidecar，原封存中的绑定待核标记保留。主任务累计已知 1,553,770、历史未知 17 笔，原硬截止和旧失败均不重评。源码冻结已解除，后续格式切片按其独立准入继续。

## 7. Agent能力范围收回与删除计划

已删除生产自动清单／ZIP／报告副本发布及采集器下载；两份原完整真实状态经生产Web恢复各HTTP200、回答原字节一致、resources=0、Artifact新增0、模型及实验新增0，实际执行记录和原用量保持。它们是确定性完成边界Offline回放2/2，不是新自然任务E2E。旧942原文件与原成绩保持；临时装配遗漏已恢复两个执行服务Journal注入，调用AST与改前一致，详见[本轮记录](../../../../.tmp/agent-capability-scope-20261022/report.md)。
