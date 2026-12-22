"""Typed reads and writes on one SQLite connection. The caller owns the transaction."""

from collections.abc import Iterator

from personal_agent.application.conversation.deferred_results import DeferredTurnState
from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.injected_context import (
    ContextDelivery,
    InjectedContext,
)
from personal_agent.application.conversation.models import (
    InteractionTrace,
    TurnSteeringRequest,
)
from personal_agent.application.conversation.observation.visible_messages import (
    MessageSlot,
)
from personal_agent.application.conversation.plan_mode import (
    PlanModeCommand,
    PlanModeSelection,
)
from personal_agent.application.conversation.session_goal import GoalTransaction
from personal_agent.application.conversation.session_inbox import (
    SessionInput,
    SessionInputReceipt,
    submitted_turn_id,
)
from personal_agent.application.conversation.team_messaging import TeamMessage
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    SessionId,
    TurnId,
)
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.plugins.core.session_data.commits import (
    GoalChange,
    InputChange,
    Scope,
    SessionAppend,
    scope_key,
)
from personal_agent.plugins.core.session_data.storage import (
    FollowupHead,
    InteractionKind,
)
from personal_agent.plugins.llm.llm.session_model import SavedSessionModel

from . import sqlite_context_inbox as context
from . import sqlite_plan_mode as plans
from . import sqlite_session_inbox as inbox
from . import sqlite_session_model as models
from . import sqlite_session_observation as observation
from . import sqlite_turn_messages
from .conversation_revision import encode_revision
from .sqlite_session_goal import SqliteGoalTransaction
from .sqlite_session_reader import SqliteSessionReader


class SqliteSessionFacts:
    def __init__(self, tx: observation.SessionTransaction, reader: SqliteSessionReader) -> None:
        self._tx = tx
        self._reader = reader
        self._db = tx.db
        self.revisions: list[InteractionTrace] = []

    def session(self, scope: Scope) -> SessionAppend:
        return self._tx.session(scope)

    def head_seq(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> int:
        return observation.head(self._db, scope_key(principal, session_id))

    def require_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        self._reader.check_session(self._db, scope_key(principal, session_id))

    def latest(self, turn_id: TurnId) -> InteractionTrace | None:
        return self._reader.latest(self._db, turn_id)

    def tail(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> InteractionTrace | None:
        row = self._reader.tail_row(self._db, principal, session_id)
        return self.latest(row[0]) if row else None

    def newest_first(self, scope: Scope) -> Iterator[InteractionTrace]:
        for (turn_id,) in self._db.execute(
            "SELECT id FROM turn WHERE tenant_id=? AND user_id=? AND session_id=? ORDER BY number DESC", scope,
        ):
            trace = self.latest(turn_id)
            if trace is None:
                raise ConversationOperationConflict("会话来源轮次缺少修订")
            yield trace

    def number(self, turn_id: TurnId) -> int:
        value, = self._db.execute("SELECT number FROM turn WHERE id=?", (turn_id,)).fetchone()
        return value

    def published(self, trace: InteractionTrace) -> tuple[MessageSlot, ...]:
        scope = scope_key(trace.principal, trace.session_id)
        return tuple(item.reference for item in sqlite_turn_messages.references(self._db, scope, trace.turn_id))

    def insert_turn(self, trace: InteractionTrace, predecessor: InteractionTrace | None) -> None:
        scope = scope_key(trace.principal, trace.session_id)
        number = self.number(predecessor.turn_id) + 1 if predecessor else 1
        message = trace.messages[-1]
        self._db.execute("INSERT INTO turn VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            trace.turn_id, *scope, number, message.role, message.content,
            predecessor.turn_id if predecessor else None, predecessor.revision if predecessor else None,
            trace.messages[-2].content if predecessor else None,
        ))

    def insert_revision(self, trace: InteractionTrace, previous: InteractionTrace | None) -> None:
        self._db.execute("INSERT INTO revision VALUES (?, ?, ?)", (
            trace.turn_id, trace.revision, encode_revision(trace, previous),
        ))
        self.revisions.append(trace)

    def set_interaction(self, turn_id: TurnId, kind: InteractionKind | None) -> None:
        if kind is None:
            self._db.execute("DELETE FROM turn_waiting_interaction WHERE turn_id=?", (turn_id,))
        else:
            self._db.execute("""INSERT INTO turn_waiting_interaction VALUES (?, ?)
                ON CONFLICT(turn_id) DO UPDATE SET kind=excluded.kind""", (turn_id, kind))

    def set_model_work(self, turn_id: TurnId, ready_at: float | None) -> None:
        if ready_at is None:
            self._db.execute("DELETE FROM turn_model_work WHERE turn_id=?", (turn_id,))
        else:
            self._db.execute("""INSERT INTO turn_model_work VALUES (?, ?)
                ON CONFLICT(turn_id) DO UPDATE SET ready_at=excluded.ready_at""", (turn_id, ready_at))

    def finish(self, scope: ExecutionScope) -> None:
        self._tx.finished.add(scope)

    def goal(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> GoalTransaction:
        return SqliteGoalTransaction(self._db, (principal, session_id))

    def insert_goal_round(self, trace: InteractionTrace) -> GoalChange:
        source = trace.goal_round
        scope = scope_key(trace.principal, trace.session_id)
        self._db.execute("INSERT INTO session_goal_round(goal_id, revision, number, turn_id) VALUES (?, ?, ?, ?)",
                         (source.goal_id, source.revision, source.round_number, trace.turn_id))
        return observation.goal_change(self._db, scope, "round_started")

    def deferred_state(self, turn_id: TurnId) -> DeferredTurnState | None:
        return self._reader.deferred_state(self._db, turn_id)

    def is_result_turn_open(self, turn_id: TurnId) -> bool:
        # A result turn remains resumable until the latest revision records a final.
        row = self._db.execute("""SELECT json_type(facts, '$.job_result'), json_type(facts, '$.final_message')
                           FROM revision WHERE turn_id=? AND json_type(facts, '$.format') IS NULL
                           ORDER BY number DESC LIMIT 1""", (turn_id,)).fetchone()
        return row is not None and row[0] == "object" and row[1] in {None, "null"}

    def save_deferred(self, turn_id: TurnId, state: DeferredTurnState, ready_at: float | None) -> None:
        self._db.execute("""INSERT INTO turn_deferred(turn_id, state, ready_at) VALUES (?, ?, ?)
                      ON CONFLICT(turn_id) DO UPDATE SET state=excluded.state, ready_at=excluded.ready_at""",
                   (turn_id, state.model_dump_json(), ready_at))

    def due(self, now: float, scope: Scope | None) -> Iterator[tuple[TurnId, DeferredTurnState]]:
        query = """SELECT turn_id, state FROM turn_deferred JOIN turn ON turn_id=turn.id
                   WHERE ready_at<=?"""
        if scope is not None:
            query += " AND turn.tenant_id=? AND turn.user_id=? AND turn.session_id=?"
        for turn_id, state in self._db.execute(query + " ORDER BY ready_at, turn_id", (now, *(scope or ()))):
            yield turn_id, DeferredTurnState.model_validate_json(state)

    def reservations(self, output_path: str) -> Iterator[tuple[TurnId, DeferredTurnState]]:
        rows = self._db.execute("""SELECT DISTINCT deferred.turn_id, deferred.state
                             FROM turn_deferred AS deferred, json_each(deferred.state, '$.reservations') AS reservation,
                                  json_each(reservation.value, '$.output_paths') AS output
                             WHERE output.value=?""", (output_path,))
        for turn_id, state in rows:
            yield turn_id, DeferredTurnState.model_validate_json(state)

    def model(self, scope: Scope) -> SavedSessionModel:
        return models.read(self._db, scope)

    def save_model(self, scope: Scope, choice: SavedSessionModel) -> None:
        models.write(self._db, scope, choice)

    def queued_plan(self, scope: Scope) -> PlanModeSelection | None:
        return plans.queued(self._db, scope)

    def replay_plan(self, scope: Scope, command: PlanModeCommand) -> PlanModeSelection | None:
        return plans.replay(self._db, scope, command)

    def record_plan(self, scope: Scope, command: PlanModeCommand, selection: PlanModeSelection) -> None:
        plans.record(self._db, scope, command, selection)

    def settle_plan(self, scope: Scope, selection: PlanModeSelection) -> None:
        plans.settle(self._db, scope, selection)

    def ready_plans(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        rows = self._db.execute("""SELECT tenant_id,user_id,session_id FROM session_plan_selection
            WHERE json_extract(result,'$.state')='queued' AND json_extract(result,'$.target_turn_id') IS NOT NULL
            ORDER BY sequence""")
        return tuple((AuthenticatedPrincipal(tenant_id=tenant, user_id=user), session) for tenant, user, session in rows)

    def followup(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> FollowupHead | None:
        row = inbox.head(self._db, principal, session_id)
        if row is None:
            return None
        turn_id = submitted_turn_id(principal, session_id, row[1])
        return FollowupHead(row[0], inbox.pending(row, principal, session_id, turn_id), inbox.requests_plan_mode(row))

    def reserved(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> bool:
        return inbox.reserved(self._db, principal, session_id)

    def waiting_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        return inbox.waiting_sessions(self._db)

    def bound(self, turn_id: TurnId) -> bool:
        return inbox.bound(self._db, turn_id)

    def bind(self, sequence: int, turn_id: TurnId) -> InputChange:
        return observation.input_change(inbox.bind(self._db, sequence, turn_id))

    def steers(self, turn_id: TurnId) -> tuple[TurnSteeringRequest, ...]:
        return inbox.steers(self._db, turn_id)

    def finish_steers(self, trace: InteractionTrace, previous: InteractionTrace | None) -> tuple[InputChange, ...]:
        return tuple(observation.input_change(row) for row in inbox.finish_steers(self._db, trace, previous))

    def receipt(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str,
                *, replay: SessionInput | None = None) -> SessionInputReceipt | None:
        row = inbox.read(self._db, principal, session_id, request_id)
        if row is None:
            return None
        if replay is not None:
            inbox.check_replay(row, replay)
        tail = self._reader.tail_row(self._db, principal, session_id)
        return self._reader.input_receipt(self._db, principal, session_id, row, tail)

    def enqueue(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput,
                binding: AgentPreset) -> tuple[InputChange, SessionInputReceipt]:
        row = inbox.enqueue(self._db, principal, session_id, item, binding)
        tail = self._reader.tail_row(self._db, principal, session_id)
        return observation.input_change(row), self._reader.input_receipt(self._db, principal, session_id, row, tail)

    def withdraw(self, sequence: int, session_id: SessionId) -> tuple[InputChange, SessionInputReceipt]:
        row = inbox.withdraw(self._db, sequence)
        return observation.input_change(row), inbox.receipt(row, session_id)

    def reject(self, principal: AuthenticatedPrincipal, session_id: SessionId,
               request_id: str, reason: str) -> InputChange | None:
        row = inbox.reject(self._db, principal, session_id, request_id, reason)
        return observation.input_change(row) if row else None

    def team_pending(self, turn_id: TurnId) -> bool:
        return context.team_pending(self._db, turn_id)

    def prior_target(self, message: TeamMessage) -> TurnId | None:
        return context.prior_target(self._db, message)

    def submit_context(self, scope: Scope, fact: InjectedContext, *, closed: bool) -> ContextDelivery:
        return context.submit(self._db, scope, fact, closed=closed)

    def pending_context(self, trace: InteractionTrace, *, targeted: bool, general: bool) -> tuple[InjectedContext, ...]:
        return context.pending(self._db, trace, targeted=targeted, general=general)

    def bind_context(self, trace: InteractionTrace, step: int, facts: tuple[InjectedContext, ...]) -> None:
        context.commit(self._db, trace, step, facts)
