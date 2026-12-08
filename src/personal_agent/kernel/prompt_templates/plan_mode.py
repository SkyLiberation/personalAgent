"""Prompts for a user's approval before implementation."""

from personal_agent.kernel.prompt_registry import PromptSpec


PROMPTS = {
    f"conversation.plan_mode.{name}": PromptSpec(name=f"conversation.plan_mode.{name}", version="v1", owner="conversation",
                                                template=template)
    for name, template in {
        "exit.description": "当前任务在规划模式时，用 plan 提交一份完整 Markdown 方案，写明范围、已核实的依据、实施方法和预期交付。引用当前已有方案时只传原方案的 plan_id 与 revision。请在本步结束后等待用户决定。",
        "exit.unavailable": "当前任务没有可送审的活动规划。根据用户当前要求继续工作或交付文字方案。",
        "exit.required": "请使用 exit_plan_mode 提交完整方案。当前正在等待用户决定是否实施。",
        "active": "## 规划阶段\n当前任务的实施须由用户批准。可以调用声明中标记为规划安全的工具来补齐依据。完成调查后用 exit_plan_mode 送审完整方案。用户要求修改时依据当前版本与反馈修订；Todo 留到实施阶段。",
        "no_channel": "## 规划阶段\n用户要求先批准方案。本入口无法接收正式审批。只进行规划安全的调查，然后交付完整文字方案，说明可在 Web 会话提交正式审阅。",
        "channel_required": "可在 Web 会话开启正式方案审阅。",
        "entry_refused": "当前任务不能进入事前方案审阅。请保留已经产生的执行事实，并说明限制。",
        "restriction_alone": "请先单独提交只读或暂停限制，再根据生效的限制选择后续动作。",
        "review_context": "## 当前方案和审阅决定\n以下 JSON 保存已提交的方案版本和用户反馈。按决定恢复同一任务。\n{review}",
    }.items()
}
