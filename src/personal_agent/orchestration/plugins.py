"""Trusted deployment declarations. Service dependencies are resolved by Dishka."""

from functools import partial

from personal_agent.agents import ExternalAgent, GPTResearcherA2AAdapter
from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.agent_events import PromptExtension
from personal_agent.application.conversation.budget_plugin import (
    BudgetConfig,
    BudgetPlugin,
)
from personal_agent.application.conversation.contributions import ParentServices
from personal_agent.application.conversation.deferred_controls import MemberPolicy
from personal_agent.application.conversation.execution_resources import (
    ExecutionResources,
)
from personal_agent.application.conversation.history_compaction import (
    bind_history_context,
)
from personal_agent.application.conversation.history_tool_pruning import (
    PruningConfig,
    ToolResultPruner,
)
from personal_agent.application.conversation.journal import InMemoryInteractionJournal
from personal_agent.application.conversation.mcp_loading import MCPToolLoading
from personal_agent.application.conversation.model_invocations import (
    ConversationModelInvocations,
)
from personal_agent.application.conversation.ports import InteractionArtifactPort
from personal_agent.application.conversation.resource_policy import ResourcePolicy
from personal_agent.application.conversation.skills import SkillProvider
from personal_agent.application.conversation.system_prompt import SystemPrompt
from personal_agent.application.conversation.tool_result_spill import spill_policy
from personal_agent.application.conversation.tool_results import (
    SpillPolicy,
    ToolResults,
)
from personal_agent.application.conversation.tool_step import ToolDirectory
from personal_agent.capabilities.contracts.model import ModelRuntime
from personal_agent.capabilities.tool_hooks import ToolHooks, ToolStages
from personal_agent.governance.default_tool_policies import (
    rate_policy,
    retry_policy,
    timeout_policy,
)
from personal_agent.governance.native_registry import native_registry
from personal_agent.governance.tool_policies import ToolLimits
from personal_agent.infra.model_retry import retry_handler
from personal_agent.kernel.config import Settings
from personal_agent.kernel.prompt_registry import PromptCatalog

from .agent_communication import (
    PeerChannel,
    communication_tools,
    member_access,
    peer_channel,
)
from .agent_loop import agent_loop, request_recovery
from .agent_plugin import Agents
from .agent_team import agent_team, team_policy, team_tools
from .bash_execution import bash_tools, job_tools
from .content_tools import (
    FileToolsConfig,
    artifact_tools,
    file_search_tools,
    file_tools,
    web_read_tools,
    web_search_tools,
)
from .conversation_controls import ask_user, plan_mode, restrictions, todo
from .conversation_tools import Plugin, PluginContribution
from .delegation import child_sessions, delegation, delegation_tools
from .dynamic_role import dynamic_role
from .experiment import experiment_tools
from .goal_host import goal_commands, goal_tools
from .llm_plugin import build_llm, session_models
from .mcp_bindings import MCPToolSource
from .prompt_plugins import (
    InstructionsConfig,
    PersonaConfig,
    TimeConfig,
    agent_instructions,
    persona,
    time_context,
)
from .provider_plugins import PROVIDER_FACTORIES
from .session_data import (
    model_originals,
    observation_cursors,
    session_data,
    session_readers,
    task_reader,
)
from .session_drive import SessionDrive
from .session_projection import SessionProjections
from .skills import bundled_skills, skill_service, skill_tools, web_skills
from .tools_plugin import build_tools, tool_executor
from .workspace_changes import workspace_changes, workspace_tools
from .workspace_sandbox import WorkspaceSandbox


def gpt_researcher(settings: Settings, artifacts: ArtifactService) -> ExternalAgent:
    config = settings.gpt_researcher_a2a
    adapter = GPTResearcherA2AAdapter(config, artifacts) if config.enabled else None
    return ExternalAgent(GPTResearcherA2AAdapter.agent_id, adapter)


def mcp_tools(sources: tuple[MCPToolSource, ...], loading: MCPToolLoading) -> PluginContribution:
    return PluginContribution(sources=sources, directory=ToolDirectory(loading.handler, loading.project),
                              hooks=(PromptExtension(loading.guidance),))


def history(journal: InMemoryInteractionJournal, artifacts: InteractionArtifactPort,
            prompts: PromptCatalog, llm: ModelRuntime,
            pruners: list[ToolResultPruner]) -> PluginContribution:
    if not llm.has_fixed_model:
        return PluginContribution()
    (pruner,) = pruners or (None,)
    factory = partial(bind_history_context, journal=journal, artifacts=artifacts, prompts=prompts, pruner=pruner)
    return PluginContribution(parent=ParentServices(context_hooks_factory=factory))


def execution_resources(settings: Settings, journal: InMemoryInteractionJournal,
                        prompts: PromptCatalog, sandbox: WorkspaceSandbox) -> ResourcePolicy:
    return ExecutionResources(parallelism=settings.interaction_loop.max_concurrency, config=settings.deferred_work,
                              journal=journal, prompts=prompts, bash_authorization=sandbox.bash_authorization)


def budget(settings: Settings, config: BudgetConfig, journal: InMemoryInteractionJournal,
           prompts: PromptCatalog, sandbox: WorkspaceSandbox) -> ResourcePolicy:
    limits = config.restrict(settings.interaction_loop)
    return BudgetPlugin(limits=limits, parallelism=limits.max_concurrency, config=settings.deferred_work,
                        journal=journal, prompts=prompts, bash_authorization=sandbox.bash_authorization)


BUILTINS = {
    "agent": Plugin(host_services=(Agents,)),
    "agent-loop": Plugin(host_services=(agent_loop, request_recovery)),
    "llm-retry": Plugin(host_services=(retry_handler,)),
    **{name: Plugin(host_services=(factory,)) for name, factory in PROVIDER_FACTORIES.items()},
    "tool-registry-native": Plugin(services=(native_registry,)),
    "tool-timeout-policy": Plugin(host_services=(timeout_policy,)),
    "tool-retry": Plugin(host_services=(retry_policy,)),
    "tool-rate-limit": Plugin(host_services=(rate_policy,)),
    "tools": Plugin(host_services=(ToolLimits,), services=(ToolStages, ToolResults, tool_executor, build_tools),
                    collects=(ToolHooks, SpillPolicy)),
    "tool-result-spill": Plugin(services=(spill_policy,)),
    "llm": Plugin(host_services=(build_llm, session_models)),
    "system-prompt": Plugin(host_services=(SystemPrompt,)),
    "session-data": Plugin(host_services=(
        session_data, model_originals, session_readers, observation_cursors, task_reader, ConversationModelInvocations,
    )),
    "session-projection": Plugin(host_services=(SessionProjections,)),
    "session-store": Plugin(host_services=(SessionDrive,)),
    "budget": Plugin(services=(budget,), config=BudgetConfig),
    "persona": Plugin(persona, config=PersonaConfig),
    "agent-instructions": Plugin(agent_instructions, config=InstructionsConfig),
    "time-context": Plugin(time_context, config=TimeConfig),
    "history": Plugin(history, collects=(ToolResultPruner,)),
    "compaction-tool-result-pruner": Plugin(services=(ToolResultPruner,), config=PruningConfig, requires=("history",)),
    "web-read": Plugin(web_read_tools),
    "artifacts": Plugin(artifact_tools),
    "web-search": Plugin(web_search_tools),
    "tool-goal": Plugin(goal_tools),
    "command-goal": Plugin(goal_commands, requires=("tool-goal",)),
    "experiment": Plugin(experiment_tools),
    "bash": Plugin(bash_tools),
    "tool-jobs": Plugin(job_tools, requires=("bash",)),
    "skill-bundled": Plugin(services=(bundled_skills,), requires=("tool-skill",)),
    "skill-filesystem": Plugin(services=(web_skills,), requires=("tool-skill",)),
    "tool-skill": Plugin(skill_tools, services=(skill_service,), collects=(SkillProvider,)),
    "workspace": Plugin(workspace_tools, host_services=(workspace_changes,)),
    "files": Plugin(file_tools, config=FileToolsConfig),
    "tool-fs-search": Plugin(file_search_tools),
    "tool-todo": Plugin(todo),
    "plan-mode": Plugin(plan_mode),
    "tool-ask-user": Plugin(ask_user),
    "tool-restrict-execution": Plugin(restrictions),
    "dynamic-role": Plugin(dynamic_role, requires=("delegation",)),
    "delegation": Plugin(
        delegation_tools, host_services=(child_sessions, delegation), collects=(PeerChannel, MemberPolicy),
    ),
    "agent-communication": Plugin(communication_tools, host_services=(member_access,), services=(peer_channel,)),
    "agent-team": Plugin(host_services=(agent_team,)),
    "tool-agent-team": Plugin(team_tools, services=(team_policy,)),
    "gpt-researcher": Plugin(host_services=(gpt_researcher,)),
    "mcp": Plugin(mcp_tools, services=(MCPToolLoading,)),
}
