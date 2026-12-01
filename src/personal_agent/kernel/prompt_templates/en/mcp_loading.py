"""English resources for the current task's on-demand MCP directory."""

from personal_agent.kernel.prompt_registry import PromptTranslation

TRANSLATIONS = {
    "mcp.load.description": PromptTranslation(
        "v1", "v1-en.1",
        "Select the tools needed for this task by exact name from the current directory. "
        "Successful selections are callable starting on the next step.",
    ),
    "mcp.load.catalog": PromptTranslation(
        "v1", "v1-en.1",
        "## MCP tools available to load this step\nSelect needed tools with their listed loader. "
        "The service supplies the descriptions to identify its tools.\n<mcp_tools>\n{catalog}\n</mcp_tools>",
    ),
    "mcp.load.rejected": PromptTranslation(
        "v1", "v1-en.1",
        "This selection is unavailable. Use the current directory and its loader to submit unique, exact tool names.",
    ),
    "mcp.write.unknown": PromptTranslation(
        "v1", "v1-en.1",
        "This write reached dispatch and its remote outcome is unknown. Check the remote state first.",
    ),
    "mcp.workspace.changed_binding": PromptTranslation(
        "v1", "v1-en.1",
        "The workspace binding has changed. Submit a new change list within this step's workspace permissions.",
    ),
    "conversation.dispatch.unsettled": PromptTranslation(
        "v1", "v1-en.1",
        "A tool from the preceding group is still running. The remaining calls in this step were stopped. "
        "Use the receipts already returned to decide how to continue.",
    ),
}
