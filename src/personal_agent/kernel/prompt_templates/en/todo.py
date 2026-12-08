"""English wording for execution Todo lists."""

from personal_agent.kernel.prompt_registry import PromptTranslation


_TEXT = {
    "description": "Maintain the execution checklist for this task. Submit the complete replacement list. Omitting an old item removes it, and an empty list clears it. Keep an old item by submitting its exact ref and new status. Supply content for genuinely new items. Use at most twelve items and one in_progress item. Use pending, in_progress, or completed. New evidence may reopen completed items. Handle simple tasks directly.",
    "accepted": "The Todo list for this task was saved. Use the exact references below to keep items.\n{checklist}",
    "summary_progress": "Saved Todo progress: {items}. The runtime restores the checklist and its references.",
    "recovery": "## Todo for this task\n\nThese are all last-reported items with their exact references and states. On the next `todo_write`, include every item that should remain and reuse its ref from this list or the tool receipt.\n\n{checklist}",
    "snapshot_path": "Read `{path}` with the available file-reading tool to recover the full wording of this checklist version. All member references and states are listed above.",
    "stale_version": "The checklist baseline or item reference has expired. Use the exact references from this step's current checklist or the latest receipt.",
    "unknown_item": "The item reference does not identify a current member. Use a current item reference or provide content for a new item.",
    "duplicate_item": "Keep each old item at most once in the replacement checklist.",
    "active_limit": "Only one item can be in progress at a time.",
    "reading_copy_unavailable": "The full reading copy is unavailable. Shorten new items, keep retained items by reference, and retry.",
}


TRANSLATIONS = {f"conversation.todo.{key}": PromptTranslation("v1", "v1-en.1", text)
                for key, text in _TEXT.items()}
