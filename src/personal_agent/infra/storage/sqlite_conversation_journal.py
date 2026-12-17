"""Persist ordered conversation turns and their committed revisions in SQLite."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import chain
from pathlib import Path
from typing import Literal

from personal_agent.application.conversation.observation.activity import TurnActivityFacts
from personal_agent.application.conversation.deferred_journal import DeferredTurnTransaction
from personal_agent.application.conversation.deferred_results import DeferredTurnState, result_owner
from personal_agent.application.conversation.errors import (
    ConversationDeferredPending, ConversationOperationConflict, ConversationOperationNotFound, ConversationTurnBlocked,
)
from personal_agent.application.conversation.journal import (
    SESSION_TITLE_LENGTH, InMemoryInteractionJournal, model_work_ready_at, session_lock_key, validate_turn_ref,
)
from personal_agent.application.conversation.journal_lock import exclusive_run_lock
from personal_agent.application.conversation.injected_context import TEAM_PRODUCER, ContextDelivery, InjectedContext, eligible
from personal_agent.application.conversation.team_messaging import TeamMessage
from personal_agent.application.conversation.models import (
    ActionObservation, ConversationAnswerSegment, ConversationMessage, ConversationSessionSummary, FinalMessage, InteractionTrace,
    SessionId, StepModelBinding, TurnSteeringRequest,
)
from personal_agent.application.conversation.observation.turn_updates import deferred_changes
from personal_agent.application.conversation.plan_mode import (
    PlanChange, PlanModeCommand, PlanModeSelection, PlanModeState, PlanReviewResolution, PlanReviewVote,
    direct_user_task, unsafe_execution_actions,
)
from personal_agent.application.conversation.session_inbox import (
    FollowupInput, PendingWebTurn, SessionInput, SessionInputConflict, SessionInputReceipt, submitted_turn_id,
)
from personal_agent.application.conversation.session_model import (
    SavedSessionModel, SessionModelChange, SessionModelFacts, SessionModelUpdate, latest_model_dispatch,
)
from personal_agent.capabilities.contracts.model import ModelSelection
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, TurnId

from .conversation_revision import decode_revision, encode_revision
from .sqlite_session_goal import SqliteSessionGoalStore, admit_goal_round
from .sqlite_session_sandbox import SqliteSessionSandboxStore
from .sqlite_task_outcome import SqliteTaskOutcomeReader
from . import sqlite_context_inbox, sqlite_plan_mode, sqlite_session_inbox, sqlite_session_model, sqlite_session_sandbox
from . import sqlite_session_observation as observation

_SCHEMA = """
CREATE TABLE IF NOT EXISTS turn (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    number INTEGER NOT NULL,
    input_role TEXT NOT NULL CHECK (input_role IN ('user', 'system')),
    input_text TEXT NOT NULL,
    predecessor_id TEXT,
    predecessor_revision INTEGER,
    predecessor_reply TEXT,
    UNIQUE (tenant_id, user_id, session_id, number),
    FOREIGN KEY (predecessor_id, predecessor_revision) REFERENCES revision(turn_id, number)
);
CREATE TABLE IF NOT EXISTS revision (
    turn_id TEXT NOT NULL REFERENCES turn(id),
    number INTEGER NOT NULL,
    facts TEXT NOT NULL,
    PRIMARY KEY (turn_id, number)
);
CREATE TABLE IF NOT EXISTS turn_deferred (
    turn_id TEXT PRIMARY KEY REFERENCES turn(id),
    state TEXT NOT NULL,
    ready_at REAL
);
CREATE INDEX IF NOT EXISTS turn_deferred_ready ON turn_deferred(ready_at) WHERE ready_at IS NOT NULL;
CREATE TABLE IF NOT EXISTS turn_model_work (
    turn_id TEXT PRIMARY KEY REFERENCES turn(id),
    ready_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS turn_model_work_ready ON turn_model_work(ready_at);
CREATE TABLE IF NOT EXISTS turn_waiting_interaction (
    turn_id TEXT PRIMARY KEY REFERENCES turn(id),
    kind TEXT NOT NULL CHECK (kind IN ('question','plan-review','approval','workspace-approval'))
);
"""

_TIMELINE = """
WITH RECURSIVE lineage(id, revision) AS (
    SELECT ?, COALESCE(?, (SELECT MAX(number) FROM revision WHERE turn_id = ?))
    UNION ALL
    SELECT turn.predecessor_id, turn.predecessor_revision
    FROM lineage JOIN turn ON turn.id = lineage.id
    WHERE turn.predecessor_id IS NOT NULL
)
SELECT turn.id, revision.number, turn.input_role, turn.input_text, turn.predecessor_reply
FROM lineage
JOIN turn ON turn.id = lineage.id
LEFT JOIN revision ON revision.turn_id = lineage.id AND revision.number = lineage.revision
ORDER BY turn.number
"""

_TAIL = """SELECT id, number FROM turn WHERE tenant_id=? AND user_id=? AND session_id=?
ORDER BY number DESC LIMIT 1"""


@dataclass(slots=True)
class _DecodedSession:
    principal: AuthenticatedPrincipal
    session_id: SessionId
    traces: dict[str, InteractionTrace] = field(default_factory=dict)


class SqliteInteractionJournal(InMemoryInteractionJournal):
    """Persist ordered revisions and consume steering atomically."""

    def __init__(self, root: Path) -> None:
        super().__init__()
        self._root = root.resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._database = self._root / "sessions.sqlite3"
        self._decoded_session: ContextVar[_DecodedSession | None] = ContextVar(
            "decoded_session", default=None,
        )
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA + sqlite_session_inbox.SESSION_INBOX_SCHEMA + sqlite_context_inbox.SCHEMA
                             + sqlite_session_model.SCHEMA + sqlite_plan_mode.SCHEMA + sqlite_session_sandbox.SCHEMA)
        self.observation = observation.SqliteSessionObservation(self)
        self.task_outcomes = SqliteTaskOutcomeReader(self._connect, self._at_revision, self._deferred_state)

    @staticmethod
    def _require_session(db: sqlite3.Connection, scope: observation.Scope) -> None:
        tenant_id, user_id, session_id = scope
        principal = AuthenticatedPrincipal(tenant_id=tenant_id, user_id=user_id)
        if (db.execute(_TAIL, scope).fetchone() is not None
                or sqlite_session_inbox.reserved(db, principal, session_id)):
            return
        if (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='session_goal_change'").fetchone()
                and db.execute(
                    "SELECT 1 FROM session_goal_change WHERE tenant_id=? AND user_id=? AND session_id=? LIMIT 1", scope,
                ).fetchone()):
            return
        raise ConversationOperationNotFound("会话不存在")

    def require_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        with self.observation.transaction(write=False) as tx:
            self._require_session(tx.db, sqlite_session_inbox.scope_key(principal, session_id))

    def session_sandbox_store(self) -> SqliteSessionSandboxStore:
        return SqliteSessionSandboxStore(self._connect, self.observation, require_session=self._require_session)

    def read_session_model(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionModelFacts:
        scope = sqlite_session_inbox.scope_key(principal, session_id)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            self._require_session(db, scope)
            choice = sqlite_session_model.read(db, scope)
            history = []
            for (turn_id,) in db.execute(
                "SELECT id FROM turn WHERE tenant_id=? AND user_id=? AND session_id=? ORDER BY number DESC", scope,
            ):
                trace = self._latest(db, turn_id)
                if trace is None:
                    raise ConversationOperationConflict("会话模型来源轮次缺少修订")
                history.append(trace)
                if latest_model_dispatch(trace) is not None:
                    break
            return SessionModelFacts(choice, tuple(history))

    def update_session_model(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                             request: SessionModelUpdate, check: Callable[[], None]) -> bool:
        scope = sqlite_session_inbox.scope_key(principal, session_id)
        with self.observation.transaction(write=True) as tx:
            db = tx.db
            self._require_session(db, scope)
            current = sqlite_session_model.read(db, scope)
            if request.expected_revision != current.revision:
                return False
            check()
            if current.selection == request.selection:
                return True
            updated = SavedSessionModel(revision=current.revision + 1, selection=request.selection)
            sqlite_session_model.write(db, scope, updated)
            tx.session(scope).append(SessionModelChange(revision=updated.revision))
        return True

    def begin_main_step(self, scope: ExecutionScope, default: ModelSelection | None,
                        transport_identity: Callable[[ModelSelection], str] | None = None) -> InteractionTrace:
        with self.exclusive_run(scope.turn_id):
            with self._turn_transaction(scope.turn_id, write=True) as (turn, tx):
                trace = turn.trace
                if trace is None:
                    raise ConversationOperationNotFound("轮次不存在")
                if (trace.principal, trace.session_id) != (scope.principal, scope.session_id):
                    raise PermissionError("模型步骤不属于当前会话")
                if trace.preparing_model_step is not None or trace.pending_main_decision is not None:
                    return trace
                trace = self._claim_plan_mode_at_step(trace, tx)
                if trace.final_message is not None:
                    turn.trace = trace
                    return trace
                binding = StepModelBinding()
                if default is not None and not trace.session_id.startswith("child_"):
                    if transport_identity is None:
                        raise ValueError("session model steps require a transport identity reader")
                    selected = sqlite_session_model.read(tx.db, sqlite_session_inbox.scope_key(trace.principal, trace.session_id))
                    selection = selected.selection or default
                    binding = StepModelBinding(selection=selection, selection_revision=selected.revision,
                                               transport_id=transport_identity(selection))
                turn.trace = trace.reserve_main_step(binding)
            return turn.trace

    @staticmethod
    def _plan_selection_change(selection: PlanModeSelection, trace: InteractionTrace | None = None,
                               *, revision: int | None = None) -> PlanChange:
        state = trace.plan_mode if trace is not None else None
        phase = selection.state if selection.state != "applied" else state.phase if state else "planning"
        return PlanChange(turn_id=selection.target_turn_id, plan_id=state.plan_id if state else None,
                          plan_revision=state.revision if state else 0, phase=phase,
                          trace_revision=revision or (trace.revision if trace else None), selection=selection)

    def _settle_plan_selection(self, tx: observation._SessionTransaction, scope: observation.Scope,
                               selection: PlanModeSelection, trace: InteractionTrace, *, revision: int | None = None) -> None:
        sqlite_plan_mode.settle(tx.db, scope, selection)
        tx.session(scope).append(self._plan_selection_change(selection, trace, revision=revision))

    @staticmethod
    def _unsafe_plan_reason(trace: InteractionTrace) -> str | None:
        if trace.plan_mode is not None:
            return None
        actions = unsafe_execution_actions(trace)
        if not actions:
            return None
        observed = {item.action_id: item.capability_id for item in trace.inputs if isinstance(item, ActionObservation)}
        names = tuple(dict.fromkeys(observed.get(action_id, action_id) for action_id in actions))
        return f"已开始非规划安全操作（{'、'.join(names)}），无法追认为事前审阅。"

    @staticmethod
    def _cancel_plan_turn(trace: InteractionTrace) -> InteractionTrace:
        state = trace.plan_mode
        if state is None or not state.active:
            raise ConversationOperationConflict("当前任务没有可取消的规划")
        return trace.model_copy(update={"revision": trace.revision + 1, "plan_mode": state.cancel(),
            "final_message": FinalMessage(disposition="limitation",
                segments=(ConversationAnswerSegment(text="用户已取消规划，本轮结束。"),))})

    def request_plan_mode(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                          command: PlanModeCommand) -> PlanModeSelection:
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        scope = sqlite_session_inbox.scope_key(principal, session_id)
        with self.observation.transaction(write=True) as tx:
            db = tx.db
            if (replayed := sqlite_plan_mode.replay(db, scope, command)) is not None:
                return replayed
            tail_row = self._tail_row(db, principal, session_id)
            tail = self._latest(db, tail_row[0]) if tail_row is not None else None
            active = tail if (tail is not None and direct_user_task(tail) and tail.final_message is None) else None
            if command.target_turn_id is not None and (active is None or active.turn_id != command.target_turn_id):
                raise ConversationOperationNotFound("可规划的用户轮次不存在")
            queued = sqlite_plan_mode.queued(db, scope)
            target_turn_id = active.turn_id if active is not None else None
            selection = PlanModeSelection(client_request_id=command.client_request_id, action=command.action,
                                          target_turn_id=target_turn_id, state="queued")
            if command.action == "enter":
                if queued is not None:
                    raise ConversationOperationConflict("会话已有待生效的规划选择")
                if active is not None:
                    if active.plan_mode is not None and active.plan_mode.active:
                        selection = selection.model_copy(update={"state": "applied"})
                    elif (reason := self._unsafe_plan_reason(active)) is not None:
                        selection = selection.model_copy(update={"state": "refused", "reason": reason})
            else:
                if queued is not None and queued.action == "cancel":
                    raise ConversationOperationConflict("当前规划正在等待取消")
                if queued is not None:
                    dropped = queued.model_copy(update={"state": "cancelled"})
                    sqlite_plan_mode.settle(db, scope, dropped)
                if active is not None and active.plan_mode is not None and active.plan_mode.active:
                    if active.pending_main_decision is None and active.preparing_model_step is None:
                        with self._turn_facts(active.turn_id, tx, write=True) as turn:
                            active = turn.trace = self._cancel_plan_turn(turn.trace)
                        selection = selection.model_copy(update={"state": "cancelled"})
                else:
                    selection = selection.model_copy(update={"state": "cancelled"})
            sqlite_plan_mode.record(db, scope, command, selection)
            tx.session(scope).append(self._plan_selection_change(selection, active))
            return selection

    def resolve_plan_review(self, scope: ExecutionScope, request_id: str, vote: PlanReviewVote, *,
                            channel_available: bool) -> PlanReviewResolution:
        if (prior := self._prior_plan_review(self.get(scope.turn_id), scope, request_id, vote)) is not None:
            return prior
        with self._turn_transaction(scope.turn_id, write=True) as (turn, tx):
            selection = sqlite_plan_mode.queued(tx.db, sqlite_session_inbox.scope_key(scope.principal, scope.session_id))
            if selection is not None and selection.action == "cancel" and selection.target_turn_id == scope.turn_id:
                raise ConversationOperationConflict("本轮规划已有待生效的取消操作")
            return self._write_plan_review(turn, scope, request_id, vote, channel_available=channel_available)

    def _claim_plan_mode_at_step(self, trace: InteractionTrace, tx: observation._SessionTransaction) -> InteractionTrace:
        if not direct_user_task(trace) or trace.final_message is not None:
            return trace
        scope = sqlite_session_inbox.scope_key(trace.principal, trace.session_id)
        selection = sqlite_plan_mode.queued(tx.db, scope)
        if selection is None or selection.target_turn_id != trace.turn_id:
            return trace
        revision = trace.revision + 1
        if selection.action == "cancel":
            cancelled = self._cancel_plan_turn(trace)
            self._settle_plan_selection(tx, scope, selection.model_copy(update={"state": "cancelled"}), cancelled)
            return cancelled
        if (reason := self._unsafe_plan_reason(trace)) is not None:
            refused = selection.model_copy(update={"state": "refused", "reason": reason})
            self._settle_plan_selection(tx, scope, refused, trace, revision=revision)
            return trace
        state = trace.plan_mode
        if state is None:
            state = PlanModeState.enter(trace.turn_id, "explicit", trace.current_step_no)
        elif state.phase == "approved":
            state = state.reopen()
        selected = trace.model_copy(update={"plan_mode": state})
        self._settle_plan_selection(tx, scope, selection.model_copy(update={"state": "applied"}), selected, revision=revision)
        return selected

    def _bind_initial_plan(self, trace: InteractionTrace, tx: observation._SessionTransaction) -> InteractionTrace:
        if not direct_user_task(trace):
            return trace
        scope = sqlite_session_inbox.scope_key(trace.principal, trace.session_id)
        user_input = sqlite_session_inbox.head(tx.db, trace.principal, trace.session_id)
        if user_input is None or trace.turn_id != submitted_turn_id(trace.principal, trace.session_id, user_input[1]):
            return trace
        pending = sqlite_plan_mode.queued(tx.db, scope)
        one_shot = pending if pending is not None and pending.target_turn_id is None and pending.action == "enter" else None
        if not (sqlite_session_inbox.requests_plan_mode(user_input) or one_shot is not None):
            return trace
        selected = trace.model_copy(update={"plan_mode": PlanModeState.enter(trace.turn_id, "explicit", 0)})
        if one_shot is not None:
            applied = one_shot.model_copy(update={"state": "applied", "target_turn_id": trace.turn_id})
            self._settle_plan_selection(tx, scope, applied, selected)
        return selected

    def ready_plan_mode_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT tenant_id,user_id,session_id FROM session_plan_selection
                WHERE json_extract(result,'$.state')='queued' AND json_extract(result,'$.target_turn_id') IS NOT NULL
                ORDER BY sequence""").fetchall()
        return tuple((AuthenticatedPrincipal(tenant_id=tenant, user_id=user), session) for tenant, user, session in rows)

    def has_queued_plan_mode(self, trace: InteractionTrace) -> bool:
        with closing(self._connect()) as db:
            selection = sqlite_plan_mode.queued(db, sqlite_session_inbox.scope_key(trace.principal, trace.session_id))
        return selection is not None and selection.target_turn_id == trace.turn_id

    def settle_queued_plan_cancellation(self, trace: InteractionTrace) -> bool:
        if not direct_user_task(trace) or trace.plan_mode is None or not trace.plan_mode.active:
            return False
        if not self.has_queued_plan_mode(trace):
            return False
        scope = sqlite_session_inbox.scope_key(trace.principal, trace.session_id)
        with self._turn_transaction(trace.turn_id, write=True) as (turn, tx):
            active = turn.trace
            selection = sqlite_plan_mode.queued(tx.db, scope)
            if (selection is None or selection.action != "cancel" or selection.target_turn_id != trace.turn_id
                    or active is None or active.final_message is not None
                    or active.pending_main_decision is not None or active.preparing_model_step is not None):
                return False
            turn.trace = self._cancel_plan_turn(active)
            self._settle_plan_selection(tx, scope, selection.model_copy(update={"state": "cancelled"}), turn.trace)
            return True

    def inject_context(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                       fact: InjectedContext, *, goal_session_exists: bool = False) -> ContextDelivery:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            scope = sqlite_session_inbox.scope_key(principal, session_id)
            if fact.target_turn_id is not None:
                trace = self._latest(db, fact.target_turn_id)
                if trace is None or (trace.principal, trace.session_id) != (principal, session_id):
                    raise ConversationOperationNotFound("轮次不存在")
                closed = not eligible(trace, fact.target_turn_id)
            else:
                if (not goal_session_exists and db.execute(_TAIL, scope).fetchone() is None
                        and not sqlite_session_inbox.reserved(db, principal, session_id)):
                    raise ConversationOperationNotFound("会话不存在")
                closed = False
            return sqlite_context_inbox.submit(db, scope, fact, closed=closed)

    @contextmanager
    def watch_step_input(self, scope: ExecutionScope, hint: Callable[[], None]) -> Iterator[Callable[[], bool]]:
        """Subscribe before the initial read, using the same pending facts as model registration."""
        turn_id, session_id = scope.turn_id, scope.session_id
        if turn_id is None or session_id is None:
            raise PermissionError("等待输入需要当前会话轮次")

        def pending() -> bool:
            with self._turn_transaction(turn_id, write=False) as (turn, tx):
                trace = turn.trace
                if (trace is None or trace.final_message is not None
                        or (trace.principal, trace.session_id) != (scope.principal, session_id)):
                    raise PermissionError("等待输入的会话轮次不可用")
                return bool(sqlite_context_inbox.team_pending(tx.db, turn_id)
                            or sqlite_session_inbox.steers(tx.db, turn_id)
                            or turn.pending_step(result_owner(trace)))

        with self.observation.subscribe(scope.principal, session_id, hint):
            yield pending

    def queue_team_message(self, message: TeamMessage) -> TurnId | None:
        parent = message.sender.root
        with self._turn_transaction(parent.turn_id, write=True) as (turn, tx):
            trace = turn.require_turn(parent)
            if trace.final_message is not None or parent in turn.state.closed_parents:
                raise PermissionError("团队所属任务已结束")

            def finished(ref: TurnId) -> bool:
                child = self._latest(tx.db, ref)
                return child is not None and child.final_message is not None

            target = sqlite_context_inbox.prior_target(tx.db, message) or message.target(turn.state, finished)
            if target is None:
                return None
            fact = InjectedContext(producer=TEAM_PRODUCER, event_id=message.event_id,
                                   target_turn_id=target, text=message.text)
            scope = sqlite_session_inbox.scope_key(parent.principal, message.recipient)
            sqlite_context_inbox.submit(tx.db, scope, fact, closed=False)
        self.observation.notify(scope)
        return target

    def pending_context(self, trace: InteractionTrace) -> tuple[InjectedContext, ...]:
        with closing(self._connect()) as db:
            return sqlite_context_inbox.pending(db, trace)

    def submit_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput,
                             *, binding: AgentPreset, goal_session_exists: bool = False) -> SessionInputReceipt:
        scope = sqlite_session_inbox.scope_key(principal, session_id)
        with self.observation.transaction(write=True) as tx:
            db = tx.db
            existing = sqlite_session_inbox.read(db, principal, session_id, item.client_request_id)
            tail_row = db.execute(_TAIL, scope).fetchone()
            if existing is not None:
                sqlite_session_inbox.check_replay(existing, item)
                return self._input_receipt(db, principal, session_id, existing, tail_row)
            exists = tail_row is not None or goal_session_exists
            reserved = sqlite_session_inbox.reserved(db, principal, session_id)
            if isinstance(item, FollowupInput):
                if item.create_session and (exists or reserved):
                    raise SessionInputConflict("session_exists")
                if not item.create_session and not (exists or reserved):
                    raise ConversationOperationNotFound("会话不存在")
            else:
                trace = self._latest(db, item.target_turn_id)
                if trace is None or (trace.principal, trace.session_id) != (principal, session_id):
                    raise ConversationOperationNotFound("轮次不存在")
                if tail_row is None or tail_row[0] != item.target_turn_id:
                    raise SessionInputConflict("target_closed", item.target_turn_id)
                state = self._deferred_state(db, item.target_turn_id)
                self.ensure_steering_open(trace, state)
            if tail_row is not None:
                recorded = self._latest(db, tail_row[0]).agent_binding
            else:
                first = sqlite_session_inbox.head(db, principal, session_id)
                recorded = sqlite_session_inbox.agent_binding(first) if first is not None else None
            if recorded is not None and recorded != binding:
                raise ConversationOperationConflict("会话预设已变化")
            row = sqlite_session_inbox.enqueue(db, principal, session_id, item, binding)
            tx.session(scope).append(observation.input_change(row))
            return self._input_receipt(db, principal, session_id, row, tail_row)

    def _input_receipt(self, db, principal, session_id, row, tail_row) -> SessionInputReceipt:
        trace = self._latest(db, row[5]) if row[5] is not None else None
        blocker, reason = None, None
        if row[3] == "queued" and row[2] == "followup":
            first = sqlite_session_inbox.head(db, principal, session_id)
            if first[0] != row[0]:
                reason = "earlier_input"
            if tail_row is not None:
                tail = self._latest(db, tail_row[0])
                state = self._deferred_state(db, tail.turn_id)
                reason = self.input_blocker(tail, state) or reason
                blocker = tail if reason != "earlier_input" and reason is not None else None
        return sqlite_session_inbox.receipt(row, session_id, trace=trace, blocker=blocker, reason=reason)

    def session_inputs(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, after: int = 0,
                       limit: int = 100, goal_session_exists: bool = False) -> tuple[SessionInputReceipt, ...]:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            tail = db.execute(_TAIL, sqlite_session_inbox.scope_key(principal, session_id)).fetchone()
            rows = sqlite_session_inbox.rows(db, principal, session_id, after, limit)
            if not rows and tail is None and not goal_session_exists:
                if not sqlite_session_inbox.rows(db, principal, session_id, 0, 1):
                    raise ConversationOperationNotFound("会话不存在")
            return tuple(self._input_receipt(db, principal, session_id, row, tail) for row in rows)

    def session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str,
                      *, replay: SessionInput | None = None) -> SessionInputReceipt | None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            row = sqlite_session_inbox.read(db, principal, session_id, request_id)
            if row is None:
                return None
            if replay is not None:
                sqlite_session_inbox.check_replay(row, replay)
            tail = db.execute(_TAIL, sqlite_session_inbox.scope_key(principal, session_id)).fetchone()
            return self._input_receipt(db, principal, session_id, row, tail)

    def withdraw_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                               request_id: str) -> SessionInputReceipt:
        with self.observation.transaction(write=True) as tx:
            db = tx.db
            before = sqlite_session_inbox.read(db, principal, session_id, request_id)
            row = sqlite_session_inbox.withdraw(db, principal, session_id, request_id)
            if before[3] != row[3]:
                tx.session(sqlite_session_inbox.scope_key(principal, session_id)).append(observation.input_change(row))
            return sqlite_session_inbox.receipt(row, session_id)

    def reject_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                             request_id: str, reason: str) -> None:
        with self.observation.transaction(write=True) as tx:
            row = sqlite_session_inbox.reject(tx.db, principal, session_id, request_id, reason)
            if row is not None:
                tx.session(sqlite_session_inbox.scope_key(principal, session_id)).append(observation.input_change(row))

    def pending_followup(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> PendingWebTurn | None:
        with closing(self._connect()) as db:
            row = sqlite_session_inbox.head(db, principal, session_id)
            if row is None:
                return None
            return sqlite_session_inbox.pending(row, principal, session_id, submitted_turn_id(principal, session_id, row[1]))

    def pending_followup_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            ready = []
            for principal, session_id in sqlite_session_inbox.waiting_sessions(db):
                row = db.execute(_TAIL, sqlite_session_inbox.scope_key(principal, session_id)).fetchone()
                tail = self._latest(db, row[0]) if row is not None else None
                if tail is None:
                    ready.append((principal, session_id))
                    continue
                reason = self.input_blocker(tail, self._deferred_state(db, tail.turn_id))
                if reason in {None, "running"} or (reason == "waiting_results" and sqlite_session_inbox.steers(db, tail.turn_id)):
                    ready.append((principal, session_id))
            return tuple(ready)

    def ready_model_retry_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT DISTINCT tenant_id, user_id, session_id
                FROM turn_model_work JOIN turn ON turn.id=turn_model_work.turn_id
                WHERE ready_at<=? ORDER BY ready_at""", (datetime.now(UTC).timestamp(),)).fetchall()
        return tuple((AuthenticatedPrincipal(tenant_id=tenant, user_id=user), session) for tenant, user, session in rows)

    def waiting_interaction_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId, Literal["question", "plan-review", "approval", "workspace-approval"]], ...]:
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT tenant_id, user_id, session_id, kind FROM turn_waiting_interaction
                JOIN turn ON turn.id=turn_waiting_interaction.turn_id""").fetchall()
        return tuple((AuthenticatedPrincipal(tenant_id=tenant, user_id=user), session, kind)
                     for tenant, user, session, kind in rows)

    def is_bound_followup(self, turn_id: TurnId) -> bool:
        with closing(self._connect()) as db:
            return sqlite_session_inbox.bound(db, turn_id)

    @contextmanager
    def exclusive_session(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> Iterator[None]:
        key = session_lock_key(principal, session_id)
        root = self._root.resolve()
        with exclusive_run_lock(f"file:{os.path.normcase(str(root))}:conversation:{key}",
                                root.parent / "conversation_locks" / f"{key}.lock"):
            token = self._decoded_session.set(_DecodedSession(principal, session_id))
            try:
                yield
            finally:
                self._decoded_session.reset(token)

    def exclusive_run(self, run_ref: str):
        validate_turn_ref(run_ref)
        root = self._root.resolve()
        return exclusive_run_lock(
            f"file:{os.path.normcase(str(root))}:{run_ref}",
            root / run_ref / ".writer.lock",
        )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._database)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        return db

    def session_goal_store(self) -> SqliteSessionGoalStore:
        return SqliteSessionGoalStore(self._connect, self.observation)

    def _remember(self, trace: InteractionTrace) -> None:
        session = self._decoded_session.get()
        if session is not None and trace.principal == session.principal and trace.session_id == session.session_id:
            session.traces[trace.turn_id] = trace

    def _trace(
        self, db: sqlite3.Connection, run_ref: str, revision: int, messages: tuple[ConversationMessage, ...],
    ) -> InteractionTrace:
        session = self._decoded_session.get()
        cached = session.traces.get(run_ref) if session is not None else None
        if cached is not None and cached.revision == revision and cached.messages == messages:
            return cached
        with closing(db.execute(
            "SELECT number, facts FROM revision WHERE turn_id = ? AND number <= ? ORDER BY number DESC",
            (run_ref, revision),
        )) as revisions:
            trace = decode_revision(revisions, revision=revision, messages=messages)
        self._remember(trace)
        return trace

    def _decode_timeline(
        self, db: sqlite3.Connection, rows: list[tuple[str, int | None, str, str, str | None]], *, all_turns: bool,
    ) -> tuple[InteractionTrace, ...]:
        messages: list[ConversationMessage] = []
        traces: list[InteractionTrace] = []
        tail = len(rows) - 1
        for index, (run_ref, revision, input_role, input_text, previous_reply) in enumerate(rows):
            if previous_reply is not None:
                messages.append(ConversationMessage(role="assistant", content=previous_reply))
            messages.append(ConversationMessage(role=input_role, content=input_text))
            if not all_turns and index != tail:
                continue
            if revision is None:
                raise ConversationOperationConflict("会话前驱修订未提交")
            traces.append(self._trace(db, run_ref, revision, tuple(messages)))
        return tuple(traces)

    def _latest(self, db: sqlite3.Connection, run_ref: str) -> InteractionTrace | None:
        session = self._decoded_session.get()
        cached = session.traces.get(run_ref) if session is not None else None
        if cached is not None:
            (latest_revision,) = db.execute("SELECT MAX(number) FROM revision WHERE turn_id = ?", (run_ref,)).fetchone()
            if latest_revision == cached.revision:
                return cached
        rows = db.execute(_TIMELINE, (run_ref, None, run_ref)).fetchall()
        return self._decode_timeline(db, rows, all_turns=False)[0] if rows else None

    def get(self, turn_id: str) -> InteractionTrace | None:
        validate_turn_ref(turn_id)
        with closing(self._connect()) as db:
            return self._latest(db, turn_id)

    def put(self, trace: InteractionTrace, *, expected_revision: int | None = None) -> None:
        with self.exclusive_run(trace.turn_id), self._deferred_turn(trace.turn_id, write=True) as turn:
            turn.trace = trace
            turn.expected_revision = expected_revision

    @staticmethod
    def _deferred_state(db: sqlite3.Connection, turn_id: TurnId) -> DeferredTurnState | None:
        row = db.execute("SELECT state FROM turn_deferred WHERE turn_id=?", (turn_id,)).fetchone()
        return DeferredTurnState.model_validate_json(row[0]) if row is not None else None

    def _goal_job_source(self, db: sqlite3.Connection, trace: InteractionTrace | None) -> DeferredTurnTransaction | None:
        if trace is None or trace.goal_job_origin is None:
            return None
        turn_id = trace.goal_job_origin.turn_id
        source = self._latest(db, turn_id)
        if source is None:
            raise ConversationOperationConflict("Goal 的作业来源不存在")
        return DeferredTurnTransaction(source, self._deferred_state(db, turn_id) or DeferredTurnState(),
                                       result_turn_open=lambda key: self._is_result_turn_open(db, key))

    def _refresh_goal_readiness(self, db: sqlite3.Connection, source: InteractionTrace, now: datetime) -> None:
        tail = db.execute(_TAIL, sqlite_session_inbox.scope_key(source.principal, source.session_id)).fetchone()
        if tail is None or tail[0] == source.turn_id:
            return
        trace = self._latest(db, tail[0])
        if (trace is None or trace.final_message is not None or trace.goal_job_origin is None
                or trace.goal_job_origin.turn_id != source.turn_id):
            return
        saved = self._deferred_state(db, trace.turn_id)
        turn = DeferredTurnTransaction(trace, saved or DeferredTurnState(), goal_source=self._goal_job_source(db, trace))
        ready_at = turn.ready_at(now)
        if saved is not None or ready_at is not None:
            self._save_deferred(db, trace.turn_id, turn.state, ready_at)

    @contextmanager
    def _deferred_turn(self, turn_id: TurnId, *, write: bool = False) -> Iterator[DeferredTurnTransaction]:
        with self._turn_transaction(turn_id, write=write) as (turn, _):
            yield turn

    @contextmanager
    def _turn_transaction(self, turn_id: TurnId, *, write: bool) -> Iterator[tuple[DeferredTurnTransaction, observation._SessionTransaction]]:
        with self.observation.transaction(write=write) as tx:
            with self._turn_facts(turn_id, tx, write=write) as turn:
                previous = turn.trace
                yield turn, tx
        if write and turn.trace is not None and turn.trace != previous:
            self._remember(turn.trace)

    @contextmanager
    def _turn_facts(
        self, turn_id: TurnId, tx: observation._SessionTransaction, *, write: bool,
    ) -> Iterator[DeferredTurnTransaction]:
        validate_turn_ref(turn_id)
        db = tx.db
        previous = self._latest(db, turn_id)
        origin_id = previous.job_result.origin.turn_id if previous is not None and previous.job_result else turn_id
        origin = self._latest(db, origin_id) if origin_id != turn_id else None
        saved = self._deferred_state(db, origin_id)
        state = saved if saved is not None else DeferredTurnState()
        result_open = lambda ref: self._is_result_turn_open(db, ref)
        source = self._goal_job_source(db, previous)
        source_state = source.state if source is not None else None
        turn = DeferredTurnTransaction(previous, state, origin=origin, result_turn_open=result_open,
            workspace_writer=lambda path: self._find_workspace_writer(db, path), goal_source=source)
        yield turn
        trace = turn.trace
        if not write or trace is None:
            return
        scope = sqlite_session_inbox.scope_key(trace.principal, trace.session_id)
        session = tx.session(scope)
        revision_changed = trace != previous
        if revision_changed:
            if previous is None:
                trace = self._bind_initial_plan(trace, tx)
                turn.trace = trace
                turn.goal_source = self._goal_job_source(db, trace)
            self._write_revision(db, turn, trace, previous, session)
            if trace.final_message is not None:
                selection = sqlite_plan_mode.queued(db, scope)
                if selection is not None and selection.target_turn_id == trace.turn_id:
                    settled = selection.model_copy(update={"state": "refused", "reason": "原任务已结束"})
                    self._settle_plan_selection(tx, scope, settled, trace)
        if turn.new_result is not None:
            new_result = turn.new_result
            result_session = tx.session(sqlite_session_inbox.scope_key(new_result.principal, new_result.session_id))
            self._write_revision(db, DeferredTurnTransaction(new_result, turn.state, origin=turn.source),
                                 new_result, None, result_session)
            for change in observation.turn_updates(db, new_result, None, state=None, prior_state=None):
                result_session.append(change)
        now = datetime.now(UTC)
        if source is not None and source.state != source_state:
            self._save_deferred(db, source.trace.turn_id, source.state, source.ready_at(now))
        waiting = turn.state.waiting
        if waiting and not waiting.wake_requested and sqlite_context_inbox.team_pending(db, trace.turn_id):
            turn.state = turn.state.model_copy(update={"waiting": waiting.model_copy(update={"wake_requested": True})})
        ready_at = turn.ready_at(now)
        if turn.state != state or (revision_changed and (saved is not None or ready_at is not None)):
            self._save_deferred(db, origin_id, turn.state, ready_at)
        if (turn.source is not None and turn.goal_source is None and
                (turn.state.deliveries != state.deliveries or turn.state.closed_parents != state.closed_parents)):
            self._refresh_goal_readiness(db, turn.source, now)
        if self.subscriptions and TurnActivityFacts.from_committed(trace, turn.state).terminal is not None:
            tx.finished.add(trace.turn_scope)
        if trace.source_platform == "web" and not trace.session_id.startswith("child_"):
            for change in chain(observation.turn_updates(db, trace, previous, state=turn.state, prior_state=state),
                                deferred_changes(state, turn.state, trace)):
                session.append(change)
            if source is not None and source.state != source_state:
                for change in deferred_changes(source_state, source.state, trace):
                    session.append(change)

    @staticmethod
    def _is_result_turn_open(db: sqlite3.Connection, turn_id: TurnId) -> bool:
        # A result turn remains resumable until the latest revision records a final.
        row = db.execute("""SELECT json_type(facts, '$.job_result'), json_type(facts, '$.final_message')
                           FROM revision WHERE turn_id=? AND json_type(facts, '$.format') IS NULL
                           ORDER BY number DESC LIMIT 1""", (turn_id,)).fetchone()
        return row is not None and row[0] == "object" and row[1] in {None, "null"}

    @staticmethod
    def _save_deferred(db: sqlite3.Connection, turn_id: TurnId, state: DeferredTurnState, ready_at: float | None) -> None:
        db.execute("""INSERT INTO turn_deferred(turn_id, state, ready_at) VALUES (?, ?, ?)
                      ON CONFLICT(turn_id) DO UPDATE SET state=excluded.state, ready_at=excluded.ready_at""",
                   (turn_id, state.model_dump_json(), ready_at))

    def _commit_job_outputs(self, db: sqlite3.Connection, turn: DeferredTurnTransaction,
                            trace: InteractionTrace, previous: InteractionTrace | None, session: observation.SessionAppend) -> None:
        for item in trace.inputs[len(previous.inputs) if previous is not None else 0:]:
            notice = item.consumed_notice if isinstance(item, ActionObservation) else None
            if notice is None:
                continue
            if turn.consume_local_job_output(notice, trace):
                continue
            source = self._latest(db, notice.parent.turn_id)
            state = self._deferred_state(db, notice.parent.turn_id)
            if source is None or state is None:
                raise ConversationOperationConflict("后台输出来源不存在")
            delivery = DeferredTurnTransaction(source, state, result_turn_open=lambda key: self._is_result_turn_open(db, key))
            delivery.consume_job_output(notice, trace)
            if source.source_platform == "web" and not source.session_id.startswith("child_"):
                for change in deferred_changes(state, delivery.state, trace):
                    session.append(change)
            self._save_deferred(db, notice.parent.turn_id, delivery.state, delivery.ready_at(datetime.now(UTC)))

    def _write_revision(
        self, db: sqlite3.Connection, turn: DeferredTurnTransaction,
        trace: InteractionTrace, previous: InteractionTrace | None, session: observation.SessionAppend,
    ) -> None:
        self._check_revision(trace, previous, turn.expected_revision)
        queued = sqlite_session_inbox.steers(db, trace.turn_id) if (
            trace.final_message is not None or trace.steering != (previous.steering if previous else ())
        ) else ()
        self.check_steering_commit(trace, previous, queued)
        if (trace.final_message is not None and trace.final_message.disposition == "answer"
                and sqlite_context_inbox.team_pending(db, trace.turn_id)):
            raise ConversationDeferredPending(unread=True)
        self._commit_job_outputs(db, turn, trace, previous, session)
        turn.close_after_workspace_rejection()
        turn.check_final(previous)
        turn.check_delivery_inputs(previous)
        if previous is None:
            self._insert_turn(db, trace, session)
        db.execute("INSERT INTO revision VALUES (?, ?, ?)", (
            trace.turn_id, trace.revision, encode_revision(trace, previous),
        ))
        ready_at = model_work_ready_at(trace)
        def interaction_kind(turn: InteractionTrace | None):
            if turn is not None and turn.pending_question is not None:
                return "question"
            if turn is not None and turn.pending_plan_review is not None:
                return "plan-review"
            if turn is not None and turn.pending_workspace_approval is not None:
                return "workspace-approval"
            return "approval" if turn is not None and turn.pending_mcp_approval is not None else None

        kind = interaction_kind(trace)
        if kind != interaction_kind(previous):
            if kind is None:
                db.execute("DELETE FROM turn_waiting_interaction WHERE turn_id=?", (trace.turn_id,))
            else:
                db.execute("""INSERT INTO turn_waiting_interaction VALUES (?, ?)
                    ON CONFLICT(turn_id) DO UPDATE SET kind=excluded.kind""", (trace.turn_id, kind))
        if ready_at != (model_work_ready_at(previous) if previous is not None else None):
            if ready_at is None:
                db.execute("DELETE FROM turn_model_work WHERE turn_id=?", (trace.turn_id,))
            else:
                db.execute("""INSERT INTO turn_model_work VALUES (?, ?)
                    ON CONFLICT(turn_id) DO UPDATE SET ready_at=excluded.ready_at""", (trace.turn_id, ready_at))
        sqlite_context_inbox.commit(db, trace, previous)
        if queued:
            for row in sqlite_session_inbox.finish_steers(db, trace, previous):
                session.append(observation.input_change(row))

    def ready_deferred_turns(self, *, principal: AuthenticatedPrincipal | None = None,
                             session_id: SessionId | None = None) -> tuple[ParentTaskBinding, ...]:
        now = datetime.now(UTC)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            query = """SELECT turn_id, state FROM turn_deferred JOIN turn ON turn_id=turn.id
                       WHERE ready_at<=?"""
            arguments = (now.timestamp(),)
            if principal is not None and session_id is not None:
                query += " AND turn.tenant_id=? AND turn.user_id=? AND turn.session_id=?"
                arguments += sqlite_session_inbox.scope_key(principal, session_id)
            rows = db.execute(query + " ORDER BY ready_at, turn_id", arguments)
            parents = []
            for turn_id, state in rows:
                trace = self._latest(db, turn_id)
                turn = DeferredTurnTransaction(trace, DeferredTurnState.model_validate_json(state),
                    result_turn_open=lambda key: self._is_result_turn_open(db, key),
                    goal_source=self._goal_job_source(db, trace))
                parents.extend(turn.ready_parents(now))
            return tuple(parents)

    def _find_workspace_writer(self, db: sqlite3.Connection, output_path: str) -> str | None:
        rows = db.execute("""SELECT DISTINCT deferred.turn_id, deferred.state
                             FROM turn_deferred AS deferred, json_each(deferred.state, '$.reservations') AS reservation,
                                  json_each(reservation.value, '$.output_paths') AS output
                             WHERE output.value=?""", (output_path,))
        for turn_id, state in rows:
            trace = self._latest(db, turn_id)
            if trace is None:
                raise ConversationOperationConflict("产物写入者缺少所属轮次")
            writer = DeferredTurnState.model_validate_json(state).active_writer_for(
                output_path, turn_finished=trace.final_message is not None,
            )
            if writer is not None:
                return writer
        return None

    def pending_steering(self, run_ref: str) -> tuple[TurnSteeringRequest, ...]:
        with closing(self._connect()) as db:
            return sqlite_session_inbox.steers(db, run_ref)

    def _insert_turn(self, db: sqlite3.Connection, trace: InteractionTrace, session: observation.SessionAppend) -> None:
        queued = sqlite_session_inbox.claim(db, trace)
        scope = (trace.principal.tenant_id, trace.principal.user_id, trace.session_id)
        tail = db.execute(_TAIL, scope).fetchone()
        input_role = "system" if trace.goal_round is not None or trace.job_result is not None else "user"
        if (not trace.messages or trace.messages[-1].role != input_role
                or (trace.goal_round is not None and trace.source_platform != "web")):
            raise ConversationOperationConflict("轮次输入与登记的来源不符")
        predecessor = self._latest(db, tail[0]) if tail is not None else None
        if queued is not None and predecessor is not None and self.input_blocker(
            predecessor, self._deferred_state(db, predecessor.turn_id),
        ) is not None:
            raise ConversationTurnBlocked(predecessor.turn_id)
        if predecessor is None:
            if len(trace.messages) != 1:
                raise ConversationOperationConflict("新会话只能提交本次用户输入")
            number, parent_id, parent_revision, parent_reply = 1, None, None, None
        else:
            if (len(trace.messages) != len(predecessor.messages) + 2
                    or trace.messages[-2].role != "assistant"
                    or trace.messages[:-2] != predecessor.messages):
                raise ConversationOperationConflict("已提交的会话前驱变化，请重新提交")
            number = tail[1] + 1
            parent_id, parent_revision = predecessor.turn_id, predecessor.revision
            parent_reply = trace.messages[-2].content
        db.execute("INSERT INTO turn VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            trace.turn_id, *scope, number, input_role, trace.messages[-1].content,
            parent_id, parent_revision, parent_reply,
        ))
        if queued is not None:
            session.append(observation.input_change(sqlite_session_inbox.bind(db, queued, trace.turn_id)))
        if trace.goal_round is not None:
            admit_goal_round(db, trace.principal, trace.session_id, trace.goal_round, trace.turn_id, trace.goal_job_origin,
                             session=session)

    def _tail_row(self, db: sqlite3.Connection, principal: AuthenticatedPrincipal, session_id: SessionId):
        return db.execute(_TAIL, sqlite_session_inbox.scope_key(principal, session_id)).fetchone()

    def get_revision(self, turn_id: TurnId, revision: int) -> InteractionTrace | None:
        """Open a consistent snapshot for an independent diagnostics read."""
        validate_turn_ref(turn_id)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            return self._at_revision(db, turn_id, revision)

    def _at_revision(self, db: sqlite3.Connection, turn_id: TurnId, revision: int) -> InteractionTrace | None:
        if not db.execute("SELECT 1 FROM revision WHERE turn_id=? AND number=?", (turn_id, revision)).fetchone():
            return None
        rows = db.execute(_TIMELINE, (turn_id, revision, turn_id)).fetchall()
        return self._decode_timeline(db, rows, all_turns=False)[0] if rows else None

    def _session_runs(self, db: sqlite3.Connection, principal: AuthenticatedPrincipal,
                      session_id: SessionId) -> tuple[InteractionTrace, ...]:
        rows = db.execute(
            """SELECT turn.id, revision.number, turn.input_role, turn.input_text, turn.predecessor_reply
            FROM turn JOIN revision ON revision.turn_id = turn.id
            AND revision.number = (SELECT MAX(r.number) FROM revision r WHERE r.turn_id = turn.id)
            WHERE turn.tenant_id=? AND turn.user_id=? AND turn.session_id=? ORDER BY turn.number""",
            (principal.tenant_id, principal.user_id, session_id),
        ).fetchall()
        return self._decode_timeline(db, rows, all_turns=True)

    def session_runs(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> tuple[InteractionTrace, ...]:
        with closing(self._connect()) as db:
            return self._session_runs(db, principal, session_id)

    def list_sessions(self, *, principal: AuthenticatedPrincipal) -> tuple[ConversationSessionSummary, ...]:
        with closing(self._connect()) as db:
            rows = db.execute(
                """WITH tails AS (
                    SELECT tenant_id, user_id, session_id, MAX(number) AS number
                    FROM turn WHERE tenant_id=? AND user_id=?
                    GROUP BY tenant_id, user_id, session_id
                )
                SELECT tails.session_id,
                    CASE WHEN first.input_role='user' THEN first.input_text
                         ELSE json_extract(initial.facts, '$.goal_round.objective') END,
                    latest.id
                FROM tails
                JOIN turn AS first USING (tenant_id, user_id, session_id)
                JOIN turn AS latest USING (tenant_id, user_id, session_id)
                JOIN revision AS initial ON initial.turn_id=first.id AND initial.number=1
                WHERE first.number=1 AND latest.number=tails.number
                ORDER BY latest.rowid DESC""",
                (principal.tenant_id, principal.user_id),
            ).fetchall()
            reservations = db.execute("""SELECT i.session_id,i.text,NULL FROM session_input i
                WHERE i.tenant_id=? AND i.user_id=? AND i.creates_session=1 AND i.state='queued'
                  AND NOT EXISTS (SELECT 1 FROM turn t WHERE (t.tenant_id,t.user_id,t.session_id)
                                  = (i.tenant_id,i.user_id,i.session_id))
                ORDER BY i.sequence DESC""", (principal.tenant_id, principal.user_id)).fetchall()
            return tuple(
                ConversationSessionSummary(
                    session_id=session_id, title=text[:SESSION_TITLE_LENGTH],
                    latest_turn_id=turn_id,
                )
                for session_id, text, turn_id in (*reservations, *rows)
            )

    def last_turn(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> InteractionTrace | None:
        with closing(self._connect()) as db:
            tail = db.execute(_TAIL, (principal.tenant_id, principal.user_id, session_id)).fetchone()
            return self._latest(db, tail[0]) if tail is not None else None

    def read_frozen_history(self, trace: InteractionTrace) -> tuple[InteractionTrace, ...]:
        """Read the requested revision and its frozen predecessors."""
        with closing(self._connect()) as db:
            run_ref = trace.turn_id
            rows = db.execute(_TIMELINE, (run_ref, trace.revision, run_ref)).fetchall()
            return self._decode_timeline(db, rows, all_turns=True)
