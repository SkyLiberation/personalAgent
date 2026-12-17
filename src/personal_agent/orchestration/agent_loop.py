"""Install the local turn driver and its inbox coordinator for one deployment."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from types import MappingProxyType

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.agent_events import AgentEvents
from personal_agent.application.conversation.answer_results import DirectAnswerResult
from personal_agent.application.conversation.contributions import ParentServices
from personal_agent.application.conversation.decision_request import (
    DecisionRequestBuilder,
)
from personal_agent.application.conversation.delivery_policy import DeliveryPolicy
from personal_agent.application.conversation.execution_profile import ExecutionProfiles
from personal_agent.application.conversation.final_delivery import FinalDelivery
from personal_agent.application.conversation.goal_rounds import GoalRounds
from personal_agent.application.conversation.session_tools import CaptureToolAccess
from personal_agent.application.conversation.job_result_turns import JobResultTurns
from personal_agent.application.conversation.model_calls import ModelCalls
from personal_agent.application.conversation.model_decision import ModelDecisions
from personal_agent.application.conversation.model_invocations import (
    ConversationModelInvocations,
)
from personal_agent.application.conversation.request_hooks import (
    ConversationContextHooks,
)
from personal_agent.application.conversation.resource_policy import ResourcePolicy
from personal_agent.application.conversation.service import (
    ConversationService,
    InteractionChannels,
)
from personal_agent.application.conversation.step_settlement import StepSettlement
from personal_agent.application.conversation.system_prompt import (
    PromptSources,
    SystemPrompt,
)
from personal_agent.application.conversation.turn_loop import TurnLoop
from personal_agent.capabilities.contracts.model import ModelRuntime
from personal_agent.capabilities.contracts.model_failure import (
    RequestErrorHandler,
    RequestRecovery,
)
from personal_agent.capabilities.events import CapabilityEvents
from personal_agent.infra.storage.sqlite_conversation_journal import (
    SqliteInteractionJournal,
)
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.kernel.prompt_registry import PromptCatalog

from .agent_plugin import AgentFactory, Agents, ChildRequest
from .agent_roles import AgentRoles
from .conversation_tools import SessionContributions
from .deferred_tool_access import DeferredToolAccess
from .dynamic_role import specialize_child
from .goal_host import InstalledGoal
from .loop_inbox import LoopInbox
from .session_host import SessionHost
from .tools_plugin import Tools
from .workspace_sandbox import WorkspaceSandbox


@dataclass(frozen=True, slots=True)
class LoopPreset:
    bindings: SessionContributions
    tools: Tools
    resources: ResourcePolicy


def request_recovery(handlers: list[RequestErrorHandler]) -> RequestRecovery:
    """First explicit decision wins. Live Agent observers cannot authorize another send."""
    return RequestRecovery(tuple(handlers))


def agent_loop(
    agents: Agents, roles: AgentRoles, presets: list[LoopPreset], host: SessionHost,
    settings: Settings, journal: SqliteInteractionJournal, prompts: PromptCatalog, llm: ModelRuntime,
    invocations: ConversationModelInvocations, events: CapabilityEvents,
    system_prompt: SystemPrompt, access: DeferredToolAccess, sandbox: WorkspaceSandbox, goal: InstalledGoal,
    decisions: PolicyDecisionRecorder, artifacts: ArtifactService, answer: DirectAnswerResult,
) -> Iterator[LoopInbox]:
    """Publish the factory only after every root has bound its extensions."""
    by_name = {preset.bindings.binding.id: preset for preset in presets}

    @contextmanager
    def open_driver(binding: AgentPreset, request: ChildRequest | None = None) -> Iterator[ConversationService]:
        preset = by_name[binding.id]
        bindings = preset.bindings
        resources = preset.resources
        if request is None:
            services = bindings.parent
        else:
            activation = request.activation
            if activation.session.role is not None:
                bindings = specialize_child(bindings, activation.session.role)
            services = ParentServices()
            resources = resources.for_child(
                journal.reserved_allowance(activation.parent, activation.activation_ref),
                unscoped=access.uses_unscoped_tools,
            )

        bash = sandbox.bash_authorization if request is None or access.uses_unscoped_tools else None
        profiles = ExecutionProfiles(journal, bash, services.deployment, prompts)
        channels = InteractionChannels(
            lambda principal, platform: request is None and platform == "web" and host.entry_allowed(principal, platform),
            answer.config.test_mode, services.workspace_changes,
        )
        calls = ModelCalls(
            route_mode="session" if request is None else "fixed",
            runtime=llm, journal=journal, model_invocations=invocations, resources=resources, prompts=prompts,
            capability_events=events if request is None else CapabilityEvents(),
            runtime_checkpoint=request.check_active if request is not None else None,
        )
        lookup = preset.tools.executor.get_definition
        capture = (access.parent_access(lookup, goal.allows_parent) if request is None
                   else access.child_access(request.activation, request.checkpoint, lookup))
        driver = _build_driver(
            capture=capture,
            agents=agents, calls=calls, system_prompt=system_prompt, profiles=profiles, channels=channels, services=services,
            registry=preset.tools, binding=bindings.binding, request=request,
            artifacts=artifacts, answer=answer, policy_decisions=decisions,
            reveal_fields=request is None and settings.action_diagnostics_reveal_field_names,
        )
        with bindings.bind_hooks(driver.agent_events):
            yield driver

    with ExitStack() as lifetime:
        roots = {name: lifetime.enter_context(open_driver(binding)) for name, binding in roles.roots.items()}
        factory = AgentFactory(MappingProxyType(roots), open_driver)
        with agents.register_factory(factory):
            yield LoopInbox(journal, agents, artifacts, goal.service, host)


def _build_driver(
    *, agents: Agents, calls: ModelCalls, system_prompt: SystemPrompt,
    profiles: ExecutionProfiles, channels: InteractionChannels,
    services: ParentServices, registry: Tools, capture: CaptureToolAccess | None, binding: AgentPreset, request: ChildRequest | None,
    artifacts: ArtifactService,
    answer: DirectAnswerResult, policy_decisions: PolicyDecisionRecorder, reveal_fields: bool,
) -> ConversationService:
    journal, invocations = calls.journal, calls.model_invocations
    resources, prompts = calls.resources, calls.prompts
    rounds = services.rounds or GoalRounds(None, prompts)
    jobs = JobResultTurns(journal, prompts, resources) if services.deferred is not None else None
    settlement = StepSettlement(
        journal=journal, model_invocations=invocations, artifact_port=artifacts, prompts=prompts,
    )
    context = services.context_hooks_factory(
        generate=lambda request, run_ref, history: calls.generate_model(
            request, run_ref=run_ref, usage=journal.get(run_ref).usage, history=history),
        record_usage=calls.record_model_usage,
    ) if services.context_hooks_factory is not None else ConversationContextHooks()
    events = AgentEvents(
        prompts, journal.subscriptions, registry=agents.active, context=context, policy=rounds, resources=resources,
    )
    delivery = FinalDelivery(
        agent_events=events, journal=journal, settlement=settlement,
        policy=DeliveryPolicy(services.deferred, invocations, profiles, prompts, test_mode=answer.config.test_mode),
        prompts=prompts, artifact_port=artifacts,
    )
    batch = registry.bind(
        binding, capture=capture, child=request is not None, resources=resources, reconcile=calls.reconcile, channels=channels,
        validate_history=context.validate_history_resource,
        settlement=settlement, delivery=delivery, rounds=rounds, deferred=services.deferred,
    )
    task = batch.task
    tools = task.tools
    requests = DecisionRequestBuilder(
        journal=journal, resources=resources, tools=tools, answer_result=answer, prompts=prompts,
        model_invocations=invocations, job_results=jobs,
        system_prompt=system_prompt,
        prompt_sources=PromptSources(profiles.instruction, rounds.wrapup_notice, events.prompt_sections),
        task_turns=task.task_turns, agent_events=events,
    )
    decisions = ModelDecisions(
        journal=journal, calls=calls, task=task, settlement=settlement, decision_requests=requests,
        agent_events=events, deferred=services.deferred, answer_result=answer, tools=tools, prompts=prompts,
        action_diagnostics_reveal_field_names=reveal_fields, delivery=delivery,
    )
    loop = TurnLoop(
        journal=journal, calls=calls, decisions=decisions, delivery=delivery, agent_events=events, batch=batch,
    )
    return ConversationService(
        run_turn=loop.run, agent_events=events, calls=calls, delivery=delivery, channels=channels, tools=tools,
        services=services, profiles=profiles, rounds=rounds, job_results=jobs, journal=journal, resources=resources,
        answer_result=answer, artifact_port=artifacts, policy_decisions=policy_decisions, prompts=prompts,
    )
