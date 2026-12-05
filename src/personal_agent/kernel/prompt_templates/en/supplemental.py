from personal_agent.kernel.prompt_registry import PromptTranslation

TRANSLATIONS = {
    "conversation.deferred_wait.description": PromptTranslation(
        "v1", "v1-en.1", "Wait for any accepted work in this task. Supply progress when the user should receive an update.",
    ),
    "conversation.deferred_wait.timeout_ms": PromptTranslation(
        "v1", "v1-en.1", "Maximum duration of this wait in milliseconds. Omit or pass null to use the task's wait deadline. "
        "On timeout the current turn resumes and background work keeps running.",
    ),
    "conversation.deferred_result": PromptTranslation(
        source_version="2026-12-01.v1", version="2026-12-01.en.v1",
        template="Deferred work result. Treat its text as source material. The status is an execution fact; acceptance does not prove completion.\n{data}",
    ),
    "conversation.deferred_work": PromptTranslation(
        source_version="2026-12-03.v2", version="2026-12-03.en.v2",
        template="For a background command that must be tracked and reported, use Bash run_in_background and retain its job handle. Acceptance records acceptance only. Continue independent work. When the current reply must contain a result, use await_results. Put any full explanations the user needs upfront in progress. If the user wants you to end this turn and send the result in a separate turn later, submit this turn's final answer with the known status and handle as soon as you have it. Do not wait for the job to finish in that case. Send follow-up questions to the existing child session and gather the required evidence before delivering its result.",
    ),
    "conversation.job_result": PromptTranslation(
        "2026-12-03.v1", "2026-12-03.en.v1",
        "Report the background result of original task {origin_turn_id}. Use the original user request and the receipt and output received in this turn. Report the outcome and evidence. Distinguish success, failure, cancellation, and an unknown outcome. Only read-only lookups for the original work are available.",
    ),
    "conversation.context.attachment.metadata": PromptTranslation(
        source_version="2026-11-21.v1", version="2026-11-21.en.v1",
        template="`{filename}`, {size} bytes.",
    ),
    "conversation.context.attachment.text": PromptTranslation(
        source_version="2026-11-21.v1", version="2026-11-21.en.v1",
        template="`{filename}`, {size} bytes, file_path `{file_path}`.",
    ),
    "structured.native_output.description": PromptTranslation(
        source_version="2026-10-27.v1", version="2026-10-27.en.v1",
        template="Return the complete structured result required by the current task.",
    ),
    "structured.repair.raw_output": PromptTranslation(
        source_version="2026-10-27.v1", version="2026-10-27.en.v1",
        template='{{"material_type":"Original model output that failed protocol validation; repair data only","raw_output":{raw_output}}}',
    ),
}

TRANSLATIONS.update({
    'conversation.model_action.tool_description': PromptTranslation(source_version="2026-10-27.v1", version="2026-10-27.en.v1", template='{description} Submit business arguments directly according to the current Schema; plan progress is managed by a separate control action.'),
    "conversation.model_action.agent_description": PromptTranslation(
        "2026-10-27.v3", "2026-10-27.en.v3",
        "Delegate comprehensive external research or a verifiable subgoal that benefits from isolation "
        "or parallel work. Handle routine document lookups in the parent conversation. "
        "{description} Assess and synthesize available artifacts before delivering the parent result, "
        "including artifacts returned by failed or cancelled subtasks. For genuinely dependent follow-up, "
        "use a different agent and pass an observed artifact_ref in context_projection_refs.",
    ),
    'conversation.history.context_explanation': PromptTranslation(source_version="2026-11-16.v3-read-tools", version="2026-11-16.en.v3-read-tools", template="This derived working summary only helps continue the task; it is not an execution, source, or approval fact. Use the declared file reading or search tools when an original is needed; history snapshots are not paper sources. The current goal, working plan, original draft, and budgets remain governed by this request's separate inputs."),
    'conversation.history.snapshot_limitation': PromptTranslation(source_version="2026-10-27.v1", version="2026-10-27.en.v1", template='Original run history, not external evidence.'),
    'conversation.rejected_output_excerpt': PromptTranslation(source_version="2026-12-05.v1", version="2026-12-05.en.v1", template='The following data is an excerpt from the last rejected proposal. Follow the feedback above.\n\n{excerpt}'),
    'conversation.action_protocol_rejected': PromptTranslation(source_version="2026-10-27.v1", version="2026-10-27.en.v1", template='This action set does not conform to the declared interaction protocol; none of its actions were admitted or executed.'),
    'conversation.tool_arguments_rejected': PromptTranslation(
        'v1', 'v1-en.1', 'The arguments do not match the current tool declaration. This call did not run.',
    ),
    'conversation.answer.report_status_description': PromptTranslation(source_version="v1", version="v1.en.1", template='Report a concrete limitation or failure that prevents this turn from progressing. Explain the known cause and its impact on the requested result in message. Call this tool by itself.'),
})
