"""Index and read task references at a committed session watermark."""

from collections.abc import Callable, Sequence
from contextlib import closing
from functools import cache
import sqlite3

from pydantic import TypeAdapter

from personal_agent.application.conversation.deferred_results import DeferredTurnState
from personal_agent.application.conversation.errors import ConversationOperationConflict, ConversationOperationNotFound
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.observation.session_observation import (
    Change, DeferredChange, InputChange, TurnChange, TurnObservationFact,
)
from personal_agent.application.conversation.observation.task_outcome import (
    TaskMessage, TaskOutcomeRead, TaskPagePosition, TaskRequest, TaskSource, TaskSupplement, TaskTurnFact,
    TaskWatermarkExpired, TaskWork,
)
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId, TurnId

from .sqlite_session_inbox import scope_key
from . import sqlite_turn_messages


SCHEMA = """
CREATE TABLE IF NOT EXISTS session_task_item (
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    origin_turn_id TEXT NOT NULL REFERENCES turn(id),
    seq INTEGER NOT NULL,
    ordinal INTEGER NOT NULL,
    item_no INTEGER NOT NULL,
    is_origin INTEGER NOT NULL CHECK (is_origin IN (0, 1)),
    PRIMARY KEY (tenant_id, user_id, session_id, origin_turn_id, seq, ordinal, item_no),
    FOREIGN KEY (tenant_id, user_id, session_id, seq)
        REFERENCES session_change(tenant_id, user_id, session_id, seq) ON DELETE CASCADE
) WITHOUT ROWID;
"""
_TASK_SCOPE = "i.tenant_id=? AND i.user_id=? AND i.session_id=? AND i.origin_turn_id=?"
_SESSION_SCOPE = "tenant_id=? AND user_id=? AND session_id=?"
_JOIN_COMMIT = """
JOIN session_change c ON c.tenant_id=i.tenant_id AND c.user_id=i.user_id
    AND c.session_id=i.session_id AND c.seq=i.seq
"""
_CHANGE = TypeAdapter(Change)
_COMMIT_ITEMS = TypeAdapter(tuple[Change, ...])
Scope = tuple[str, str, str]


def index_commit(db: sqlite3.Connection, scope: Scope, seq: int, items: Sequence[Change]) -> None:
    """Derive references from the exact typed items already committed to the session feed."""
    turns = {item.turn_id: item for item in items if isinstance(item, TurnChange)}
    new_origins = {item.turn_id for item in turns.values() if item.started and item.task_origin == item.turn_id}
    indexed = []
    for ordinal, item in enumerate(items):
        if isinstance(item, TurnChange) and item.task_origin is not None:
            if item.task_phase is not None:
                indexed.append((*scope, item.task_origin, seq, ordinal, 0, item.turn_id in new_origins))
            indexed.extend((*scope, item.task_origin, seq, ordinal, item_no, False)
                           for item_no, slot in enumerate(item.message_slots, 1) if slot.belongs_in_task_timeline)
        elif isinstance(item, InputChange) and item.mode == "steer" and item.state == "bound":
            turn = turns.get(item.bound_turn_id)
            if turn is None:
                raise ConversationOperationConflict("已绑定的任务补充缺少同一提交中的轮次修订")
            if turn.task_origin is not None:
                indexed.append((*scope, turn.task_origin, seq, ordinal, 0, False))
        elif isinstance(item, DeferredChange):
            # Only the task owning the source reservation receives this work. A consuming user
            # Turn can read a prior job without inheriting that job or linking its own answer.
            source = db.execute(f"""SELECT 1 FROM session_task_item i
                WHERE {_TASK_SCOPE} AND i.is_origin=1 LIMIT 1""", (*scope, item.origin_turn_id)).fetchone()
            if source or item.origin_turn_id in new_origins:
                indexed.append((*scope, item.origin_turn_id, seq, ordinal, 0, False))
    db.executemany("INSERT INTO session_task_item VALUES (?, ?, ?, ?, ?, ?, ?, ?)", indexed)


class SqliteTaskOutcomeReader:
    def __init__(
        self, connect: Callable[[], sqlite3.Connection],
        read_revision: Callable[[sqlite3.Connection, TurnId, int], InteractionTrace | None],
        read_deferred: Callable[[sqlite3.Connection, TurnId], DeferredTurnState | None],
    ) -> None:
        self._connect = connect
        self._read_revision = read_revision
        self._read_deferred = read_deferred

    def rebuild_index(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        """Regenerate only derived references from retained session commits."""
        scope = scope_key(principal, session_id)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(f"DELETE FROM session_task_item WHERE {_SESSION_SCOPE}", scope)
            db.execute(f"DELETE FROM session_turn_message WHERE {_SESSION_SCOPE}", scope)
            with closing(db.execute(f"""SELECT seq, items FROM session_change
                WHERE {_SESSION_SCOPE} ORDER BY seq""", scope)) as commits:
                for seq, raw in commits:
                    items = _COMMIT_ITEMS.validate_json(raw)
                    sqlite_turn_messages.index_commit(db, scope, seq, items)
                    index_commit(db, scope, seq, items)

    def read(self, task: ParentTaskBinding, *, watermark: int | None, after: TaskPagePosition | None,
             limit: int) -> TaskOutcomeRead:
        scope = scope_key(task.principal, task.session_id)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            if watermark is None:
                watermark, = db.execute(f"SELECT MAX(seq) FROM session_change WHERE {_SESSION_SCOPE}", scope).fetchone()
                if watermark is None:
                    raise ConversationOperationNotFound("任务不存在")
            elif not db.execute(f"SELECT 1 FROM session_change WHERE {_SESSION_SCOPE} AND seq=?",
                                (*scope, watermark)).fetchone():
                raise TaskWatermarkExpired("会话水位已失效，请刷新任务")
            request = self._request(db, task, scope, watermark)
            position = (after.seq, after.ordinal, after.item_no) if after is not None else (0, 0, 0)
            if after is not None and not db.execute(f"""SELECT 1 FROM session_task_item i
                WHERE {_TASK_SCOPE} AND i.seq=? AND i.ordinal=? AND i.item_no=?""", (*scope, task.turn_id, *position)).fetchone():
                raise TaskWatermarkExpired("分页位置已失效，请刷新任务")
            rows = db.execute(f"""SELECT i.seq, i.ordinal, i.item_no, json_extract(c.items, '$[' || i.ordinal || ']')
                FROM session_task_item i {_JOIN_COMMIT}
                WHERE {_TASK_SCOPE} AND i.seq<=? AND (i.seq, i.ordinal, i.item_no)>(?, ?, ?)
                ORDER BY i.seq, i.ordinal, i.item_no LIMIT ?""", (*scope, task.turn_id, watermark, *position, limit + 1)).fetchall()
            resolve = _TaskFacts(db, task, self._read_revision, self._read_deferred)
            entries = tuple(resolve.entry(seq, ordinal, item_no, _CHANGE.validate_json(raw))
                            for seq, ordinal, item_no, raw in rows[:limit])
            return TaskOutcomeRead(watermark, request, entries, has_more=len(rows) > limit)

    @staticmethod
    def _request(db: sqlite3.Connection, task: ParentTaskBinding, scope: Scope, watermark: int) -> TaskRequest:
        row = db.execute(f"""SELECT i.seq, i.ordinal, t.input_text,
                   json_extract(c.items, '$[' || i.ordinal || '].revision')
            FROM session_task_item i {_JOIN_COMMIT}
            JOIN turn t ON t.id=i.origin_turn_id AND t.tenant_id=i.tenant_id
                AND t.user_id=i.user_id AND t.session_id=i.session_id
            WHERE {_TASK_SCOPE} AND i.is_origin=1 AND t.input_role='user' AND i.seq<=?
            ORDER BY i.seq, i.ordinal LIMIT 1""", (*scope, task.turn_id, watermark)).fetchone()
        if row is None:
            raise ConversationOperationNotFound("任务不存在")
        seq, ordinal, text, revision = row
        return TaskRequest(text=text, source=TaskSource(seq=seq, ordinal=ordinal, turn_id=task.turn_id, revision=revision))


class _TaskFacts:
    """Read exact committed revisions and immutable notices behind one page."""

    def __init__(
        self, db: sqlite3.Connection, task: ParentTaskBinding,
        read_revision: Callable[[sqlite3.Connection, TurnId, int], InteractionTrace | None],
        read_deferred: Callable[[sqlite3.Connection, TurnId], DeferredTurnState | None],
    ) -> None:
        self._db = db
        self._task = task
        self._read_revision = cache(lambda turn_id, revision: read_revision(db, turn_id, revision))
        self._read_deferred = cache(lambda turn_id: read_deferred(db, turn_id))

    def _trace(self, turn_id: TurnId, revision: int) -> InteractionTrace:
        trace = self._read_revision(turn_id, revision)
        if (trace is None or (trace.principal, trace.session_id) != (self._task.principal, self._task.session_id)):
            raise ConversationOperationConflict("任务变更缺少已授权的轮次修订")
        return trace

    def entry(self, seq: int, ordinal: int, item_no: int,
              change: Change) -> TaskTurnFact | TaskWork | TaskSupplement | TaskMessage:
        if isinstance(change, TurnChange) and change.task_origin == self._task.turn_id:
            if item_no:
                return self._message(seq, ordinal, item_no, change)
            if change.task_phase is not None:
                trace = self._trace(change.turn_id, change.revision)
                return TaskTurnFact(TaskSource(seq=seq, ordinal=ordinal, turn_id=change.turn_id, revision=change.revision),
                    change.task_phase, TurnObservationFact(trace, change.number, change.waiting, change.deferred_closed))
        if isinstance(change, InputChange) and change.state == "bound" and change.mode == "steer":
            return self._supplement(seq, ordinal, change)
        if isinstance(change, DeferredChange) and change.origin_turn_id == self._task.turn_id:
            deferred = self._read_deferred(change.origin_turn_id)
            notice = next((item.notice for item in deferred.deliveries if item.notice.delivery_id == change.delivery_id),
                          None) if deferred is not None else None
            if notice is None or notice.parent != self._task:
                raise ConversationOperationConflict("任务变更缺少原始后台回执")
            return TaskWork(source=TaskSource(seq=seq, ordinal=ordinal,
                turn_id=change.turn_id or change.origin_turn_id, revision=change.revision), work=notice.work,
                delivery_id=change.delivery_id, version=notice.version, state=change.state,
                status=notice.status, summary=notice.summary,
                consumer_turn_id=change.turn_id, step_no=change.step_no)
        raise ConversationOperationConflict("任务索引引用了无效的会话变更")

    def _message(self, seq: int, ordinal: int, item_no: int, change: TurnChange) -> TaskMessage:
        if item_no > len(change.message_slots):
            raise ConversationOperationConflict("任务索引引用了无效的轮次消息")
        slot = change.message_slots[item_no - 1]
        if not slot.belongs_in_task_timeline:
            raise ConversationOperationConflict("任务消息类型不在任务时间线内")
        scope = scope_key(self._task.principal, self._task.session_id)
        references = sqlite_turn_messages.references(self._db, scope, change.turn_id, seq, slot=slot.slot)
        if len(references) != 1:
            raise ConversationOperationConflict("任务消息缺少首次提交位置")
        reference, = references
        source = reference.source
        if (source.seq, source.ordinal, source.item_no, source.revision, reference.reference) != (
                seq, ordinal, item_no, change.revision, slot):
            raise ConversationOperationConflict("任务消息的首次可见修订不一致")
        trace = self._trace(source.turn_id, source.revision)
        message = sqlite_turn_messages.committed_message(reference, trace, waiting=change.waiting,
                                                         deferred_closed=change.deferred_closed)
        return TaskMessage(source=TaskSource(seq=seq, ordinal=ordinal, item_no=item_no,
                           turn_id=source.turn_id, revision=source.revision), message=message)

    def _supplement(self, seq: int, ordinal: int, item: InputChange) -> TaskSupplement:
        if item.bound_turn_id is None:
            raise ConversationOperationConflict("任务补充缺少已绑定轮次")
        turn = self._db.execute("""SELECT entry.value FROM session_change c, json_each(c.items) entry
            WHERE c.tenant_id=? AND c.user_id=? AND c.session_id=? AND c.seq=?
                AND json_extract(entry.value, '$.kind')='turn'
                AND json_extract(entry.value, '$.turn_id')=?""",
            (*scope_key(self._task.principal, self._task.session_id), seq, item.bound_turn_id)).fetchone()
        if turn is None:
            raise ConversationOperationConflict("任务补充缺少已绑定轮次的修订")
        change = TurnChange.model_validate_json(turn[0])
        if change.task_origin != self._task.turn_id:
            raise ConversationOperationConflict("任务补充的来源已经不匹配")
        trace = self._trace(change.turn_id, change.revision)
        bound = next((steer for steer in trace.steering if steer.client_request_id == item.client_request_id), None)
        if bound is None or bound.after_step != item.after_step:
            raise ConversationOperationConflict("任务补充缺少对应的接入事实")
        return TaskSupplement(source=TaskSource(seq=seq, ordinal=ordinal, turn_id=change.turn_id,
            revision=change.revision), client_request_id=bound.client_request_id, after_step=bound.after_step, text=bound.text)
