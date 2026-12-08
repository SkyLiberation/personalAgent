"""English approval and planning instructions."""

from personal_agent.kernel.prompt_registry import PromptTranslation


TRANSLATIONS = {
    f"conversation.plan_mode.{name}": PromptTranslation("v1", "v1-en.1", template)
    for name, template in {
        "exit.description": "In plan mode, submit a complete Markdown plan with its scope, verified basis, approach and expected deliverable. To reuse the current plan, supply only its plan_id and revision. Wait for the user's decision after this step.",
        "exit.unavailable": "This task has no active plan to review. Continue based on the user's request or deliver a written proposal.",
        "exit.required": "Submit the complete proposal through exit_plan_mode. The user must decide whether implementation can start.",
        "active": "## Planning phase\nImplementation requires the user's approval. Use tools marked safe for planning to gather evidence. Then submit the complete proposal through exit_plan_mode. Revise the current version using any user feedback. Keep Todo for implementation.",
        "no_channel": "## Planning phase\nThe user asked to approve the proposal first. This channel cannot collect formal approval. Use planning-safe discovery, deliver a complete written proposal, and identify Web as the channel for formal review.",
        "channel_required": "Formal plan review is available in the Web conversation.",
        "entry_refused": "This task cannot enter a pre-implementation review. Preserve the recorded execution facts and explain the limitation.",
        "restriction_alone": "Submit a read-only or pause restriction on its own. Choose later actions using the effective restriction.",
        "review_context": "## Current proposal and review decision\nThis JSON contains the submitted version and any user feedback. Resume the same task according to the decision.\n{review}",
    }.items()
}
