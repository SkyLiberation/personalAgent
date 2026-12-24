"""Resolve live local membership for discovery, messaging and task assignment."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from personal_agent.kernel.contracts.background import LocalMember, ParentTaskBinding
from personal_agent.kernel.contracts.scope import SessionId
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext

from .contracts import ChildSession


class LocalSessions(Protocol):
    def local_members(self, parent: ParentTaskBinding, *, lead: bool) -> tuple[ChildSession, ...]: ...


@dataclass(frozen=True, slots=True)
class MemberDirectory:
    resolve: Callable[[ToolGatewayContext], LocalMember]
    sessions: LocalSessions

    def visible_ids(self, member: LocalMember) -> list[SessionId]:
        visible = [member.root.session_id]
        for child in self.sessions.local_members(member.root, lead=member.is_lead):
            if member.is_lead or not child.output_paths or child.child_ref == member.session_id:
                visible.append(child.child_ref)
        return visible

    def require_member(self, member: LocalMember, target: SessionId) -> None:
        if target not in self.visible_ids(member):
            raise PermissionError("目标必须是同一父任务下可联系的本地成员")
