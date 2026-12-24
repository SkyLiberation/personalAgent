"""Project branch-local records and task-tree files into tool-specific inputs."""

from collections import Counter

from personal_agent.application.bash_execution.models import BashWorkspaceFile, validate_workspace_path
from personal_agent.kernel.contracts.resource import ResourceRef

from .analysis_tasks import TaskHistorySource
from .models import ActionObservation, InteractionTrace
from .skills import LOAD_SKILL_CAPABILITY
from .task_files import branch_traces, task_files


def readable_file_refs(trace: InteractionTrace, history: TaskHistorySource) -> tuple[ResourceRef, ...]:
    return tuple(file.ref for file in task_files(trace, history))


def bash_workspace_files(trace: InteractionTrace, history: TaskHistorySource) -> tuple[BashWorkspaceFile, ...]:
    files = task_files(trace, history)
    counts = Counter(file.path.casefold() for file in files)
    names = Counter(file.attachment_name.casefold() for file in files if file.attachment_name)
    inputs = []
    for file in files:
        if counts[file.path.casefold()] != 1:
            raise PermissionError("任务文件路径存在多个版本，无法唯一定位")
        inputs.append(BashWorkspaceFile(name=file.path, resource_ref=file.ref))
        if file.attachment_name and names[file.attachment_name.casefold()] == 1:
            try:
                alias = validate_workspace_path(f"attachments/{file.attachment_name}")
            except ValueError:
                continue
            inputs.append(BashWorkspaceFile(name=alias, resource_ref=file.ref))
    return (*inputs, *loaded_skill_workspace_files(trace, history))


def loaded_skill_workspace_files(trace: InteractionTrace, history: TaskHistorySource) -> tuple[BashWorkspaceFile, ...]:
    return _skill_workspace_files(branch_traces(trace, history))


def _skill_workspace_files(sources: tuple[InteractionTrace, ...]) -> tuple[BashWorkspaceFile, ...]:
    files: dict[str, BashWorkspaceFile] = {}
    for source in sources:
        loads = [
            item.skill_scripts for item in source.inputs
            if isinstance(item, ActionObservation) and item.capability_id == LOAD_SKILL_CAPABILITY
            and item.status == "succeeded" and item.skill_scripts is not None
        ]
        for scripts in loads:
            files.update((file.name, file) for file in scripts.files)
    return tuple(files.values())
