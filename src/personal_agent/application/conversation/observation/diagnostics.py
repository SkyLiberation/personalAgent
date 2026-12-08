"""Authorized read use cases for fixed model and tool evidence."""

from collections.abc import Callable
from functools import partial
from typing import Protocol

from personal_agent.capabilities.contracts.model import ModelAttemptRecord
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId
from personal_agent.kernel.prompt_registry import PromptCatalog

from ..errors import ConversationOperationNotFound
from .invocation_history import InvocationHistory, InvocationHistoryView
from ..models import InteractionTrace
from .runtime_metrics import (
    ModelResponseReader, SessionMetricsView, TurnAuditReader, TurnMetricsView,
    project_session_metrics, project_turn_metrics, read_metrics_snapshot,
)
from .frozen_request import ModelRequestReader, RevisionReader


class SessionRunsReader(Protocol):
    def __call__(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> tuple[InteractionTrace, ...]: ...


class ConversationDiagnostics:
    def __init__(
        self, *, authorize: Callable[[AuthenticatedPrincipal], None], read_turn: Callable[[str], InteractionTrace | None],
        read_revision: RevisionReader, session_runs: SessionRunsReader, load_request: ModelRequestReader,
        load_response: ModelResponseReader, load_audit: TurnAuditReader, prompts: PromptCatalog,
        load_wire: Callable[[str, str, ModelAttemptRecord], str],
    ) -> None:
        self._authorize = authorize
        self._read_turn = read_turn
        self._read_revision = read_revision
        self._session_runs = session_runs
        self._load_audit = load_audit
        self._load_wire = load_wire
        self._read_metrics = partial(read_metrics_snapshot, load_model_request=load_request,
                                     load_model_response=load_response, load_revision=read_revision)
        self._history = InvocationHistory(read_revision, load_request, prompts)

    def _turn(self, principal: AuthenticatedPrincipal, turn_id: str, revision: int | None = None) -> InteractionTrace:
        self._authorize(principal)
        trace = self._read_turn(turn_id)
        if trace is None or trace.principal != principal or trace.session_id.startswith("child_"):
            raise ConversationOperationNotFound("轮次不存在")
        if revision is None:
            return trace
        fixed = self._read_revision(turn_id, revision)
        if fixed is None or (fixed.principal, fixed.session_id) != (principal, trace.session_id):
            raise ConversationOperationNotFound("轮次修订不可用")
        return fixed

    def turn_metrics(self, turn_id: str, *, step_no: int | None, principal: AuthenticatedPrincipal,
                     include_audit: bool, revision: int | None = None) -> TurnMetricsView:
        trace = self._turn(principal, turn_id, revision)
        audit = self._load_audit if include_audit else None
        return project_turn_metrics(self._read_metrics(trace, step_no=step_no, load_audit=audit))

    def invocation_history(self, turn_id: str, invocation_id: str, *, principal: AuthenticatedPrincipal,
                           node: str | None, search: str | None) -> InvocationHistoryView:
        return self._history.read(self._turn(principal, turn_id), invocation_id, node=node, search=search)

    def attempt_request(self, turn_id: str, invocation_id: str, attempt_id: str, *,
                        principal: AuthenticatedPrincipal) -> str:
        trace = self._turn(principal, turn_id)
        record = next((item for item in trace.model_decisions if item.invocation_id == invocation_id), None)
        attempt = next((item for item in record.attempts if item.attempt_id == attempt_id), None) if record else None
        if attempt is None:
            raise ConversationOperationNotFound("模型尝试不存在")
        return self._load_wire(turn_id, invocation_id, attempt)

    def session_metrics(self, session_id: SessionId, *, principal: AuthenticatedPrincipal, include_audit: bool) -> SessionMetricsView:
        self._authorize(principal)
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        traces = self._session_runs(principal=principal, session_id=session_id)
        audit = self._load_audit if include_audit else None
        return project_session_metrics(tuple(self._read_metrics(trace, load_audit=audit) for trace in traces))
