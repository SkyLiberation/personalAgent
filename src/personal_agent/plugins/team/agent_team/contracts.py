"""Task requests, stored revisions and projections for one root session."""

from dataclasses import dataclass
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from personal_agent.kernel.contracts.background import LocalMember
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId

TeamTaskId = Annotated[str, Field(pattern=r"^task-[1-9][0-9]*$")]
Subject = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16384)]


def _relative_scope(value: str) -> str:
    path = value.replace("\\", "/").removeprefix("./").rstrip("/")
    if ":" in path or any(part in {"", ".", ".."} for part in path.split("/")):
        raise ValueError("写入范围须为工作区相对路径")
    return path


WriteScope = Annotated[str, Field(max_length=512), AfterValidator(_relative_scope)]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CreateTask(_Record):
    subject: Subject
    description: Description
    blocked_by: tuple[TeamTaskId, ...] = ()
    write_scopes: tuple[WriteScope, ...] = ()


class GetTask(_Record):
    task_id: TeamTaskId


class UpdateTask(_Record):
    task_id: TeamTaskId
    expected_revision: int = Field(ge=1)
    action: Literal["claim", "release", "edit", "set_dependencies", "complete", "reopen", "reassign", "delete"]
    subject: Subject | None = None
    description: Description | None = None
    blocked_by: tuple[TeamTaskId, ...] | None = None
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


class TeamTaskSnapshot(_Record):
    subject: Subject
    description: Description
    blocked_by: tuple[TeamTaskId, ...]
    write_scopes: tuple[WriteScope, ...]
    task_id: TeamTaskId
    revision: int = Field(ge=1)
    status: Literal["pending", "in_progress", "completed", "deleted"]
    owner: SessionId | None = None


class TeamTaskView(TeamTaskSnapshot):
    ready: bool
    overlapping_tasks: tuple[TeamTaskId, ...]

    def snapshot(self) -> TeamTaskSnapshot:
        return TeamTaskSnapshot.model_validate(self.model_dump(include=set(TeamTaskSnapshot.model_fields)))


class TeamTaskList(_Record):
    member_id: SessionId = Field(serialization_alias="self")
    tasks: tuple[TeamTaskView, ...]


@dataclass(frozen=True, slots=True)
class BoardScope:
    principal: AuthenticatedPrincipal
    session_id: SessionId

    @classmethod
    def for_member(cls, member: LocalMember) -> Self:
        return cls(member.root.principal, member.root.session_id)
