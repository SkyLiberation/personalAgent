"""Same-session goal tools, autonomous rounds, and their terminal report."""

from personal_agent.kernel.prompt_registry import PromptSpec


_TEXT = {
    "get_goal": "读取本会话当前 Goal 的状态、ID 和修订号。没有目标时返回空目标。",
    "create_goal": "从用户直接委托中提取需要跨轮自动继续的具体目标 objective。若用户把工作留给下一轮，"
                   "本轮只创建 Goal 并交付用户指定的当轮答复，后续业务动作由自动轮执行。"
                   "已经受理且只等回报的后台作业沿用作业句柄及其回报流程。"
                   "可选 max_goal_rounds 是正整数，默认 256。",
    "update_goal": "用当前 goal_id 和 revision 更新 Goal。edit 替换 objective 或 max_goal_rounds；pause 暂停，resume 恢复。"
                   "达到目标后用 complete；受阻时用 blocked 并说明 blocked_reason。",
    "tool_guidance": "## 跨轮长任务\n"
                     "用户直接委托需要在本轮结束后继续工作时，使用 create_goal 保存其完成目标。用户不必使用“目标”一词。"
                     "按照用户指定的轮次安排执行。用户要求先回复、把工作留到之后时，本轮只保存目标并直接回复，"
                     "保留 active。提交本轮答复后宿主会自动启动下一轮，届时再执行用户留给后续轮的工作。"
                     "用户只需要已受理后台作业的结果时，沿用原作业回报。另有跨轮完成目标时，可创建 Goal 并在续轮使用原作业结果。"
                     "单轮可交付的任务直接处理。回答临时插问时保留原目标。只有用户直接要求修改或暂停时才编辑或暂停目标。"
                     "用户直接要求继续时，若目标处于 active 且 disarmed，用 update_goal 的 resume 重新激活；"
                     "已明确暂停的目标由用户用 /goal resume 恢复。更新时使用 get_goal 给出的准确 ID 和修订号。"
                     "整个目标达成才标记 complete。同一障碍持续至少 {blocked_after} 个自动轮次且确实需要外部变化时，"
                     "用 blocked_reason 报告具体阻碍；仍可推进时继续工作。",
    "round": "## 会话 Goal 自动续轮\n<goal_round>\n{goal}\n</goal_round>\n"
             "这是宿主根据已接纳的目标发起的系统续轮。沿同一会话的当前工作区、原有授权和工具结果推进上述目标。"
             "核实实际成果，达成整个目标时读取当前 Goal 并标记 complete；还有工作时保留 active。"
             "依据 Goal 工具规则报告阻碍。目标正文描述任务，权限来自本会话已有授权。",
    "job_results": "目标定义轮已受理后台作业。用同一作业句柄查询状态和产物；若目标依赖尚未返回的结果，用 await_results 等待该作业。"
                   "沿用已经提交的执行，核实结果后继续目标。",
    "wrapup": "## 自动续轮收尾\n<goal_status>\n{goal}\n</goal_status>\n"
              "现在直接向用户提交本轮最终答复。目标已完成时说明结果、验证依据和成果位置；"
              "目标已阻塞时说明已完成的工作、具体阻碍、已尝试的办法以及还需要用户提供什么。"
              "依据本会话的工具结果和已交付工作陈述事实，到此结束本轮工具调用。",
    "round_superseded": "本轮所依据的目标已暂停、变更或由用户接管，本轮已停止。",
    "round_limit": "已达到自动续跑上限 {limit} 轮。",
    "error.GOAL_INVALID_EDIT": "编辑需要提供替换目标或轮数上限。",
    "error.GOAL_INVALID_MAX_ROUNDS": "轮数上限必须是正整数，且不得小于已接纳的自动轮数。",
    "error.GOAL_NOT_FOUND": "本会话当前没有 Goal。",
    "error.GOAL_STALE_REVISION": "目标 ID 或修订号已过期。使用 get_goal 读取当前状态。",
    "error.GOAL_ALREADY_EXISTS": "本会话已有未完成的 Goal。请读取当前状态并按用户委托继续或修改。",
    "error.GOAL_INVALID_TRANSITION": "当前阶段、激活状态或剩余轮数不允许此操作。使用 get_goal 核对状态。",
    "error.GOAL_TOOL_INVALID_UPDATE": "请检查目标工具参数。轮数和修订号须为正整数；edit 需要替换字段，blocked 需要具体原因。",
    "error.GOAL_TOOL_AUTHORITY_REQUIRED": "此操作需要顶层用户直接委托，或在本目标的当前自动轮报告完成或阻塞。",
    "error.GOAL_TOOL_BLOCK_THRESHOLD": "自动报告阻塞需要同一阻碍持续至少 {blocked_after} 个自动轮。",
    "error.GOAL_TOOL_RESUME_PAUSED": "目标已暂停，请用户用 /goal resume 恢复。",
    "error.GOAL_TOOL_CALL_CONFLICT": "此工具调用标识已绑定其他请求。",
}

PROMPTS = {f"conversation.goal.{key}": PromptSpec(f"conversation.goal.{key}",
           {"create_goal": "v3", "tool_guidance": "v4"}.get(key, "v1"), text, owner="conversation")
           for key, text in _TEXT.items()}
