"""English resources for goal tools and automatic conversation turns."""

from personal_agent.kernel.prompt_registry import PromptTranslation


_TEXT = {
    "get_goal": "Read the current session goal, including the exact ID and revision for updates.",
    "create_goal": "Save the concrete objective of a direct human request that requires automatic continuation "
                   "across turns. When the user assigns work to a later turn, create the goal and deliver the requested "
                   "current-turn reply. Perform the deferred work in the automatic turn. For an accepted background job "
                   "that only needs a result report, rely on its job handle and delivery flow. Optional max_goal_rounds defaults to 256.",
    "update_goal": "Update the exact goal_id and revision. Use edit to replace objective or max_goal_rounds, "
                   "pause to pause and resume to rearm. Use complete upon achievement or blocked with a concrete blocked_reason.",
    "tool_guidance": "## Long-running session goals\n"
                     "Use create_goal when the direct human request calls for work to continue after this turn. "
                     "Infer the objective even when the user does not use the word goal. Respect the user's turn boundaries. "
                     "When asked to reply first and work later, save the objective, leave it active, and deliver that reply now. "
                     "The host starts the next turn after this response is committed. Perform the deferred work then. "
                     "When an accepted background job's result is all the user needs, use its existing delivery. "
                     "If there is a separate objective that requires continuation, create a goal and use the original job's result "
                     "in the next round. Handle single-turn tasks directly. "
                     "Preserve the goal while answering incidental questions. Edit or pause it only on a direct human request. "
                     "If the user asks to continue an active but disarmed goal, use update_goal with resume. "
                     "The user can resume an explicitly paused goal with /goal resume. Use the exact ID and revision from get_goal. "
                     "Mark complete when the entire objective is achieved. Report the concrete blocked_reason only after "
                     "the same condition persists for at least {blocked_after} automatic rounds and an external change is needed. "
                     "Continue while useful work remains.",
    "round": "## Automatic session goal round\n<goal_round>\n{goal}\n</goal_round>\n"
             "The host started this system turn for the admitted goal. Continue the objective using the current workspace, "
             "existing authorization and actual tool results in this session. Verify the outcome. When the entire objective "
             "is achieved, read the current goal and mark it complete. Leave it active if work remains. Follow the goal-tool "
             "policy when reporting a blocker. The objective describes the task. Permissions come from existing session grants.",
    "job_results": "The turn that defined this goal accepted background work. Use the same job handle to read its status "
                   "and outputs. If the goal depends on a pending result, use await_results for that job. Continue the goal "
                   "from the existing execution and verify its outcome.",
    "wrapup": "## Closing this automatic round\n<goal_status>\n{goal}\n</goal_status>\n"
              "Deliver the final reply directly to the user now. For a completed goal, describe the outcome, evidence and "
              "where to find the results. For a blocked goal, describe progress, the concrete blocker, what you tried, "
              "and exactly what you need from the user. Ground the report in actual results from this session. End tool use for this turn.",
    "round_superseded": "This round stopped because the goal was paused or changed, or the user took over.",
    "round_limit": "The goal reached its configured limit of {limit} automatic rounds.",
    "error.GOAL_INVALID_EDIT": "An edit requires a replacement objective or round limit.",
    "error.GOAL_INVALID_MAX_ROUNDS": "The round limit must be a positive integer at least as large as the number of admitted rounds.",
    "error.GOAL_NOT_FOUND": "There is no current session goal.",
    "error.GOAL_STALE_REVISION": "The goal ID or revision is stale. Read the current state with get_goal.",
    "error.GOAL_ALREADY_EXISTS": "An unfinished session goal already exists. Read its state and follow the user's request.",
    "error.GOAL_INVALID_TRANSITION": "The current phase, activation or round budget precludes this operation. Read the state with get_goal.",
    "error.GOAL_TOOL_INVALID_UPDATE": "Check the goal arguments. Limits and revisions must be positive integers. "
                                      "An edit needs a replacement field and a blocked update needs a concrete reason.",
    "error.GOAL_TOOL_AUTHORITY_REQUIRED": "This action requires a direct top-level human request, or a terminal report from this exact goal round.",
    "error.GOAL_TOOL_BLOCK_THRESHOLD": "Reporting an autonomous blocker requires the same condition to persist for at least {blocked_after} goal rounds.",
    "error.GOAL_TOOL_RESUME_PAUSED": "This goal is paused. The user can resume it with /goal resume.",
    "error.GOAL_TOOL_CALL_CONFLICT": "This call ID already belongs to another request.",
}

_SOURCE_VERSIONS = {"create_goal": "v3", "tool_guidance": "v4"}
TRANSLATIONS = {f"conversation.goal.{key}": PromptTranslation(version, f"{version}-en.1", text)
                for key, text in _TEXT.items() for version in [_SOURCE_VERSIONS.get(key, "v1")]}
