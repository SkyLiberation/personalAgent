"""Choose the next decision model inside an authorized session."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.application.conversation.errors import ConversationOperationNotFound
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.capabilities.contracts.model import (
    ModelCatalog,
    ModelDispatchRoute,
    ModelRouteOption,
    ModelSelection,
    ModelSelectionUnavailable,
)
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SavedSessionModel(_View):
    revision: int = Field(default=0, ge=0)
    selection: ModelSelection | None = None


class SessionModelUpdate(_View):
    expected_revision: int = Field(ge=0)
    selection: ModelSelection


class SessionModelChange(_View):
    kind: Literal["model"] = "model"
    revision: int = Field(ge=1)


class CurrentStepModel(_View):
    step_no: int = Field(ge=1)
    selection: ModelSelection


class LastDispatchedModel(_View):
    step_no: int = Field(ge=1)
    invocation_id: str
    attempt_id: str
    route: ModelDispatchRoute


class SessionModelView(SavedSessionModel):
    next_selection: ModelSelection
    options: tuple[ModelRouteOption, ...]
    current_step: CurrentStepModel | None = None
    last_dispatched: LastDispatchedModel | None = None


@dataclass(frozen=True, slots=True)
class SessionModelFacts:
    saved: SavedSessionModel
    trace_history: tuple[InteractionTrace, ...]


class SessionModelPort(Protocol):
    def read_session_model(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionModelFacts: ...

    def update_session_model(self, principal: AuthenticatedPrincipal, session_id: SessionId, request: SessionModelUpdate,
                             check: Callable[[], None]) -> bool: ...


class SessionModelUnavailable(ValueError):
    pass


class SessionModelConflict(RuntimeError):
    def __init__(self, current: "SessionModelView") -> None:
        super().__init__("会话模型选择已更新，请以当前版本重试。")
        self.current = current


def latest_model_dispatch(trace: InteractionTrace) -> LastDispatchedModel | None:
    for record in reversed(trace.model_decisions):
        if record.step_no is None:
            continue
        for attempt in reversed(record.attempts):
            if attempt.dispatched and attempt.route is not None:
                return LastDispatchedModel(step_no=record.step_no, invocation_id=record.invocation_id,
                                           attempt_id=attempt.attempt_id, route=attempt.route)
    return None


def _current_step(traces: Iterable[InteractionTrace]) -> CurrentStepModel | None:
    tail = next(iter(traces), None)
    if tail is None or tail.final_message is not None:
        return None
    step = tail.preparing_model_step
    if step is not None and step.binding.selection is not None:
        return CurrentStepModel(step_no=step.step_no, selection=step.binding.selection)
    record = tail.pending_main_decision
    if record is not None and record.step_binding is not None and record.step_binding.selection is not None:
        return CurrentStepModel(step_no=record.step_no, selection=record.step_binding.selection)
    return None


class SessionModels:
    def __init__(self, store: SessionModelPort, catalog: ModelCatalog,
                 authorize: Callable[[AuthenticatedPrincipal], None]) -> None:
        self._store = store
        self._catalog = catalog
        self._authorize = authorize

    def _require_scope(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        self._authorize(principal)
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")

    def read(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionModelView:
        self._require_scope(principal, session_id)
        facts = self._store.read_session_model(principal, session_id)
        choice = facts.saved
        return SessionModelView(
            revision=choice.revision, selection=choice.selection,
            next_selection=choice.selection or self._catalog.default_selection(),
            options=self._catalog.list_models(principal), current_step=_current_step(facts.trace_history),
            last_dispatched=next((dispatched for trace in facts.trace_history
                                  if (dispatched := latest_model_dispatch(trace)) is not None), None),
        )

    def select(self, principal: AuthenticatedPrincipal, session_id: SessionId,
               request: SessionModelUpdate) -> SessionModelView:
        self._require_scope(principal, session_id)

        def check() -> None:
            try:
                self._catalog.resolve_model_info(request.selection, principal=principal)
            except ModelSelectionUnavailable as error:
                raise SessionModelUnavailable(str(error)) from error

        accepted = self._store.update_session_model(principal, session_id, request, check)
        current = self.read(principal, session_id)
        if not accepted:
            raise SessionModelConflict(current)
        return current
