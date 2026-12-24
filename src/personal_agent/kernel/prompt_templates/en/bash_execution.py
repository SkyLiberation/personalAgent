"""English shell tool instructions."""
from personal_agent.kernel.prompt_registry import PromptTranslation


TRANSLATIONS = {
    "bash_execution.description": PromptTranslation(
        "v3", "v3-en.1",
        "Run Bash in a native Linux sandbox. The default directory is the read-only /workspace. "
        "User attachments are under attachments/. Use ls or find to discover names. "
        "Read saved tool results at the relative paths from their tool receipts. "
        "Python is available. /tmp is isolated between calls. "
        "The result includes stdout, stderr, and exit status. Each command runs independently.",
    ),
    "bash_execution.shared_workspace": PromptTranslation(
        "v5", "v5-en.1",
        "Run Bash in a native Linux sandbox. The default working directory is {workspace_root}. "
        "Read task files at {inputs_root}/ followed by the exact relative file_path. Attachments are also under {inputs_root}/attachments/. "
        "/tmp is isolated between calls. The result includes stdout, stderr, and exit status.",
    ),
    "bash_execution.task_workspace": PromptTranslation(
        "v5", "v5-en.1",
        "Run Bash in a native Linux sandbox. The default directory is read-only /workspace, "
        "with user attachments under attachments/. Read task files at /workspace/ followed by the exact relative file_path. Existing task files in {temp_dir} can be read by later "
        "commands and turns in the same authorized analysis task. Each command starts a fresh "
        "Bash process. The result includes stdout, stderr, and exit status.",
    ),
    "bash_execution.persistent_bash": PromptTranslation(
        "v3", "v3-en.1",
        "Run commands in the persistent Bash sandbox for this authorized task. The initial directory /workspace "
        "is read-only, with attachments under attachments/. Read task files at /workspace/ followed by the exact relative file_path. The working directory, shell state, and background "
        "processes are shared across commands and user turns. Task files are in {temp_dir}. A command timeout, mode "
        "change, or shell exit ends the shell and its background processes. The result includes stdout, stderr, and exit status.",
    ),
    "bash_execution.sandbox_policy": PromptTranslation(
        "v1", "v1-en.1",
        "Current sandbox mode: {mode}. Writable roots: {writable}. Read-only roots: {readonly}. "
        "Working directory selection does not expand permissions.",
    ),
    "bash_execution.task_workspace_unavailable": PromptTranslation(
        "v3", "v3-en.1",
        "This command could not use the task's sandbox workspace and did not run. Resume the original task "
        "or create a workspace in a new authorized conversation.",
    ),
    "bash_execution.sandbox_unavailable": PromptTranslation(
        "v1", "v1-en.1", "The required Linux sandbox is unavailable. The Bash program did not start.",
    ),
    "bash_execution.sandbox_policy_changed": PromptTranslation(
        "v2", "v2-en.1", "The sandbox permissions changed. Bash did not start. Submit a new request under the current permissions.",
    ),
    "bash_execution.sandbox_busy": PromptTranslation(
        "v1", "v1-en.1", "A sandbox operation is still running. Bash did not start. Submit a new request once it finishes.",
    ),
    **{
        f"bash_execution.background.{name}": PromptTranslation(
            "v2" if name == "description" else "v1", "v2-en.1" if name == "description" else "v1-en.1", template,
        )
        for name, template in {
            "description": "If the user allows background execution, set run_in_background to return a job handle. Continue independent work, use job_output to check its status, or use job_kill to request a stop. The job result will return to the original task.",
            "list": "List summaries of the background Bash jobs you can see in this session. Use next_cursor to get the next page.",
            "output": "Read the status and published result of a background Bash job, including its exit status, truncation flags, and accessible output locations.",
            "kill": "Request a stop for a background Bash job you are authorized to cancel. The stopping status confirms the request. Use the job receipt to check its final status.",
            "job_id": "The job_ref.id from a background Bash acceptance receipt or job_list.",
            "cursor": "Use next_cursor from the previous page unchanged. Omit it on the first request.",
            "accepted": "Background Bash job accepted.",
            "unavailable": "The current execution configuration does not support background Bash.",
            "denied": "No background Bash job slot is available for the current task.",
            "forbidden": "The current task cannot access this background Bash job.",
            "notice": "Background Bash job {job_id} settled with status {status}.",
            "exit_code": "Exit code {code}.",
        }.items()
    },
    **{
        f"bash_execution.parameter.{name}": PromptTranslation(
            "v3" if name == "workdir" else "v1", "v3-en.1" if name == "workdir" else "v1-en.1", description,
        )
        for name, description in {
            "command": "Bash command to execute, including multiline commands. At most 128 KiB.",
            "description": "Brief purpose of this command.",
            "workdir": "Working directory relative to the workspace root. If omitted, persistent Bash uses its current directory and per-command Bash starts at the workspace root.",
            "run_in_background": "Set to true when the user allows background execution. Returns a job handle and delivers the result to the original task.",
        }.items()
    },
}
