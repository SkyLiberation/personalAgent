"""Read one deployment's session logs without creating directories or acquiring a writer."""

from personal_agent.application.conversation.deferred_results import DeferredTurnState
from personal_agent.application.conversation.errors import (
    ConversationOperationConflict,
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.models import (
    ConversationSessionSummary,
    DelegatedTurnSource,
    InteractionTrace,
)
from personal_agent.application.conversation.session_inbox import (
    SessionInput,
    SessionInputReceipt,
)
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    SessionId,
    TurnId,
)
from personal_agent.plugins.core.session_data.commits import scope_key
from personal_agent.plugins.core.session_data.deferred_journal import (
    DeferredTurnTransaction,
)
from personal_agent.plugins.core.session_data.journal import (
    SESSION_TITLE_LENGTH,
    SessionSnapshot,
    validate_turn_ref,
)

from . import inbox
from .events import SessionView
from .logs import SessionLogs


class SessionReader:
    def __init__(self, logs: SessionLogs) -> None:
        self.logs = logs

    def open(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionSnapshot:
        view = self.logs.view(scope_key(principal, session_id))
        first = inbox.head(view)
        return SessionSnapshot(
            header=view.creation.header if view.creation else None,
            tail=view.tail,
            head=first.pending if first else None,
        )

    def child_activations(
        self, parent: ParentTaskBinding, *, active_only: bool = False
    ) -> tuple[DelegatedTurnSource, ...]:
        view = self.logs.view(scope_key(parent.principal, parent.session_id))
        trace = view.latest(parent.turn_id)
        origin_id = trace.job_result.origin.turn_id if trace is not None and trace.job_result else parent.turn_id
        origin = view.latest(origin_id) if origin_id != parent.turn_id else None
        state = view.state(origin_id) or DeferredTurnState()
        return DeferredTurnTransaction(trace, state, origin=origin).child_activations(parent, active_only=active_only)

    def session_for(self, turn_id: TurnId) -> SessionView | None:
        validate_turn_ref(turn_id)
        scope = self.logs.owner(turn_id)
        return self.logs.view(scope) if scope else None

    def get(self, turn_id: TurnId) -> InteractionTrace | None:
        view = self.session_for(turn_id)
        return view.latest(turn_id) if view else None

    def get_revision(self, turn_id: TurnId, revision: int) -> InteractionTrace | None:
        view = self.session_for(turn_id)
        return view.revision(turn_id, revision) if view else None

    def session_runs(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> tuple[InteractionTrace, ...]:
        view = self.logs.view(scope_key(principal, session_id))
        return tuple(turn.latest for turn in view.turns.values())

    def list_sessions(self, *, principal: AuthenticatedPrincipal) -> tuple[ConversationSessionSummary, ...]:
        sessions = []
        for view in self.logs.scan():
            if view.principal != principal or not view.creation:
                continue
            first = next(iter(view.turns.values()), None)
            queued = inbox.head(view)
            title = queued.pending.message.content if queued else "新对话"
            if first:
                trace = first.initial
                if trace.messages[-1].role == "user":
                    title = trace.messages[-1].content
                elif trace.goal_round:
                    title = trace.goal_round.objective
            tail = next(reversed(view.turns), None)
            summary = ConversationSessionSummary(
                session_id=view.scope[2], title=title[:SESSION_TITLE_LENGTH], latest_turn_id=tail
            )
            sessions.append((view.last_start_ns, view.creation.header.created_at, summary))
        return tuple(s for _, _, s in sorted(sessions, key=lambda entry: entry[:2], reverse=True))

    def last_turn(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> InteractionTrace | None:
        return self.logs.view(scope_key(principal, session_id)).tail

    def read_frozen_history(self, trace: InteractionTrace) -> tuple[InteractionTrace, ...]:
        view = self.logs.view(scope_key(trace.principal, trace.session_id))
        history = []
        revision = trace.revision
        keys = tuple(view.turns)
        if trace.turn_id not in view.turns:
            raise ConversationOperationConflict("会话缺少目标轮次")
        for key in reversed(keys[: keys.index(trace.turn_id) + 1]):
            prior = view.revision(key, revision)
            if prior is None:
                raise ConversationOperationConflict("会话缺少前驱修订")
            history.append(prior)
            revision = view.turns[key].predecessor_revision
        return tuple(reversed(history))

    def require_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        if self.logs.view(scope_key(principal, session_id)).creation is None:
            raise ConversationOperationNotFound("会话不存在")

    def session_inputs(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, *, after: int = 0, limit: int = 100
    ) -> tuple[SessionInputReceipt, ...]:
        view = self.logs.view(scope_key(principal, session_id))
        if not view.creation:
            raise ConversationOperationNotFound("会话不存在")
        return tuple(inbox.receipt(view, entry) for entry in list(view.inputs.values())[after : after + limit])

    def session_input(
        self,
        principal: AuthenticatedPrincipal,
        session_id: SessionId,
        request_id: str,
        *,
        replay: SessionInput | None = None,
    ) -> SessionInputReceipt | None:
        view = self.logs.view(scope_key(principal, session_id))
        entry = view.inputs.get(request_id)
        return inbox.receipt(view, entry, replay=replay) if entry else None
