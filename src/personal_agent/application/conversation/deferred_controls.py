"""Conversation tool adapters for deferred work and continuable child sessions."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.capabilities.contracts.model import ModelActionDefinition
from personal_agent.application.artifacts.models import artifact_file_path
from personal_agent.application.delegation import AcceptedActivation, ChildAdmissionUnknown, ChildRole, ContinuableAgents
from personal_agent.kernel.contracts.agent import SubagentProfile
from personal_agent.kernel.contracts.background import DeferredWorkRef, ParentTaskBinding
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.tool import ToolArtifact, ToolBindingIdentity, ToolDefinition, ToolError, ToolGovernance
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

from .deferred_results import AWAIT_RESULTS
from personal_agent.plugins.core.system_prompt.sections import PromptContext, PromptProvider, PromptSection
from .models import DecisionFeedback, ToolCallProposal
from .team_messaging import TeamAccess, TeamMessage


@dataclass(frozen=True, slots=True)
class MemberPolicy:
    required: frozenset[str]
    prompt: str


def collaboration_guidance(
    prompts: PromptCatalog, policies: tuple[MemberPolicy, ...], *, jobs: bool,
) -> PromptProvider:
    def wait_prompt(context: PromptContext) -> str | None:
        if AWAIT_RESULTS in context.actions:
            return "conversation.deferred_work" if jobs and "bash" in context.actions else "conversation.deferred.wait"
        return None

    default = "conversation.team.communication"

    def team_prompt(context: PromptContext) -> str | None:
        if "list_agents" in context.actions:
            return next((item.prompt for item in policies if item.required <= context.actions), default)
        return None

    waits = ("conversation.deferred_work", "conversation.deferred.wait")
    teams = dict.fromkeys([*(item.prompt for item in policies), default])
    return PromptProvider((
        *(PromptSection(prompts.get(key), when=lambda c, name=key: name == wait_prompt(c)) for key in waits),
        *(PromptSection(prompts.get(key), when=lambda c, name=key: name == team_prompt(c)) for key in teams),
    ))


def pending_results_feedback(actions: tuple[ModelActionDefinition, ...], prompts: PromptCatalog) -> DecisionFeedback:
    names = {action.target_name: action.name for action in actions if action.kind == "tool"}
    wait = names.get(AWAIT_RESULTS) or names.get("wait_agent")
    message = (prompts.render("conversation.deferred.pending_wait", tool=wait) if wait
               else prompts.get("conversation.deferred.pending").template)
    return DecisionFeedback(action_id="deferred_results", reason_code="deferred_results_pending", message=message)


def deferred_batch_rejections(actions: tuple[ToolCallProposal, ...], *, prompts: PromptCatalog) -> tuple[DecisionFeedback, ...]:
    waits = [action for action in actions if action.tool_name == AWAIT_RESULTS]
    if len(waits) < 2:
        return ()
    return tuple(DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
            reason_code="duplicate_await_results", message=prompts.get("conversation.deferred.duplicate_wait").template)
            for action in waits)


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AwaitResults(_Arguments):
    refs: tuple[DeferredWorkRef, ...] = Field(min_length=1, max_length=16)
    timeout_ms: int | None = Field(default=None, gt=0, description=DEFAULT_PROMPTS.get(
        "conversation.deferred_wait.timeout_ms").template)
    progress: str | None = Field(default=None, max_length=4000)


class StartAgent(_Arguments):
    profile: str = Field(min_length=1, max_length=80)
    task: str = Field(min_length=1, max_length=8000)
    input_refs: tuple[str, ...] = Field(default=(), description="Exact file_path values of the visible artifacts the child may read.")


class ScopedStartAgent(StartAgent):
    output_paths: tuple[str, ...] = Field(description=(
        "Every workspace output file that this child is authorized to create or change. "
        "Use the exact requested names and casing. Use an empty list for a read-only child."
    ))


class SendAgent(_Arguments):
    child_ref: str = Field(min_length=1)
    message: str = Field(min_length=1, max_length=8000)
    input_refs: tuple[str, ...] = Field(default=(), description="Exact visible file_path values for newly granted artifacts.")


class CloseAgent(_Arguments):
    child_ref: str = Field(min_length=1)


def deferred_tool_definition(name: str, args: type[BaseModel], description: str, invoke: Callable,
                             *, group: str, profiles: tuple[SubagentProfile, ...] = ()) -> ToolDefinition:
    schema = args.model_json_schema()
    if profiles:
        schema["properties"]["profile"]["enum"] = [p.agent_id for p in profiles]
    targets = tuple(p.binding_ref for p in profiles if p.protocol != "local")
    binding = ToolBindingIdentity(operation_id=name, branch_id="conversation",
                                  definition_digest=canonical_digest((name, schema, description, *targets)))
    return ToolDefinition(
        name=name, description=description, input_schema=schema, binding=binding,
        governance=ToolGovernance(business_effect="write", concurrency="exclusive", retry_safe=True,
                                  permission_scope="conversation:deferred_work", side_effects=("write_local",)),
        validate_arguments=args.model_validate, execute=invoke, group=group, conversation_only=True, strict=False,
    )


def _accepted(value: AcceptedActivation) -> ToolArtifact:
    return ToolArtifact(ok=True, data={"status": "accepted", "child_ref": value.child_ref,
        "activation_ref": value.activation_ref.model_dump(mode="json")})


def authorized_inputs(paths: tuple[str, ...], context: ToolGatewayContext) -> tuple[ResourceRef, ...]:
    visible: dict[str, set[ResourceRef]] = {}
    for ref in context.allowed_resource_refs:
        if ref.resource_type == "artifact":
            visible.setdefault(artifact_file_path(ref), set()).add(ref)
    if len(set(paths)) != len(paths) or any(len(visible.get(path, ())) != 1 for path in paths):
        raise PermissionError("input_refs must use distinct, exact file_path values visible to this task")
    return tuple(next(iter(visible[path])) for path in paths)


def start_child(
    args: StartAgent, context: ToolGatewayContext, *, parent: ParentTaskBinding,
    agents: ContinuableAgents, profiles: tuple[SubagentProfile, ...],
    read_only_for: Callable[[ParentTaskBinding], bool], deadline_for: Callable[[ParentTaskBinding], datetime],
    output_paths_for: Callable[[tuple[str, ...]], tuple[str, ...]], role: ChildRole | None = None,
) -> ToolArtifact:
    paths = args.output_paths if isinstance(args, ScopedStartAgent) else ()
    if read_only_for(parent) and (paths or not any(
        profile.agent_id == args.profile and profile.protocol == "local" for profile in profiles
    )):
        raise PermissionError("只读任务只能启动无文件写入授权的本地子会话。")
    try:
        return _accepted(agents.start(parent=parent, action_id=context.tool_call_id,
            profile=args.profile, task=args.task, input_refs=authorized_inputs(args.input_refs, context),
            output_paths=output_paths_for(paths), source_platform=context.source_platform or "web",
            deadline=deadline_for(parent), role=role))
    except ChildAdmissionUnknown as error:
        raise ToolError(str(error), kind="unknown") from error


def deferred_control_definitions(*, parent_for: Callable[[ToolGatewayContext], ParentTaskBinding],
                                 known_work: Callable[[ParentTaskBinding, DeferredWorkRef], bool],
                                 read_only_for: Callable[[ParentTaskBinding], bool],
                                 deadline_for: Callable[[ParentTaskBinding], datetime],
                                 agents: ContinuableAgents | None, profiles: tuple[SubagentProfile, ...],
                                 output_paths_for: Callable[[tuple[str, ...]], tuple[str, ...]],
                                 requires_workspace_scope: bool = False,
                                 team: TeamAccess | None = None,
                                 prompts: PromptCatalog = DEFAULT_PROMPTS) -> tuple[ToolDefinition, ...]:
    def wait(args: AwaitResults, context: ToolGatewayContext) -> ToolArtifact:
        parent = parent_for(context)
        if len(set(args.refs)) != len(args.refs) or any(not known_work(parent, ref) for ref in args.refs):
            raise PermissionError("Wait requires distinct work references from this task")
        return ToolArtifact(ok=True, data=args.model_dump(mode="json"))

    definitions = [deferred_tool_definition(AWAIT_RESULTS, AwaitResults, prompts.render("conversation.deferred_wait.description"),
                               wait, group="conversation_control")]
    if agents is None:
        return tuple(definitions)

    def start(args: StartAgent, context: ToolGatewayContext) -> ToolArtifact:
        return start_child(args, context, parent=parent_for(context), agents=agents, profiles=profiles,
                           read_only_for=read_only_for, deadline_for=deadline_for, output_paths_for=output_paths_for)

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
            action_id = canonical_digest((context.execution_scope.turn_id, context.origin.invocation_id,
                                          member.session_id, action_id))
            envelope = prompts.render("conversation.team.peer_message", sender=member.session_id, message=message)
            delivery = TeamMessage(member, args.child_ref, action_id, envelope)
            if target := team.messaging.deliver(delivery):
                return ToolArtifact(ok=True, data={"status": "queued", "recipient": args.child_ref,
                    "target_turn_id": target, "event_id": delivery.event_id})
            if peer:
                message = envelope
        try:
            return _accepted(agents.send(parent=parent, action_id=action_id,
                child_ref=args.child_ref, message=message, input_refs=authorized_inputs(args.input_refs, context),
                source_platform=context.source_platform or "web", deadline=deadline_for(parent),
                read_only=peer or read_only_for(parent)))
        except ChildAdmissionUnknown as error:
            raise ToolError(str(error), kind="unknown") from error

    def close(args: CloseAgent, context: ToolGatewayContext) -> ToolArtifact:
        agents.close(parent=parent_for(context), child_ref=args.child_ref)
        return ToolArtifact(ok=True, data={"status": "closed", "child_ref": args.child_ref})

    if not profiles:
        if team is not None:
            definitions.append(deferred_tool_definition(
                "send_to_agent", SendAgent, prompts.render("conversation.team.peer_send"), send, group="delegation",
            ))
        return tuple(definitions)

    description = "Start bounded work and receive a handle immediately. Put attachment file_path values in input_refs. "
    if requires_workspace_scope:
        description += ("To assign file writing to a child, put every exact destination in output_paths. "
                        "Paths mentioned only in the task text do not grant access. ")
    description += "Profiles: " + ", ".join(
        f"{profile.agent_id} ({'continuable local session' if profile.protocol == 'local' else 'single external run'}): "
        f"{profile.description}"
        for profile in profiles
    )
    definitions.extend((
        deferred_tool_definition("start_agent", ScopedStartAgent if requires_workspace_scope else StartAgent,
                    description, start, group="delegation",
                    profiles=profiles),
        deferred_tool_definition("send_to_agent", SendAgent, prompts.render("conversation.team.peer_send") if team
                    else "Queue follow-up work for the same direct local child session.",
                    send, group="delegation"),
        deferred_tool_definition("close_agent", CloseAgent, "Close a direct child for future work and request cancellation of active work.",
                    close, group="delegation"),
    ))
    return tuple(definitions)
