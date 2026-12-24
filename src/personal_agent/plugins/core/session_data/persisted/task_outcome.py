"""Index and read task references at a committed session watermark."""

from functools import cache

from personal_agent.application.conversation.errors import (
    ConversationOperationConflict,
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.observation.session_observation import (
    TurnObservationFact,
)
from personal_agent.application.conversation.observation.task_outcome import (
    TaskMessage,
    TaskOutcomeRead,
    TaskPagePosition,
    TaskRequest,
    TaskSource,
    TaskSupplement,
    TaskTurnFact,
    TaskWatermarkExpired,
    TaskWork,
)
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import TurnId
from personal_agent.plugins.core.session_data.commits import (
    DeferredChange,
    InputChange,
    StoredCommit,
    TurnChange,
    scope_key,
)

from . import turn_messages
from .events import SessionView
from .reader import SessionReader


def _positions(view: SessionView, origin: TurnId, watermark: int):
    for seq, batch in enumerate(view.commits[:watermark], 1):
        turns = {item.turn_id: item for item in batch.items if isinstance(item, TurnChange)}
        for ordinal, item in enumerate(batch.items):
            if isinstance(item, TurnChange) and item.task_origin == origin:
                if item.task_phase is not None:
                    yield seq, ordinal, 0
                for index, slot in enumerate(item.message_slots, 1):
                    if slot.belongs_in_task_timeline:
                        yield seq, ordinal, index
            elif isinstance(item, InputChange) and item.mode == "steer" and item.state == "bound":
                if item.bound_turn_id not in turns:
                    raise ConversationOperationConflict("任务补充缺少对应轮次")
                if turns[item.bound_turn_id].task_origin == origin:
                    yield seq, ordinal, 0
            elif isinstance(item, DeferredChange) and item.origin_turn_id == origin:
                yield seq, ordinal, 0


class SessionTaskOutcomeReader:
    def __init__(self, reader: SessionReader) -> None:
        self._reader = reader

    def read(
        self, task: ParentTaskBinding, *, watermark: int | None, after: TaskPagePosition | None, limit: int
    ) -> TaskOutcomeRead:
        view = self._reader.logs.view(scope_key(task.principal, task.session_id))
        if watermark is None:
            watermark = len(view.commits)
        elif not 1 <= watermark <= len(view.commits):
            raise TaskWatermarkExpired("会话水位已失效，请刷新任务")
        positions = list(_positions(view, task.turn_id, watermark))
        turn = view.turns.get(task.turn_id)
        if not turn or turn.initial.messages[-1].role != "user" or not positions:
            raise ConversationOperationNotFound("任务不存在")
        seq, ordinal, _ = positions[0]
        origin = view.commits[seq - 1].turn_at(ordinal)
        if origin.turn_id != task.turn_id or origin.task_origin != task.turn_id or not origin.started:
            raise ConversationOperationNotFound("任务不存在")
        request = TaskRequest(
            text=turn.initial.messages[-1].content,
            source=TaskSource(seq=seq, ordinal=ordinal, turn_id=task.turn_id, revision=origin.revision),
        )
        if after is not None:
            position = (after.seq, after.ordinal, after.item_no)
            if position not in positions:
                raise TaskWatermarkExpired("分页位置已失效，请刷新任务")
            positions = positions[positions.index(position) + 1 :]
        resolve = _TaskFacts(view, task)
        entries = tuple(
            resolve.entry(seq, ordinal, index, view.commits[seq - 1]) for seq, ordinal, index in positions[:limit]
        )
        return TaskOutcomeRead(watermark, request, entries, has_more=len(positions) > limit)


class _TaskFacts:
    def __init__(self, view: SessionView, task: ParentTaskBinding) -> None:
        self._view = view
        self._task = task
        self._read_revision = cache(view.revision)
        self._read_deferred = view.state

    def _trace(self, turn_id: TurnId, revision: int) -> InteractionTrace:
        trace = self._read_revision(turn_id, revision)
        if trace is None or (trace.principal, trace.session_id) != (self._task.principal, self._task.session_id):
            raise ConversationOperationConflict("任务变更缺少已授权的轮次修订")
        return trace

    def entry(
        self, seq: int, ordinal: int, item_no: int, batch: StoredCommit
    ) -> TaskTurnFact | TaskWork | TaskSupplement | TaskMessage:
        change = batch.public_at(ordinal)
        if isinstance(change, TurnChange) and change.task_origin == self._task.turn_id:
            if item_no:
                return self._message(seq, ordinal, item_no, change)
            if change.task_phase is not None:
                trace = self._trace(change.turn_id, change.revision)
                return TaskTurnFact(
                    TaskSource(seq=seq, ordinal=ordinal, turn_id=change.turn_id, revision=change.revision),
                    change.task_phase,
                    TurnObservationFact(trace, change.number, change.waiting, change.deferred_closed),
                )
        if isinstance(change, InputChange) and change.state == "bound" and change.mode == "steer":
            return self._supplement(seq, ordinal, change, batch)
        if isinstance(change, DeferredChange) and change.origin_turn_id == self._task.turn_id:
            deferred = self._read_deferred(change.origin_turn_id)
            notice = (
                next(
                    (item.notice for item in deferred.deliveries if item.notice.delivery_id == change.delivery_id), None
                )
                if deferred is not None
                else None
            )
            if notice is None or notice.parent != self._task:
                raise ConversationOperationConflict("任务变更缺少原始后台回执")
            return TaskWork(
                source=TaskSource(
                    seq=seq, ordinal=ordinal, turn_id=change.turn_id or change.origin_turn_id, revision=change.revision
                ),
                work=notice.work,
                delivery_id=change.delivery_id,
                version=notice.version,
                state=change.state,
                status=notice.status,
                summary=notice.summary,
                consumer_turn_id=change.turn_id,
                step_no=change.step_no,
            )
        raise ConversationOperationConflict("任务索引引用了无效的会话变更")

    def _message(self, seq: int, ordinal: int, item_no: int, change: TurnChange) -> TaskMessage:
        if item_no > len(change.message_slots):
            raise ConversationOperationConflict("任务索引引用了无效的轮次消息")
        slot = change.message_slots[item_no - 1]
        if not slot.belongs_in_task_timeline:
            raise ConversationOperationConflict("任务消息类型不在任务时间线内")
        references = turn_messages.references(self._view, change.turn_id, seq, slot=slot.slot)
        if len(references) != 1:
            raise ConversationOperationConflict("任务消息缺少首次提交位置")
        (reference,) = references
        source = reference.source
        if (source.seq, source.ordinal, source.item_no, source.revision, reference.reference) != (
            seq,
            ordinal,
            item_no,
            change.revision,
            slot,
        ):
            raise ConversationOperationConflict("任务消息的首次可见修订不一致")
        trace = self._trace(source.turn_id, source.revision)
        message = turn_messages.committed_message(
            reference, trace, waiting=change.waiting, deferred_closed=change.deferred_closed
        )
        return TaskMessage(
            source=TaskSource(
                seq=seq, ordinal=ordinal, item_no=item_no, turn_id=source.turn_id, revision=source.revision
            ),
            message=message,
        )

    def _supplement(self, seq: int, ordinal: int, item: InputChange, batch: StoredCommit) -> TaskSupplement:
        if item.bound_turn_id is None:
            raise ConversationOperationConflict("任务补充缺少已绑定轮次")
        change = next(
            (ref for ref in batch.items if isinstance(ref, TurnChange) and ref.turn_id == item.bound_turn_id), None
        )
        if change is None:
            raise ConversationOperationConflict("任务补充缺少已绑定轮次的修订")
        if change.task_origin != self._task.turn_id:
            raise ConversationOperationConflict("任务补充的来源已经不匹配")
        trace = self._trace(change.turn_id, change.revision)
        bound = next((steer for steer in trace.steering if steer.client_request_id == item.client_request_id), None)
        if bound is None or bound.after_step != item.after_step:
            raise ConversationOperationConflict("任务补充缺少对应的接入事实")
        return TaskSupplement(
            source=TaskSource(seq=seq, ordinal=ordinal, turn_id=change.turn_id, revision=change.revision),
            client_request_id=bound.client_request_id,
            after_step=bound.after_step,
            text=bound.text,
        )
