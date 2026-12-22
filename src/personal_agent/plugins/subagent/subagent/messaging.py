"""Discover authorized members and route messages to live steps or new activations."""

from collections.abc import Callable
from dataclasses import dataclass
from threading import Event
from time import perf_counter
from typing import Protocol

from personal_agent.application.conversation.team_messaging import (
    TeamInbox,
    TeamMessage,
)
from personal_agent.application.team_members import TeamMember
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import ExecutionScope, SessionId, TurnId
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.plugins.subagent.subagent.contracts import (
    ChildSession,
)


class TeamDirectory(Protocol):
    def local_members(self, parent: ParentTaskBinding, *, lead: bool) -> tuple[ChildSession, ...]: ...


class TeamMessaging:
    def __init__(self, directory: TeamDirectory, inbox: TeamInbox) -> None:
        self._directory = directory
        self._inbox = inbox

    def members(self, member: TeamMember) -> list[SessionId]:
        visible = [member.root.session_id]
        for child in self._directory.local_members(member.root, lead=member.lead):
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
