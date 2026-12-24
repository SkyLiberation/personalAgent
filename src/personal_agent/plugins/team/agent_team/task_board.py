"""Validate task transitions and derive readiness and overlapping write scopes."""

from personal_agent.kernel.contracts.background import LocalMember

from .contracts import (
    CreateTask,
    TeamTaskId,
    TeamTaskSnapshot,
    TeamTaskView,
    UpdateTask,
)

MAX_TASKS = 256


def _overlap(left: TeamTaskSnapshot, right: TeamTaskSnapshot) -> bool:
    return any(
        x == y or x.startswith(y + "/") or y.startswith(x + "/") for x in left.write_scopes for y in right.write_scopes
    )


class TeamTaskBoard:
    def __init__(self, tasks: tuple[TeamTaskSnapshot, ...]) -> None:
        self._tasks = {task.task_id: task for task in tasks}

    def get(self, task_id: TeamTaskId) -> TeamTaskSnapshot:
        if task_id not in self._tasks:
            raise ValueError(f"当前团队中没有任务 {task_id}")
        return self._tasks[task_id]

    def _unblocked(self, task: TeamTaskSnapshot) -> bool:
        return all(self.get(dep).status == "completed" for dep in task.blocked_by)

    def view(self, task: TeamTaskSnapshot) -> TeamTaskView:
        overlaps = (
            tuple(
                other.task_id
                for other in self._tasks.values()
                if other.status == "in_progress" and other.task_id != task.task_id and _overlap(task, other)
            )
            if task.status in {"pending", "in_progress"}
            else ()
        )
        return TeamTaskView(
            **task.model_dump(),
            ready=task.status == "pending" and self._unblocked(task),
            overlapping_tasks=overlaps,
        )

    def visible_tasks(self) -> tuple[TeamTaskView, ...]:
        return tuple(self.view(task) for task in self._tasks.values() if task.status != "deleted")

    def _check_dependencies(self, task_id: TeamTaskId, dependencies: tuple[TeamTaskId, ...]) -> None:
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

    def create(self, args: CreateTask) -> TeamTaskSnapshot:
        if sum(t.status != "deleted" for t in self._tasks.values()) >= MAX_TASKS:
            raise ValueError(f"团队任务板已达到 {MAX_TASKS} 个活动任务上限")
        task_id = f"task-{len(self._tasks) + 1}"
        self._check_dependencies(task_id, args.blocked_by)
        return TeamTaskSnapshot(task_id=task_id, revision=1, status="pending", **args.model_dump())

    def update(self, member: LocalMember, args: UpdateTask) -> TeamTaskSnapshot:
        task = self.get(args.task_id)
        if args.expected_revision != task.revision:
            raise ValueError(f"修订已变化，当前为 {task.revision}，请重新读取任务")
        if task.status == "deleted":
            raise ValueError("任务已删除")
        if args.action != "claim" and not member.is_lead and task.owner != member.session_id:
            raise PermissionError("需要负责人或当前任务所有者")
        status, owner = task.status, task.owner
        subject, description = task.subject, task.description
        blockers, scopes = task.blocked_by, task.write_scopes
        match args.action:
            case "claim":
                if task.status != "pending" or task.owner is not None or not self._unblocked(task):
                    raise ValueError("仅可认领依赖已完成的待办任务")
                status, owner = "in_progress", member.session_id
            case "reassign":
                if not member.is_lead:
                    raise PermissionError("仅负责人可改派")
                if task.status not in {"pending", "in_progress"} or (args.owner and not self._unblocked(task)):
                    raise ValueError("当前任务无法改派")
                owner = args.owner
                status = "in_progress" if owner is not None else "pending"
            case "complete" | "release" | "reopen":
                required = "completed" if args.action == "reopen" else "in_progress"
                if task.status != required:
                    raise ValueError(f"{args.action} 要求任务处于 {required}")
                if args.action == "complete":
                    status = "completed"
                else:
                    status, owner = "pending", None
            case "set_dependencies":
                assert args.blocked_by is not None  # Validated by UpdateTask.
                blockers = args.blocked_by
                self._check_dependencies(task.task_id, blockers)
            case "edit":
                if args.subject is not None:
                    subject = args.subject
                if args.description is not None:
                    description = args.description
                if args.write_scopes is not None:
                    scopes = args.write_scopes
            case "delete":
                if any(
                    task.task_id in other.blocked_by and other.status != "deleted" for other in self._tasks.values()
                ):
                    raise ValueError("仍有其他任务依赖当前项")
                status = "deleted"
        return TeamTaskSnapshot(
            task_id=task.task_id,
            revision=task.revision + 1,
            status=status,
            owner=owner,
            subject=subject,
            description=description,
            blocked_by=blockers,
            write_scopes=scopes,
        )
