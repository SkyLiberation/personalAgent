"""Bind waiting, message delivery and closure to the original model action."""

from collections.abc import Callable

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.application.conversation.deferred_results import AWAIT_RESULTS
from personal_agent.application.conversation.deferred_runtime import (
    DeferredConversation,
)
from personal_agent.application.conversation.deferred_wait import AwaitResults
from personal_agent.application.conversation.team_messaging import TeamMessage
from personal_agent.kernel.contracts.background import (
    ParentTaskBinding,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool import (
    ToolArtifact,
    ToolDefinition,
    ToolError,
)
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.plugins.subagent.subagent.contracts import (
    ChildAdmissionUnknown,
    activation_id,
)
from personal_agent.plugins.subagent.subagent.messaging import (
    TeamAccess,
)
from personal_agent.plugins.subagent.subagent.runtime import SubagentRuntime
from personal_agent.plugins.subagent.tool_subagent.bindings import (
    accepted,
    authorized_inputs,
    deferred_tool_definition,
)


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SendAgent(_Arguments):
    child_ref: str = Field(min_length=1)
    message: str = Field(min_length=1, max_length=8000)
    input_refs: tuple[str, ...] = Field(
        default=(), description="Exact visible file_path values for newly granted artifacts."
    )


class CloseAgent(_Arguments):
    child_ref: str = Field(min_length=1)


def wait_definition(
    parent_for: Callable[[ToolGatewayContext], ParentTaskBinding],
    deferred: DeferredConversation,
    prompts: PromptCatalog,
) -> ToolDefinition:
    def wait(args: AwaitResults, context: ToolGatewayContext) -> ToolArtifact:
        parent = parent_for(context)
        if len(set(args.refs)) != len(args.refs) or any(
            not deferred.journal.known_work(parent, ref) for ref in args.refs
        ):
            raise PermissionError("Wait requires distinct work references from this task")
        return ToolArtifact(ok=True, data=args.model_dump(mode="json"))

    return deferred_tool_definition(
        AWAIT_RESULTS,
        AwaitResults,
        prompts.render("conversation.deferred_wait.description"),
        wait,
        group="conversation_control",
    )


def control_definitions(
    parent_for: Callable[[ToolGatewayContext], ParentTaskBinding],
    agents: SubagentRuntime,
    team: TeamAccess | None,
    prompts: PromptCatalog,
    *,
    can_start: bool,
) -> tuple[ToolDefinition, ...]:
    def send(args: SendAgent, context: ToolGatewayContext) -> ToolArtifact:
        member = team.member_for(context) if team else None
        peer = member is not None and not member.lead
        parent = member.root if member else parent_for(context)
        if peer and args.input_refs:
            raise PermissionError("成员只能发送文本交接")
        action_id = context.tool_call_id
        message = args.message
        if member is not None and team is not None and not args.input_refs:
            if not message.strip():
                raise ValueError("团队消息不能为空")
            action_id = canonical_digest(
                (context.execution_scope.turn_id, context.origin.invocation_id, member.session_id, action_id)
            )
            envelope = prompts.render("conversation.team.peer_message", sender=member.session_id, message=message)
            delivery = TeamMessage(member, args.child_ref, activation_id(parent, action_id), envelope)
            if target := team.messaging.deliver(delivery):
                return ToolArtifact(
                    ok=True,
                    data={
                        "status": "queued",
                        "recipient": args.child_ref,
                        "target_turn_id": target,
                        "event_id": delivery.event_id,
                    },
                )
            if peer:
                message = envelope
        try:
            return accepted(
                agents.send(
                    parent=parent,
                    action_id=action_id,
                    child_ref=args.child_ref,
                    message=message,
                    input_refs=authorized_inputs(args.input_refs, context),
                    source_platform=context.source_platform or "web",
                    peer=peer,
                )
            )
        except ChildAdmissionUnknown as error:
            raise ToolError(str(error), kind="unknown") from error

    def close(args: CloseAgent, context: ToolGatewayContext) -> ToolArtifact:
        agents.close(parent=parent_for(context), child_ref=args.child_ref)
        return ToolArtifact(ok=True, data={"status": "closed", "child_ref": args.child_ref})

    if not can_start and team is None:
        return ()
    message = deferred_tool_definition(
        "send_to_agent",
        SendAgent,
        prompts.render("conversation.team.peer_send")
        if team
        else "Queue follow-up work for the same direct local child session.",
        send,
        group="delegation",
    )
    if not can_start:
        return (message,)
    return message, deferred_tool_definition(
        "close_agent",
        CloseAgent,
        "Close a direct child for future work and request cancellation of active work.",
        close,
        group="delegation",
    )
