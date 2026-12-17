"""Scoped task board operations for authorized local team members."""

from collections.abc import Callable
from dataclasses import dataclass

from personal_agent.application.team_members import TeamMember
from personal_agent.application.team_board import (
    CreateTask, TaskId, TaskView, TeamBoard, TeamScope, TeamTask, TeamTaskJournal, UpdateTask,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import SessionId
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext


def _scope(member: TeamMember) -> TeamScope:
    return TeamScope(member.root.principal, member.root.session_id)


@dataclass(frozen=True, slots=True)
class AgentTeam:
    journal: TeamTaskJournal
    member_for: Callable[[ToolGatewayContext], TeamMember]
    require_member: Callable[[TeamMember, SessionId], None]

    def get(self, member: TeamMember, task_id: TaskId) -> TaskView:
        board = self.journal.board(_scope(member))
        return board.view(board.get(task_id))

    def tasks(self, member: TeamMember) -> tuple[TaskView, ...]:
        return self.journal.board(_scope(member)).visible_tasks()

    def commit(self, args: CreateTask | UpdateTask, member: TeamMember, context: ToolGatewayContext) -> TaskView:
        def change(board: TeamBoard) -> TeamTask:
            if isinstance(args, CreateTask):
                task = board.create(args)
            else:
                task = board.update(member, args)
                if args.action == "reassign" and args.owner is not None:
                    self.require_member(member, args.owner)
            # The transaction or assignee lookup may have outlived the original lease.
            if self.member_for(context) != member:
                raise PermissionError("当前成员授权已变化")
            return task

        key = canonical_digest((context.execution_scope.turn_id, context.origin.invocation_id, member.session_id,
                                context.tool_call_id))
        digest = canonical_digest((type(args).__name__, args.model_dump(mode="json")))
        return self.journal.commit(_scope(member), key, digest, change)
