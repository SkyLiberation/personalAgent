"""Persist ordered conversation turns and their committed revisions in SQLite."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from itertools import chain
from pathlib import Path
from typing import Literal

from personal_agent.plugins.core.session_data.deferred_journal import DeferredTurnTransaction
from personal_agent.application.conversation.deferred_results import DeferredTurnState
from personal_agent.application.conversation.errors import (
    ConversationDeferredPending,
    ConversationOperationConflict,
    ConversationTurnBlocked,
)
from personal_agent.plugins.core.session_data.journal import (
    model_work_ready_at,
    session_lock_key,
    validate_revision,
    validate_turn_ref,
)
from personal_agent.plugins.core.session_data.journal_lock import exclusive_run_lock
from personal_agent.application.conversation.models import ActionObservation, InteractionTrace, SessionId
from personal_agent.application.conversation.observation.activity import TurnActivityFacts
from personal_agent.plugins.core.session_data.commits import CommitCodec
from personal_agent.application.conversation.observation.turn_updates import deferred_changes
from personal_agent.application.conversation.session_events import TurnSubscriptions
from personal_agent.application.conversation.session_inbox import input_blocker
from personal_agent.plugins.core.session_data.operations import check_steering_commit
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, TurnId

from . import sqlite_context_inbox, sqlite_plan_mode, sqlite_session_inbox, sqlite_session_model, sqlite_session_sandbox
from . import sqlite_session_observation as observation
from .conversation_revision import encode_revision
from .sqlite_session_goal import SqliteSessionGoalStore, admit_goal_round
from .sqlite_session_reader import TAIL, SessionDecodeCache, SqliteSessionReader
from .sqlite_session_sandbox import SqliteSessionSandboxStore
from .sqlite_session_steps import bind_initial_plan, settle_plan_selection
from .sqlite_task_outcome import SqliteTaskOutcomeReader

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


class SqliteSessionPersistence:
    """Persist ordered revisions and consume steering atomically."""

    def __init__(self, root: Path, codec: CommitCodec) -> None:
        self.subscriptions = TurnSubscriptions()
        self._root = root.resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._database = self._root / "sessions.sqlite3"
        self._cache = SessionDecodeCache()
        self.readonly = SqliteSessionReader(self._root, cache=self._cache)
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA + sqlite_session_inbox.SESSION_INBOX_SCHEMA + sqlite_context_inbox.SCHEMA
                             + sqlite_session_model.SCHEMA + sqlite_plan_mode.SCHEMA + sqlite_session_sandbox.SCHEMA)
        self.observation = observation.SqliteSessionObservation(self.connect, self.readonly, self.subscriptions, codec)
        self.task_outcomes = SqliteTaskOutcomeReader(self.readonly.connect, self.readonly.at_revision, self.readonly.deferred_state)

    def session_sandbox_store(self) -> SqliteSessionSandboxStore:
        return SqliteSessionSandboxStore(self.connect, self.observation, require_session=self.readonly.check_session)

    def ready_model_retry_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        with self.readonly.snapshot() as db:
            rows = db.execute("""SELECT DISTINCT tenant_id, user_id, session_id
                FROM turn_model_work JOIN turn ON turn.id=turn_model_work.turn_id
                WHERE ready_at<=? ORDER BY ready_at""", (datetime.now(UTC).timestamp(),)).fetchall()
        return tuple((AuthenticatedPrincipal(tenant_id=tenant, user_id=user), session) for tenant, user, session in rows)

    def waiting_interaction_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId, Literal["question", "plan-review", "approval", "workspace-approval"]], ...]:
        with self.readonly.snapshot() as db:
            rows = db.execute("""SELECT tenant_id, user_id, session_id, kind FROM turn_waiting_interaction
                JOIN turn ON turn.id=turn_waiting_interaction.turn_id""").fetchall()
        return tuple((AuthenticatedPrincipal(tenant_id=tenant, user_id=user), session, kind)
                     for tenant, user, session, kind in rows)

    @contextmanager
    def open_writer(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> Iterator[None]:
        key = session_lock_key(principal, session_id)
        root = self._root.resolve()
        with exclusive_run_lock(f"file:{os.path.normcase(str(root))}:conversation:{key}",
                                root.parent / "conversation_locks" / f"{key}.lock"):
            with self._cache.scope(principal, session_id):
                yield

    def exclusive_run(self, run_ref: str):
        validate_turn_ref(run_ref)
        root = self._root.resolve()
        return exclusive_run_lock(
            f"file:{os.path.normcase(str(root))}:{run_ref}",
            root / run_ref / ".writer.lock",
        )

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._database)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        return db

    def session_goal_store(self) -> SqliteSessionGoalStore:
        return SqliteSessionGoalStore(self.connect, self.observation)

    def _goal_job_source(self, db: sqlite3.Connection, trace: InteractionTrace | None) -> DeferredTurnTransaction | None:
        if trace is None or trace.goal_job_origin is None:
            return None
        turn_id = trace.goal_job_origin.turn_id
        source = self.readonly.latest(db, turn_id)
        if source is None:
            raise ConversationOperationConflict("Goal 的作业来源不存在")
        return DeferredTurnTransaction(source, self.readonly.deferred_state(db, turn_id) or DeferredTurnState(),
                                       result_turn_open=lambda key: self._is_result_turn_open(db, key))

    def _refresh_goal_readiness(self, db: sqlite3.Connection, source: InteractionTrace, now: datetime) -> None:
        tail = db.execute(TAIL, sqlite_session_inbox.scope_key(source.principal, source.session_id)).fetchone()
        if tail is None or tail[0] == source.turn_id:
            return
        trace = self.readonly.latest(db, tail[0])
        if (trace is None or trace.final_message is not None or trace.goal_job_origin is None
                or trace.goal_job_origin.turn_id != source.turn_id):
            return
        saved = self.readonly.deferred_state(db, trace.turn_id)
        turn = DeferredTurnTransaction(trace, saved or DeferredTurnState(), goal_source=self._goal_job_source(db, trace))
        ready_at = turn.ready_at(now)
        if saved is not None or ready_at is not None:
            self._save_deferred(db, trace.turn_id, turn.state, ready_at)

    @contextmanager
    def turn(self, turn_id: TurnId, *, write: bool = False) -> Iterator[DeferredTurnTransaction]:
        with self.turn_transaction(turn_id, write=write) as (turn, _):
            yield turn

    @contextmanager
    def turn_transaction(self, turn_id: TurnId, *, write: bool) -> Iterator[tuple[DeferredTurnTransaction, observation.SessionTransaction]]:
        with self.observation.transaction(write=write) as tx:
            with self.turn_facts(turn_id, tx, write=write) as turn:
                previous = turn.trace
                yield turn, tx
        if write and turn.trace is not None and turn.trace != previous:
            self._cache.remember(turn.trace)

    @contextmanager
    def turn_facts(
        self, turn_id: TurnId, tx: observation.SessionTransaction, *, write: bool,
    ) -> Iterator[DeferredTurnTransaction]:
        validate_turn_ref(turn_id)
        db = tx.db
        previous = self.readonly.latest(db, turn_id)
        origin_id = previous.job_result.origin.turn_id if previous is not None and previous.job_result else turn_id
        origin = self.readonly.latest(db, origin_id) if origin_id != turn_id else None
        saved = self.readonly.deferred_state(db, origin_id)
        state = saved if saved is not None else DeferredTurnState()
        result_open = lambda ref: self._is_result_turn_open(db, ref)
        source = self._goal_job_source(db, previous)
        source_state = source.state if source is not None else None
        turn = DeferredTurnTransaction(previous, state, origin=origin, result_turn_open=result_open,
            read_turn=lambda ref: self.readonly.latest(db, ref),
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
                trace = bind_initial_plan(trace, tx)
                turn.trace = trace
                turn.goal_source = self._goal_job_source(db, trace)
            self._write_revision(db, turn, trace, previous, session)
            if trace.final_message is not None:
                selection = sqlite_plan_mode.queued(db, scope)
                if selection is not None and selection.target_turn_id == trace.turn_id:
                    settled = selection.model_copy(update={"state": "refused", "reason": "原任务已结束"})
                    settle_plan_selection(tx, scope, settled, trace)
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
            source = self.readonly.latest(db, notice.parent.turn_id)
            state = self.readonly.deferred_state(db, notice.parent.turn_id)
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
        validate_revision(trace, previous, turn.expected_revision)
        queued = sqlite_session_inbox.steers(db, trace.turn_id) if (
            trace.final_message is not None or trace.steering != (previous.steering if previous else ())
        ) else ()
        check_steering_commit(trace, previous, queued)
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
        with self.readonly.snapshot() as db:
            query = """SELECT turn_id, state FROM turn_deferred JOIN turn ON turn_id=turn.id
                       WHERE ready_at<=?"""
            arguments = (now.timestamp(),)
            if principal is not None and session_id is not None:
                query += " AND turn.tenant_id=? AND turn.user_id=? AND turn.session_id=?"
                arguments += sqlite_session_inbox.scope_key(principal, session_id)
            rows = db.execute(query + " ORDER BY ready_at, turn_id", arguments)
            parents = []
            for turn_id, state in rows:
                trace = self.readonly.latest(db, turn_id)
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
            trace = self.readonly.latest(db, turn_id)
            if trace is None:
                raise ConversationOperationConflict("产物写入者缺少所属轮次")
            writer = DeferredTurnState.model_validate_json(state).active_writer_for(
                output_path, turn_finished=trace.final_message is not None,
            )
            if writer is not None:
                return writer
        return None

    def _insert_turn(self, db: sqlite3.Connection, trace: InteractionTrace, session: observation.SessionAppend) -> None:
        queued = sqlite_session_inbox.claim(db, trace)
        scope = (trace.principal.tenant_id, trace.principal.user_id, trace.session_id)
        tail = db.execute(TAIL, scope).fetchone()
        input_role = "system" if trace.goal_round is not None or trace.job_result is not None else "user"
        if (not trace.messages or trace.messages[-1].role != input_role
                or (trace.goal_round is not None and trace.source_platform != "web")):
            raise ConversationOperationConflict("轮次输入与登记的来源不符")
        predecessor = self.readonly.latest(db, tail[0]) if tail is not None else None
        if queued is not None and predecessor is not None and input_blocker(
            predecessor, self.readonly.deferred_state(db, predecessor.turn_id),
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
