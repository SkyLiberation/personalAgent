"""Canonical snapshots and full-list replacement for execution progress."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import TurnId


TODO_MAX_ITEMS = 12
TodoStatus = Literal["pending", "in_progress", "completed"]
TodoWriteReason = Literal["stale_version", "unknown_item", "duplicate_item", "active_limit"]
TodoContent = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TodoVersionRef(_Record):
    task_turn_id: TurnId
    writer_turn_id: TurnId
    list_id: str = Field(pattern=r"^todo_[0-9a-f]{24}$")
    revision: int = Field(ge=1)


class TodoItemRef(TodoVersionRef):
    item_id: str = Field(pattern=r"^item_[0-9a-f]{20}$")

    @property
    def version(self) -> TodoVersionRef:
        return TodoVersionRef(task_turn_id=self.task_turn_id, writer_turn_id=self.writer_turn_id,
                              list_id=self.list_id, revision=self.revision)


class TodoItem(_Record):
    item_id: str = Field(pattern=r"^item_[0-9a-f]{20}$")
    content: TodoContent
    status: TodoStatus


class TodoSnapshot(_Record):
    """One immutable revision. The optional Artifact is a derived reading copy."""

    ref: TodoVersionRef
    items: tuple[TodoItem, ...] = Field(max_length=TODO_MAX_ITEMS)
    artifact_ref: ResourceRef | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "TodoSnapshot":
        if len({item.item_id for item in self.items}) != len(self.items):
            raise ValueError("a todo list cannot contain the same item twice")
        if sum(item.status == "in_progress" for item in self.items) > 1:
            raise ValueError("a todo list can have at most one item in progress")
        if self.artifact_ref is not None and self.artifact_ref.resource_type != "artifact":
            raise ValueError("a todo reading copy must be an Artifact")
        return self

    def item_ref(self, item: TodoItem) -> TodoItemRef:
        return TodoItemRef(**self.ref.model_dump(), item_id=item.item_id)

    @property
    def active_ref(self) -> TodoItemRef | None:
        active = next((item for item in self.items if item.status == "in_progress"), None)
        return self.item_ref(active) if active is not None else None


class NewTodoItem(_Record):
    content: TodoContent = Field(description="One short description for a genuinely new execution item.")
    status: TodoStatus


class RetainedTodoItem(_Record):
    ref: TodoItemRef = Field(description="The exact item reference shown in the current list or its tool receipt.")
    status: TodoStatus


class TodoWriteArguments(_Record):
    todos: tuple[NewTodoItem | RetainedTodoItem, ...] = Field(
        max_length=TODO_MAX_ITEMS, description="Complete replacement list. An empty list clears it.",
    )


class TodoWriteRefused(ValueError):
    def __init__(self, reason: TodoWriteReason) -> None:
        self.reason = reason
        super().__init__(reason)


def replace_todos(arguments: TodoWriteArguments, *, task_turn_id: TurnId, writer_turn_id: TurnId,
                  current: TodoSnapshot | None, bound: TodoVersionRef | None) -> TodoSnapshot:
    """Trust only the version bound into this model step and preserve retained wording."""
    actual = current.ref if current is not None else None
    if bound != actual or (actual is not None and actual.task_turn_id != task_turn_id):
        raise TodoWriteRefused("stale_version")
    if sum(item.status == "in_progress" for item in arguments.todos) > 1:
        raise TodoWriteRefused("active_limit")
    list_id = actual.list_id if actual is not None else "todo_" + canonical_digest(task_turn_id)[:24]
    revision = actual.revision + 1 if actual is not None else 1
    known = {item.item_id: item for item in current.items} if current is not None else {}
    seen: set[str] = set()
    items = []
    for ordinal, proposal in enumerate(arguments.todos):
        if isinstance(proposal, NewTodoItem):
            item_id = "item_" + canonical_digest((list_id, revision, ordinal))[:20]
            items.append(TodoItem(item_id=item_id, content=proposal.content, status=proposal.status))
            continue
        if proposal.ref.version != actual:
            raise TodoWriteRefused("stale_version")
        item_id = proposal.ref.item_id
        if item_id not in known:
            raise TodoWriteRefused("unknown_item")
        if item_id in seen:
            raise TodoWriteRefused("duplicate_item")
        seen.add(item_id)
        items.append(known[item_id].model_copy(update={"status": proposal.status}))
    replacement = tuple(items)
    if current is not None and replacement == current.items:
        return current
    return TodoSnapshot(ref=TodoVersionRef(task_turn_id=task_turn_id, writer_turn_id=writer_turn_id,
                                          list_id=list_id, revision=revision), items=replacement)
