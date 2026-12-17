"""Local team delivery and discovery within one authorized parent task."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from threading import Event
from time import perf_counter
from typing import Protocol

from personal_agent.application.delegation import ChildSession, activation_id
from personal_agent.application.team_members import TeamMember
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import ExecutionScope, SessionId, TurnId
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext

from .deferred_results import DeferredTurnState
from .session_inbox import submitted_turn_id


@dataclass(frozen=True, slots=True)
class TeamMessage:
    sender: TeamMember
    recipient: SessionId
    action_id: str
    text: str

    @property
    def event_id(self) -> str:
        return activation_id(self.sender.root, self.action_id)

    def target(self, state: DeferredTurnState, finished: Callable[[TurnId], bool]) -> TurnId | None:
        """None routes to activation admission, including replay of an idle send."""
        parent = self.sender.root
        if self.recipient == parent.session_id:
            return parent.turn_id
        work = [item for item in state.reservations if item.parent == parent and item.work.kind == "activation"]
        if any(item.work.id == self.event_id for item in work):
            return None
        for item in work:
            if item.child_ref == self.recipient and item.actual is None:
                turn = submitted_turn_id(parent.principal, self.recipient, item.work.id)
                if not finished(turn):
                    return turn
        return None


class TeamDirectory(Protocol):
    def local_members(self, parent: ParentTaskBinding) -> tuple[ChildSession, ...]: ...


class TeamInbox(Protocol):
    def queue_team_message(self, message: TeamMessage) -> TurnId | None: ...
    def watch_step_input(self, scope: ExecutionScope, hint: Callable[[], None]
                         ) -> AbstractContextManager[Callable[[], bool]]: ...


class TeamMessaging:
    def __init__(self, directory: TeamDirectory, inbox: TeamInbox) -> None:
        self._directory = directory
        self._inbox = inbox

    def members(self, member: TeamMember) -> list[SessionId]:
        visible = [member.root.session_id]
        for child in self._directory.local_members(member.root):
            if member.lead or not child.output_paths or child.child_ref == member.session_id:
                visible.append(child.child_ref)
        return visible

    def require_member(self, member: TeamMember, target: SessionId) -> None:
        if target not in self.members(member):
            raise PermissionError("目标必须是同一父任务下可联系的本地成员")

    def deliver(self, message: TeamMessage) -> TurnId | None:
        if message.recipient == message.sender.session_id:
            raise PermissionError("不能向自己发送团队消息")
        self.require_member(message.sender, message.recipient)
        return self._inbox.queue_team_message(message)

    def wait(self, scope: ExecutionScope, deadline: float, authorized: Callable[[], bool]) -> bool:
        """Observe new step input without claiming it or holding a transaction while asleep."""
        changed = Event()
        with self._inbox.watch_step_input(scope, changed.set) as pending:
            while authorized():
                changed.clear()
                if pending():
                    return True
                remaining = deadline - perf_counter()
                if remaining <= 0:
                    return False
                # A different worker can commit without publishing a local hint.
                changed.wait(min(remaining, 1.0))
        raise PermissionError("成员执行授权已结束")


@dataclass(frozen=True, slots=True)
class TeamAccess:
    member_for: Callable[[ToolGatewayContext], TeamMember]
    messaging: TeamMessaging
