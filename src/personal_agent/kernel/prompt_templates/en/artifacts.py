"""English instructions for writing model-produced artifacts."""

from personal_agent.kernel.prompt_registry import PromptTranslation


TRANSLATIONS = {
    "workspace.write.description": PromptTranslation("v1", "v1-en.1",
        "Write a complete UTF-8 text file in the workspace. Missing parent directories are created automatically."),
    "workspace.write.create_only": PromptTranslation("v1", "v1-en.1",
        "Create only in this workspace. Existing files cannot be overwritten."),
    "workspace.write.replace": PromptTranslation("v1", "v1-en.1",
        "Full replacement is allowed only under {roots}. Read the current version before overwriting."),
    "workspace.write.file_path": PromptTranslation("v1", "v1-en.1",
        "Give the absolute path under an allowed root, including the filename, before content."),
    "workspace.write.content": PromptTranslation("v1", "v1-en.1",
        "Full UTF-8 text. An empty string writes an empty file."),
    "workspace.write.guidance": PromptTranslation("v1", "v1-en.1",
        "Prefer tool_write to save scripts, data or reports at a workspace path in one call. Never pass a directory as the filename. For targeted changes, prefer an edit tool when available."),
    "artifact.write.description": PromptTranslation(
        "v6-canonical-write", "v6-canonical-write-en.1",
        "Save a Python program, JSON configuration, or Markdown draft for this task. Creating or editing returns a new snapshot.",
    ),
    "artifact.create_action.description": PromptTranslation(
        "v2-literal-edit", "v2-literal-edit-en.1",
        "Create a Python, JSON, or Markdown draft. Submit the filename, media type, and complete content directly. "
        "Success returns a new draft reference. Use tool_edit to edit an existing draft.",
    ),
    "artifact.edit_action.description": PromptTranslation(
        "v4-workspace-file-edit", "v4-workspace-file-edit-en.1",
        "Edit an existing UTF-8 file by exact text replacement. Use its actual file_path. Allowed prefixes: {paths}. "
        "Use text from a read result or a recent write in this session. Matching preserves space and indentation "
        "and treats CRLF and LF as equivalent. The default requires exactly one match. "
        "Set replace_all to true to replace every match. "
        "Artifact edits return a new snapshot path. Workspace edits update the file in place and return the "
        "replacement count and new version.",
    ),
    "artifact.edit_action.workspace_guard": PromptTranslation(
        "v2", "v2-en.1",
        "Before editing a workspace file, read that path with tool_read_file. A successful edit records the new "
        "version for the next edit. If another operation changes the file, read its current version before editing.",
    ),
    "artifact.edit_action.workspace_read": PromptTranslation(
        "v2", "v2-en.1",
        "Reading a workspace file at an allowed path records its version. If the result includes next_read, use it to continue.",
    ),
    **{
        f"workspace.file.{name}": PromptTranslation("v2", "v2-en.1", message)
        for name, message in {
            "exists": "The target already exists. Read its current version if replacement is allowed, or choose a new filename.",
            "parent": "A parent component is a file or link. Choose a real directory.",
            "write_failed": "File write failed. Check directory permissions and free space.",
            "invalid_path": "Use a complete workspace file path from the tool declaration.",
            "permission": "The current session permission or directory binding does not allow this file operation.",
            "regular_file": "Specify a regular text file in the workspace.",
            "unobserved": "FS_NOT_OBSERVED: Read the file with tool_read_file, then submit the edit.",
            "stale": "FS_STALE_VERSION: The file changed or disappeared. Read it again with tool_read_file before editing.",
            "platform": "This environment cannot verify the workspace directory identity.",
            "directory": "The workspace directory is unavailable.",
            "unreadable": "The workspace file is unreadable.",
            "busy": "The workspace is busy. Retry after the current operation finishes.",
            "deadline": "The current turn has reached its deadline. A new workspace mutation cannot start.",
            "utf8": "Choose a UTF-8 text file.",
            "unknown": "The result of this workspace mutation could not be confirmed. Read the file and check its current content.",
        }.items()
    },
    **{
        f"artifact.edit_action.field.{name}": PromptTranslation("v1", "v1-en.1", description)
        for name, description in {
            "file_path": "Actual path identified by the read result or the Artifact write result.",
            "old_string": "Nonempty literal source text to replace, including its space and indentation.",
            "new_string": "Literal replacement text. An empty string deletes the match.",
            "replace_all": "Replace every match. Defaults to false, which requires exactly one match.",
        }.items()
    },
}
