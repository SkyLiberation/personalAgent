"""Input ordering, receipts and delivery transitions on the current session prefix."""

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.models import (
    ConversationMessage,
    InteractionTrace,
    TurnSteeringRequest,
)
from personal_agent.application.conversation.session_inbox import (
    FollowupInput,
    PendingWebTurn,
    SessionInput,
    SessionInputConflict,
    SessionInputReceipt,
    input_blocker,
    submitted_turn_id,
)
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    SessionId,
    TurnId,
)
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.plugins.core.session_data.commits import InputChange, scope_key
from personal_agent.plugins.core.session_data.storage import FollowupHead

from .events import Frame, InputEntry, SessionView


def head(view: SessionView) -> FollowupHead | None:
    for entry in view.inputs.values():
        item = entry.item
        if entry.change.state == "queued" and isinstance(item, FollowupInput):
            principal, session = view.principal, view.scope[2]
            pending = PendingWebTurn(
                turn_id=submitted_turn_id(principal, session, item.client_request_id),
                principal=principal,
                session_id=session,
                client_request_id=item.client_request_id,
                message=ConversationMessage(role="user", content=item.text),
                agent_binding=entry.binding,
                input_artifact_refs=item.input_artifact_refs,
            )
            return FollowupHead(entry.change.sequence, pending, item.plan_mode)
    return None


def receipt(
    view: SessionView, entry: InputEntry, *, replay: SessionInput | None = None, check_tail: bool = True
) -> SessionInputReceipt:
    item, change = entry.item, entry.change
    if replay is not None and replay != item:
        raise SessionInputConflict("request_conflict")
    visible = change.state in {"bound", "queued"}
    reason, blocker = change.reason, None
    if isinstance(item, FollowupInput) and change.state == "queued":
        first = head(view)
        if first and first.sequence != change.sequence:
            reason = "earlier_input"
        tail = view.tail if check_tail else None
        if tail and (blocked := input_blocker(tail, view.state(tail.turn_id))):
            reason, blocker = blocked, tail.turn_id
    return SessionInputReceipt(
        **change.model_dump(exclude={"kind", "reason"}),
        session_id=view.scope[2],
        text=item.text if visible else None,
        blocked_by_turn_id=blocker,
        reason=reason,
        input_artifact_refs=item.input_artifact_refs if visible and isinstance(item, FollowupInput) else (),
    )


class InputWrites:
    def __init__(self, view: SessionView | None, frame: Frame | None) -> None:
        self._view = view
        self._frame = frame

    @property
    def view(self) -> SessionView:
        if self._view is None:
            raise ConversationOperationConflict("操作缺少会话作用域")
        return self._view

    @property
    def frame(self) -> Frame:
        if self._frame is None:
            raise ConversationOperationConflict("只读快照不能追加事件")
        return self._frame

    def followup(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> FollowupHead | None:
        if scope_key(principal, session_id) != self.view.scope:
            raise ConversationOperationConflict("输入作用域错误")
        return head(self.view)

    def receipt(
        self,
        principal: AuthenticatedPrincipal,
        session_id: SessionId,
        request_id: str,
        *,
        replay: SessionInput | None = None,
    ) -> SessionInputReceipt | None:
        if scope_key(principal, session_id) != self.view.scope:
            raise ConversationOperationConflict("输入作用域错误")
        entry = self.view.inputs.get(request_id)
        return receipt(self.view, entry, replay=replay) if entry else None

    def enqueue(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput, binding: AgentPreset
    ) -> tuple[InputChange, SessionInputReceipt]:
        if scope_key(principal, session_id) != self.view.scope or item.client_request_id in self.view.inputs:
            raise SessionInputConflict("request_conflict")
        change = InputChange(
            sequence=len(self.view.inputs) + 1,
            client_request_id=item.client_request_id,
            mode=item.mode,
            state="queued",
            target_turn_id=None if isinstance(item, FollowupInput) else item.target_turn_id,
        )
        entry = InputEntry(item=item, binding=binding, change=change)
        self.frame.inputs.append(entry)
        return change, receipt(self.view, entry)

    def _transition(self, entry: InputEntry, **updates) -> InputEntry:
        if entry.change.state != "queued":
            raise ConversationOperationConflict("会话输入已处理")
        updated = InputEntry(
            item=entry.item, binding=entry.binding, change=InputChange(**(entry.change.model_dump() | updates))
        )
        self.frame.inputs.append(updated)
        return updated

    def _at(self, sequence: int) -> InputEntry:
        return next(e for e in self.view.inputs.values() if e.change.sequence == sequence)

    def bind(self, sequence: int, turn_id: TurnId) -> InputChange:
        return self._transition(self._at(sequence), state="bound", bound_turn_id=turn_id).change

    def withdraw(self, sequence: int, session_id: SessionId) -> tuple[InputChange, SessionInputReceipt]:
        updated = self._transition(self._at(sequence), state="withdrawn")
        return updated.change, receipt(self.view, updated)

    def reject(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str, reason: str
    ) -> InputChange | None:
        if scope_key(principal, session_id) != self.view.scope:
            raise ConversationOperationConflict("输入作用域错误")
        entry = self.view.inputs.get(request_id)
        if entry is not None and entry.change.state == "queued":
            return self._transition(entry, state="undelivered", reason=reason).change
        return None

    def finish_steers(self, trace: InteractionTrace, previous: InteractionTrace | None) -> tuple[InputChange, ...]:
        bound = trace.steering[len(previous.steering) if previous else 0 :]
        changes = [
            self._transition(
                self.view.inputs[s.client_request_id],
                state="bound",
                bound_turn_id=trace.turn_id,
                after_step=s.after_step,
            ).change
            for s in bound
        ]
        if trace.final_message is not None:
            accepted = {s.client_request_id for s in bound}
            for request in steers(self.view, trace.turn_id):
                if request.client_request_id not in accepted:
                    changes.append(
                        self._transition(
                            self.view.inputs[request.client_request_id], state="undelivered", reason="target_closed"
                        ).change
                    )
        return tuple(changes)


def steers(view: SessionView, turn_id: TurnId) -> tuple[TurnSteeringRequest, ...]:
    return tuple(
        TurnSteeringRequest(client_request_id=e.item.client_request_id, text=e.item.text)
        for e in view.inputs.values()
        if e.change.target_turn_id == turn_id and e.change.state == "queued"
    )
