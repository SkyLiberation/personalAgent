# ADR 0064 可继续的子会话与后台结果

## 背景

同步委派把父 Conversation 锁在远端轮询里。MS-Eval 的正式入口也缺少能独立写入两份成果的本地子会话。后台 Bash 还需要在原 HTTP 响应返回后交回结果。[基线、范围与验收](../optimization/to_verify/continuable-agents-and-background-results.md)

## 决定

本地子会话、每次激活和 Bash 作业各持有自己的执行状态。子激活在 PostgreSQL 领取与结算，后台 Bash 在独立 SQLite 记录冻结命令、领取状态和结果。源库结算同时保留待投递结果。Conversation Journal 按结果版本去重，并原子提交下一次模型步骤与领取记录。Web 进程定期扫描持久记录，在原任务权限与会话锁内续跑。

子激活先在 PostgreSQL 提交待接纳意图，再以原激活 ID 在 Journal 预留额度。两步之间中断时，驱动器从已登记意图补齐接纳。只有接纳提交后才能领取执行。

子级只读取明确授予的原件。部署登记可核实目标的写工具，Gateway 按子会话、当前激活及规范化文件路径检查唯一写者。后台 Bash 仅用于独立、可停止的原生 Linux 沙箱。两者共用根任务额度和截止时间。父级交付仍由原 Conversation 的核验和完成路径决定。

## 取舍与撤回

Web 阶段回执结束本次 HTTP 响应，Journal 保留原轮和原任务，最终结果回到同一会话。关闭的任务只登记迟到结果。外部 A2A 提交不明时按原键查证。Bash 派发不明时只对账原命令。关闭、重投和越权判据见 [Spec](../optimization/to_verify/continuable-agents-and-background-results.md)。

版本使用新数据目录与数据库。撤回时恢复旧版本及其独立存储。
