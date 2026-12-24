"""Authorize task operations in the caller's live subagent tree."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.plugins.subagent.subagent.members import MemberDirectory

from .contracts import (
    BoardScope,
    CreateTask,
    GetTask,
    TeamTaskList,
    TeamTaskSnapshot,
    TeamTaskView,
    UpdateTask,
)
from .task_board import TeamTaskBoard


class TeamTaskJournal(Protocol):
    def board(self, scope: BoardScope) -> TeamTaskBoard: ...

    def commit(
        self,
        scope: BoardScope,
        action_key: str,
        request_digest: str,
        change: Callable[[TeamTaskBoard], TeamTaskSnapshot],
    ) -> TeamTaskView: ...


@dataclass(frozen=True, slots=True)
class TeamService:
    journal: TeamTaskJournal
    members: MemberDirectory

    def get_task(self, request: GetTask, context: ToolGatewayContext) -> TeamTaskView:
        member = self.members.resolve(context)
        board = self.journal.board(BoardScope.for_member(member))
        return board.view(board.get(request.task_id))

    def list_tasks(self, context: ToolGatewayContext) -> TeamTaskList:
        member = self.members.resolve(context)
        board = self.journal.board(BoardScope.for_member(member))
        return TeamTaskList(member_id=member.session_id, tasks=board.visible_tasks())

    def commit_task(self, request: CreateTask | UpdateTask, context: ToolGatewayContext) -> TeamTaskView:
        member = self.members.resolve(context)

        def change(board: TeamTaskBoard) -> TeamTaskSnapshot:
            if isinstance(request, CreateTask):
                task = board.create(request)
            else:
                task = board.update(member, request)
                if request.action == "reassign" and request.owner is not None:
                    self.members.require_member(member, request.owner)
            # The transaction or assignee lookup may have outlived the original lease.
            if self.members.resolve(context) != member:
                raise PermissionError("当前成员授权已变化")
            return task

        origin = context.origin
        key = canonical_digest(
            (context.execution_scope.turn_id, origin.invocation_id, member.session_id, context.tool_call_id)
        )
        digest = canonical_digest((type(request).__name__, request.model_dump(mode="json")))
        return self.journal.commit(BoardScope.for_member(member), key, digest, change)
