"""Route peer messages and wait for step input without holding a transaction."""

from collections.abc import Callable
from dataclasses import dataclass
from threading import Event
from time import perf_counter

from personal_agent.application.conversation.models import ChildToolScope
from personal_agent.application.conversation.team_messaging import (
    TeamInbox,
    TeamMessage,
)
from personal_agent.kernel.contracts.scope import ExecutionScope, TurnId
from personal_agent.plugins.subagent.subagent.members import MemberDirectory


@dataclass(frozen=True, slots=True)
class MemberMessaging:
    directory: MemberDirectory
    inbox: TeamInbox

    def deliver(self, message: TeamMessage) -> TurnId | None:
        if message.recipient == message.sender.session_id:
            raise PermissionError("不能向自己发送团队消息")
        self.directory.require_member(message.sender, message.recipient)
        return self.inbox.queue_team_message(message)

    def wait(self, scope: ExecutionScope, deadline: float, authorized: Callable[[], bool]) -> bool:
        """Observe new step input without claiming it or holding a transaction while asleep."""
        changed = Event()
        with self.inbox.watch_step_input(scope, changed.set) as pending:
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
class PeerChannel:
    messaging: MemberMessaging | None

    def allows_child(self, scope: ChildToolScope) -> bool:
        parent = scope.parent_preset
        return (
            self.messaging is not None
            and "agent-communication" in parent.plugins
            and parent.tools.enables("agent_teams")
        )
