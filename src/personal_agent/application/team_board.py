"""Shared task graph of a root Conversation session and its local members."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal, Protocol, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId


TaskId = Annotated[str, Field(pattern=r"^task-[1-9][0-9]*$")]
Subject = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16384)]


def _relative_scope(value: str) -> str:
    path = value.replace("\\", "/").removeprefix("./").rstrip("/")
    if ":" in path or any(part in {"", ".", ".."} for part in path.split("/")):
        raise ValueError("写入范围须为工作区相对路径")
    return path


WriteScope = Annotated[str, Field(max_length=512), AfterValidator(_relative_scope)]


class BoardRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CreateTask(BoardRecord):
    subject: Subject
    description: Description
    blocked_by: tuple[TaskId, ...] = ()
    write_scopes: tuple[WriteScope, ...] = ()


class GetTask(BoardRecord):
    task_id: TaskId


class UpdateTask(GetTask):
    expected_revision: int = Field(ge=1)
    action: Literal["claim", "release", "edit", "set_dependencies", "complete", "reopen", "reassign", "delete"]
    subject: Subject | None = None
    description: Description | None = None
    blocked_by: tuple[TaskId, ...] | None = None
    write_scopes: tuple[WriteScope, ...] | None = None
    owner: SessionId | None = None

    @model_validator(mode="after")
    def check_action_fields(self) -> Self:
        supplied = self.model_fields_set - {"task_id", "action", "expected_revision"}
        editable = {"subject", "description", "write_scopes"}
        allowed = {"edit": editable, "set_dependencies": {"blocked_by"}, "reassign": {"owner"}}
        if not supplied <= allowed.get(self.action, set()):
            raise ValueError("更新包含该动作不接受的字段")
        if self.action == "edit" and not any(getattr(self, name) is not None for name in supplied):
            raise ValueError("edit 需要新的标题、说明或写入范围")
        if self.action == "set_dependencies" and self.blocked_by is None:
            raise ValueError("set_dependencies 需要 blocked_by")
        return self


class TeamTask(CreateTask):
    task_id: TaskId
    revision: int
    status: Literal["pending", "in_progress", "completed", "deleted"]
    owner: SessionId | None = None


class TaskView(TeamTask):
    ready: bool
    overlapping_tasks: tuple[TaskId, ...]


@dataclass(frozen=True)
class TeamScope:
    principal: AuthenticatedPrincipal
    session_id: SessionId


@dataclass(frozen=True)
class TeamMember:
    root: ParentTaskBinding
    session_id: SessionId

    @property
    def lead(self) -> bool:
        return self.session_id == self.root.session_id

    @property
    def board_scope(self) -> TeamScope:
        return TeamScope(self.root.principal, self.root.session_id)


class TeamBoard:
    def __init__(self, tasks: tuple[TeamTask, ...]) -> None:
        self.tasks = {task.task_id: task for task in tasks}

    def get(self, task_id: TaskId) -> TeamTask:
        if task_id not in self.tasks:
            raise ValueError(f"当前团队中没有任务 {task_id}")
        return self.tasks[task_id]

    def _unblocked(self, task: TeamTask) -> bool:
        return all(self.get(dep).status == "completed" for dep in task.blocked_by)

    def view(self, task: TeamTask) -> TaskView:
        overlaps = tuple(other.task_id for other in self.tasks.values()
                         if task.status in {"pending", "in_progress"} and other.status == "in_progress"
                         and task.task_id != other.task_id and any(
                             x == y or x.startswith(y + "/") or y.startswith(x + "/")
                             for x in task.write_scopes for y in other.write_scopes))
        return TaskView(**task.model_dump(), ready=task.status == "pending" and self._unblocked(task),
                        overlapping_tasks=overlaps)

    def visible_tasks(self) -> tuple[TaskView, ...]:
        return tuple(self.view(task) for task in self.tasks.values() if task.status != "deleted")

    def _check_dependencies(self, task_id: TaskId, dependencies: tuple[TaskId, ...]) -> None:
        if len(set(dependencies)) != len(dependencies):
            raise ValueError("任务依赖重复")
        pending = list(dependencies)
        visited = set()
        while pending:
            dep = pending.pop()
            if dep == task_id:
                raise ValueError("任务依赖形成环")
            if dep not in visited:
                target = self.get(dep)
                if target.status == "deleted":
                    raise ValueError(f"依赖 {dep} 已删除")
                visited.add(dep)
                pending.extend(target.blocked_by)

    def create(self, args: CreateTask) -> TeamTask:
        if sum(t.status != "deleted" for t in self.tasks.values()) >= 256:
            raise ValueError("团队任务板已达到 256 个活动任务上限")
        task_id = f"task-{len(self.tasks) + 1}"
        self._check_dependencies(task_id, args.blocked_by)
        return TeamTask(task_id=task_id, revision=1, status="pending", **args.model_dump())

    def update(self, member: TeamMember, args: UpdateTask) -> TeamTask:
        task = self.get(args.task_id)
        if args.expected_revision != task.revision:
            raise ValueError(f"修订已变化，当前为 {task.revision}，请重新读取任务")
        if task.status == "deleted":
            raise ValueError("任务已删除")
        if args.action != "claim" and not member.lead and task.owner != member.session_id:
            raise PermissionError("需要负责人或当前任务所有者")
        changes = {"revision": task.revision + 1}
        match args.action:
            case "claim":
                if task.status != "pending" or task.owner is not None or not self._unblocked(task):
                    raise ValueError("仅可认领依赖已完成的待办任务")
                changes.update(status="in_progress", owner=member.session_id)
            case "reassign":
                if not member.lead:
                    raise PermissionError("仅负责人可改派")
                if task.status not in {"pending", "in_progress"} or (args.owner and not self._unblocked(task)):
                    raise ValueError("当前任务无法改派")
                changes.update(owner=args.owner, status="in_progress" if args.owner else "pending")
            case "complete" | "release" | "reopen":
                required = "completed" if args.action == "reopen" else "in_progress"
                if task.status != required:
                    raise ValueError(f"{args.action} 要求任务处于 {required}")
                if args.action == "complete":
                    changes.update(status="completed")
                else:
                    changes.update(status="pending", owner=None)
            case "set_dependencies":
                self._check_dependencies(task.task_id, args.blocked_by)
                changes.update(blocked_by=args.blocked_by)
            case "edit":
                changes.update(args.model_dump(include={"subject", "description", "write_scopes"}, exclude_none=True))
            case "delete":
                if any(task.task_id in other.blocked_by and other.status != "deleted" for other in self.tasks.values()):
                    raise ValueError("仍有其他任务依赖当前项")
                changes.update(status="deleted")
        return task.model_copy(update=changes)


class TeamTaskJournal(Protocol):
    def board(self, scope: TeamScope) -> TeamBoard: ...

    def commit(self, scope: TeamScope, action_key: str, request_digest: str,
               change: Callable[[TeamBoard], TeamTask]) -> TaskView: ...
