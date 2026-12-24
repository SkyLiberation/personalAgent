"""Live capability notifications, independent of conversation and persistence."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, TypeVar

from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.subscriptions import Bindings, notify

_Result = TypeVar("_Result")


@dataclass(frozen=True, slots=True)
class ToolExecution:
    scope: ExecutionScope
    call_id: str
    name: str


@dataclass(frozen=True, slots=True)
class ModelGeneration:
    scope: ExecutionScope
    invocation_id: str
    operation: str


@dataclass(frozen=True, slots=True)
class FileAccess:
    scope: ExecutionScope
    call_id: str
    operation: Literal["read", "edit", "write"]


@dataclass(frozen=True, slots=True)
class ToolCatalog:
    scope: ExecutionScope
    invocation_id: str
    count: int


Operation = ToolExecution | ModelGeneration | FileAccess


@dataclass(frozen=True, slots=True)
class CapabilityEvent:
    operation: Operation | ToolCatalog
    phase: Literal["start", "executing", "checking", "changed", "returned", "failed", "raised"]
    attempt: int | None = None

    @property
    def scope(self) -> ExecutionScope:
        return self.operation.scope

    @property
    def type(self) -> str:
        start = self.phase == "start"
        if isinstance(self.operation, ToolCatalog):
            return "tools/change"
        if isinstance(self.operation, ToolExecution):
            if self.phase == "executing":
                return "tools/execute"
            if self.phase == "checking":
                return "tools/post-execute"
            return "tools/pre-execute" if start else "tools/result"
        if isinstance(self.operation, ModelGeneration):
            return "llm/request" if start else "llm/result"
        return f"fs/{self.operation.operation}/{'start' if start else 'result'}"


class CapabilityEvents:
    """Observe a single logical operation. Only the producer interprets the result."""

    def __init__(self) -> None:
        self.observers = Bindings[Callable[[CapabilityEvent], None]]()

    def executing(self, operation: ToolExecution, attempt: int) -> None:
        notify(self.observers, CapabilityEvent(operation, "executing", attempt))

    def checking(self, operation: ToolExecution) -> None:
        notify(self.observers, CapabilityEvent(operation, "checking"))

    def changed(self, catalog: ToolCatalog) -> None:
        notify(self.observers, CapabilityEvent(catalog, "changed"))

    def invoke(self, operation: Operation, execute: Callable[[], _Result], *,
               succeeded: Callable[[_Result], bool] | None = None) -> _Result:
        if not self.observers:
            return execute()
        notify(self.observers, CapabilityEvent(operation, "start"))
        try:
            result = execute()
        except Exception:
            notify(self.observers, CapabilityEvent(operation, "raised"))
            raise
        ok = succeeded is None or succeeded(result)
        notify(self.observers, CapabilityEvent(operation, "returned" if ok else "failed"))
        return result
