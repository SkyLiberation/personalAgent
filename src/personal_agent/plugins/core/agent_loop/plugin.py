"""Install the local turn driver and its inbox coordinator for one deployment."""

from collections.abc import Iterator
from dataclasses import dataclass
from functools import partial

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.answer_results import DirectAnswerResult
from personal_agent.application.conversation.contributions import ParentServices
from personal_agent.application.conversation.delivery_policy import DeliveryPolicy
from personal_agent.application.conversation.execution_profile import ExecutionProfiles
from personal_agent.application.conversation.final_delivery import FinalDelivery
from personal_agent.application.conversation.goal_rounds import GoalRounds
from personal_agent.application.conversation.job_result_turns import JobResultTurns
from personal_agent.application.conversation.resource_policy import ResourcePolicy
from personal_agent.application.conversation.service import (
    ConversationService,
    InteractionChannels,
)
from personal_agent.capabilities.contracts.model_failure import (
    RequestErrorHandler,
    RequestRecovery,
)
from personal_agent.kernel.config import Settings
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.deferred_tool_access import (
    DeferredToolAccess,
    specialize_child,
)
from personal_agent.orchestration.goal_host import InstalledGoal
from personal_agent.orchestration.plugin_api import Plugin, SessionContributions
from personal_agent.orchestration.session_host import SessionHost
from personal_agent.orchestration.workspace_sandbox import WorkspaceSandbox
from personal_agent.plugins.core.agent.events import AgentEvents
from personal_agent.plugins.core.agent.plugin import AgentDriver, Agents, DriverSetup
from personal_agent.plugins.core.agent_loop.host.coordinator import (
    AgentLoop,
    LoopStorage,
)
from personal_agent.plugins.core.session_store.store import SessionStore
from personal_agent.plugins.core.system_prompt.assembly import SystemPrompt
from personal_agent.plugins.core.tools.plugin import BindToolAccess, ToolHost, Tools
from personal_agent.plugins.llm.llm.plugin import ModelBindings
from personal_agent.plugins.session.session_projection.commit_views import INPUT_HEADS

from .decision_request import (
    DecisionRequestBuilder,
)
from .model_calls import ModelCalls
from .model_decision import ModelDecisions
from .requests import LoopRequests
from .step_settlement import StepSettlement
from .turn_loop import TurnLoop


@dataclass(frozen=True, slots=True)
class LoopPreset:
    bindings: SessionContributions
    resources: ResourcePolicy


def request_recovery(handlers: list[RequestErrorHandler]) -> RequestRecovery:
    """First explicit decision wins. Live Agent observers cannot authorize another send."""
    return RequestRecovery(tuple(handlers))


def agent_loop(
    agents: Agents, presets: list[LoopPreset], host: SessionHost, tools: ToolHost,
    settings: Settings, sessions: SessionStore, storage: LoopStorage, prompts: PromptCatalog, models: ModelBindings,
    system_prompt: SystemPrompt, access: DeferredToolAccess, sandbox: WorkspaceSandbox, goal: InstalledGoal,
    decisions: PolicyDecisionRecorder, artifacts: ArtifactService, answer: DirectAnswerResult,
) -> Iterator[AgentLoop]:
    """Supply one constructor for root presets and local activations."""
    journal = storage.journal
    by_name = {preset.bindings.binding.id: preset for preset in presets}

    def build(setup: DriverSetup) -> AgentDriver:
        request = setup.child
        preset = by_name[setup.binding.id]
        bindings = preset.bindings
        resources = preset.resources
        if request is None:
            services = bindings.parent
        else:
            activation = request.activation
            if activation.session.role is not None:
                bindings = specialize_child(bindings, activation.session.role)
            services = ParentServices()
            resources = resources.for_child(activation.parent, unscoped=access.uses_unscoped_tools)

        bash = sandbox.bash_authorization if request is None or access.uses_unscoped_tools else None
        profiles = ExecutionProfiles(journal.readonly, bash, services.deployment, prompts)
        channels = InteractionChannels(
            lambda principal, platform: request is None and platform == "web" and host.entry_allowed(principal, platform),
            answer.config.test_mode, services.workspace_changes,
        )
        calls = ModelCalls(
            models=models.bind(setup.lifecycle.model_stream, child=request is not None),
            journal=journal.readonly, model_invocations=storage.invocations, resources=resources, prompts=prompts,
            runtime_checkpoint=request.check_active if request is not None else None,
        )
        bind_access = (partial(access.parent_access, local_access=goal.allows_parent) if request is None
                       else partial(access.child_access, request.activation, request.checkpoint))
        return _build_driver(
            bind_access=bind_access, storage=storage,
            setup=setup, sessions=sessions, calls=calls, system_prompt=system_prompt,
            profiles=profiles, channels=channels, services=services,
            registry=tools.presets[setup.binding.id], bindings=bindings,
            artifacts=artifacts, answer=answer, policy_decisions=decisions,
            reveal_fields=request is None and settings.action_diagnostics_reveal_field_names,
        )

    goal_presets = frozenset(
        name for name in settings.profile.root_ids if by_name[name].bindings.parent.goal_commands is not None
    )
    with agents.register_factory(build):
        yield AgentLoop(sessions, storage, agents, artifacts, goal, host,
                        goal_presets=goal_presets, test_mode=answer.config.test_mode)


def _build_driver(
    *, setup: DriverSetup, sessions: SessionStore, storage: LoopStorage, calls: ModelCalls, system_prompt: SystemPrompt,
    profiles: ExecutionProfiles, channels: InteractionChannels,
    services: ParentServices, registry: Tools, bind_access: BindToolAccess,
    bindings: SessionContributions,
    artifacts: ArtifactService,
    answer: DirectAnswerResult, policy_decisions: PolicyDecisionRecorder, reveal_fields: bool,
) -> AgentDriver:
    request, lifecycle = setup.child, setup.lifecycle
    journal, invocations = storage.journal, storage.invocations
    resources, prompts = calls.resources, calls.prompts
    context = bindings.bind_context(calls)
    rounds = services.rounds or GoalRounds(None, prompts)
    jobs = JobResultTurns(storage.deliveries, prompts, resources) if services.deferred is not None else None
    settlement = StepSettlement(
        deliveries=storage.deliveries,
        journal=journal, model_invocations=invocations, artifact_port=artifacts, prompts=prompts,
    )
    events = AgentEvents(
        prompts, journal.subscriptions, dispatch=lifecycle, context=context,
    )
    delivery = FinalDelivery(
        deliveries=storage.deliveries, inputs=storage.inputs,
        agent_events=events, journal=journal.readonly, settlement=settlement,
        policy=DeliveryPolicy(services.deferred, invocations, profiles, prompts, test_mode=answer.config.test_mode),
        prompts=prompts, artifact_port=artifacts,
    )
    bound = registry.bind(
        bindings.binding, access=bind_access, child=request is not None, resources=resources, reconcile=calls.reconcile, channels=channels,
        validate_history=context.validate_history_resource,
        settlement=settlement, delivery=delivery, rounds=rounds, deferred=services.deferred,
    )
    tools = bound.session
    prompt = system_prompt.for_driver(
        bindings.binding, bindings.prompt_providers, member=request is not None,
        entry=profiles.instruction, wrapup_notice=rounds.wrapup_notice,
    )
    builder = DecisionRequestBuilder(
        journal=journal.readonly, resources=resources, tools=tools, answer_result=answer, prompts=prompts,
        model_invocations=invocations, job_results=jobs,
        agent_events=events, policy=rounds,
    )
    decisions = ModelDecisions(
        calls=calls, settlement=settlement, agent_events=events,
        requests=LoopRequests(storage.inputs, calls, tools, builder, prompt, events, services.deferred, delivery),
        answer_result=answer, tools=tools, prompts=prompts, action_diagnostics_reveal_field_names=reveal_fields,
    )
    loop = TurnLoop(
        journal=journal, inputs=storage.inputs, calls=calls, decisions=decisions, delivery=delivery,
        agent_events=events, policy=rounds, batch=bound.batch,
    )
    service = ConversationService(
        inputs=storage.inputs, deliveries=storage.deliveries, interactions=storage.interactions,
        run_turn=lifecycle.bind(events, loop.run), calls=calls, delivery=delivery, channels=channels, tools=tools,
        services=services, profiles=profiles, rounds=rounds, job_results=jobs, sessions=sessions, journal=journal, resources=resources,
        answer_result=answer, artifact_port=artifacts, policy_decisions=policy_decisions, prompts=prompts,
    )
    return AgentDriver(service, events, bindings.hooks)


PLUGIN = Plugin(
    host_services=(LoopStorage, agent_loop, request_recovery),
    session_projections=(INPUT_HEADS,),
)
