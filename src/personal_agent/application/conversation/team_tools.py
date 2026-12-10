"""Conversation tools for scoped team messaging and the shared task board."""

from collections.abc import Callable
from dataclasses import dataclass
from time import perf_counter

from pydantic import Field

from personal_agent.application.team_board import (
    BoardRecord, CreateTask, GetTask, TeamBoard, TeamMember, TeamTask, TeamTaskJournal, UpdateTask,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool import ToolArtifact, ToolBindingIdentity, ToolDefinition, ToolError, ToolGovernance
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.kernel.prompt_registry import PromptCatalog

from .team_messaging import TeamMessaging


@dataclass(frozen=True, slots=True)
class TeamAccess:
    member_for: Callable[[ToolGatewayContext], TeamMember]
    messaging: TeamMessaging


class WaitAgent(BoardRecord):
    timeout_ms: int = Field(default=30_000, ge=10_000, le=3_600_000)


def team_definitions(journal: TeamTaskJournal, access: TeamAccess, prompts: PromptCatalog) -> tuple[ToolDefinition, ...]:
    member_for, messaging = access.member_for, access.messaging

    def definition(name, args_type, run, *, write=False, waiting=False):
        description = prompts.render(f"conversation.team.{name}")
        schema = args_type.model_json_schema()

        def invoke(args, context):
            try:
                data = run(args, member_for(context), context)
            except ValueError as error:
                raise ToolError(str(error), kind="invalid_param") from error
            except PermissionError as error:
                raise ToolError(str(error), kind="permission") from error
            return ToolArtifact(ok=True, data=data)

        return ToolDefinition(name=name, description=description, input_schema=schema,
            binding=ToolBindingIdentity(operation_id=name, branch_id="conversation",
                definition_digest=canonical_digest((name, schema, description))),
            governance=ToolGovernance(business_effect="write" if write else "read", retry_safe=True,
                concurrency="exclusive" if write or waiting else "parallel",
                timeout_seconds=None if waiting else 30.0, permission_scope="conversation:team_tasks",
                side_effects=("write_local",) if write else ("read_local",)),
            validate_arguments=args_type.model_validate, execute=invoke, group="agent_teams", conversation_only=True,
            strict=False)

    def mutate(args: CreateTask | UpdateTask, member: TeamMember, context: ToolGatewayContext):
        def change(board: TeamBoard) -> TeamTask:
            if isinstance(args, CreateTask):
                task = board.create(args)
            else:
                task = board.update(member, args)
                if args.action == "reassign" and args.owner is not None:
                    messaging.require_member(member, args.owner)
            # The transaction or assignee lookup may have outlived the original lease.
            if member_for(context) != member:
                raise PermissionError("当前成员授权已变化")
            return task

        key = canonical_digest((context.execution_scope.turn_id, context.origin.invocation_id, member.session_id,
                                context.tool_call_id))
        digest = canonical_digest((type(args).__name__, args.model_dump(mode="json")))
        return journal.commit(member.board_scope, key, digest, change).model_dump(mode="json")

    def get(args, member, _context):
        board = journal.board(member.board_scope)
        return board.view(board.get(args.task_id)).model_dump(mode="json")

    def list_tasks(_args, member, _context):
        board = journal.board(member.board_scope)
        return {"self": member.session_id, "tasks": [task.model_dump(mode="json") for task in board.visible_tasks()]}

    def list_agents(_args, member, _context):
        return {"self": member.session_id, "lead": member.root.session_id,
                "members": messaging.members(member)}

    def wait_agent(args: WaitAgent, member: TeamMember, context: ToolGatewayContext):
        deadline = perf_counter() + args.timeout_ms / 1000
        if context.deadline is not None:
            deadline = min(deadline, context.deadline)
        received = messaging.wait(context.execution_scope, deadline, lambda: member_for(context) == member)
        return {"timed_out": not received}

    return (
        definition("list_agents", BoardRecord, list_agents),
        definition("wait_agent", WaitAgent, wait_agent, waiting=True),
        definition("team_task_create", CreateTask, mutate, write=True),
        definition("team_task_list", BoardRecord, list_tasks),
        definition("team_task_get", GetTask, get),
        definition("team_task_update", UpdateTask, mutate, write=True),
    )
