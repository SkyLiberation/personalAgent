"""Map built-in names to declarations. Profile.installed_plugins controls installation order."""

from personal_agent.application.conversation.budget_plugin import (
    BudgetConfig,
)
from personal_agent.application.conversation.history_tool_pruning import (
    PruningConfig,
    ToolResultPruner,
)
from personal_agent.application.conversation.skills import SkillProvider
from personal_agent.application.conversation.tool_result_spill import spill_policy
from personal_agent.governance.default_tool_policies import (
    rate_policy,
    retry_policy,
    timeout_policy,
)
from personal_agent.governance.native_registry import native_registry
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.plugins.context.instructions import (
    InstructionsConfig,
    PersonaConfig,
    TimeConfig,
    agent_instructions,
    persona,
    time_context,
)
from personal_agent.plugins.context.skills import (
    bundled_skills,
    skill_service,
    skill_tools,
    web_skills,
)
from personal_agent.plugins.core.agent.plugin import PLUGIN as agent_plugin
from personal_agent.plugins.core.agent_loop.plugin import PLUGIN as agent_loop_plugin
from personal_agent.plugins.core.session_data.plugin import (
    PLUGIN as session_data_plugin,
)
from personal_agent.plugins.core.session_store.plugin import (
    PLUGIN as session_store_plugin,
)
from personal_agent.plugins.core.system_prompt.plugin import (
    PLUGIN as system_prompt_plugin,
)
from personal_agent.plugins.core.tools.plugin import PLUGIN as tools_plugin
from personal_agent.plugins.execution.bash import bash_tools, job_tools
from personal_agent.plugins.execution.experiment import experiment_tools
from personal_agent.plugins.interaction.controls import (
    ask_user,
    plan_mode,
    restrictions,
    todo,
)
from personal_agent.plugins.llm.llm.plugin import PLUGIN as llm_plugin
from personal_agent.plugins.llm.providers import PROVIDER_FACTORIES
from personal_agent.plugins.llm.retry import retry_handler
from personal_agent.plugins.session.session_projection.plugin import (
    PLUGIN as session_projection_plugin,
)
from personal_agent.plugins.session.sqlite_persistence import sqlite_persistence
from personal_agent.plugins.subagent.agent_team.plugin import PLUGIN as team_plugin
from personal_agent.plugins.subagent.agent_team.plugin import TOOLS as team_tools_plugin
from personal_agent.plugins.subagent.dynamic_role.plugin import PLUGIN as role_plugin
from personal_agent.plugins.subagent.gpt_researcher.plugin import (
    PLUGIN as researcher_plugin,
)
from personal_agent.plugins.subagent.subagent.plugin import PLUGIN as subagent_plugin
from personal_agent.plugins.subagent.subagent_external.plugin import (
    PLUGIN as external_plugin,
)
from personal_agent.plugins.subagent.subagent_spawn.plugin import PLUGIN as spawn_plugin
from personal_agent.plugins.subagent.tool_subagent.plugin import (
    PLUGIN as delegation_plugin,
)
from personal_agent.plugins.subagent.tool_subagent_control.plugin import (
    PLUGIN as communication_plugin,
)
from personal_agent.plugins.workspace.changes import workspace_changes, workspace_tools
from personal_agent.plugins.workspace.content import (
    FileToolsConfig,
    artifact_tools,
    file_search_tools,
    file_tools,
    web_read_tools,
    web_search_tools,
)

from .context.history import history
from .interaction.budget import budget
from .interaction.goal import goal_commands, goal_tools
from .mcp.client.plugin import PLUGIN as mcp_plugin

CORE = {
    "agent": agent_plugin,
    "agent-loop": agent_loop_plugin,
    "tools": tools_plugin,
    "llm": llm_plugin,
    "system-prompt": system_prompt_plugin,
    "session-data": session_data_plugin,
    "session-projection": session_projection_plugin,
    "session-store": session_store_plugin,
}

EXTENSIONS = {
    "llm-retry": Plugin(host_services=(retry_handler,)),
    **{name: Plugin(host_services=(factory,)) for name, factory in PROVIDER_FACTORIES.items()},
    "tool-registry-native": Plugin(services=(native_registry,)),
    "tool-timeout-policy": Plugin(host_services=(timeout_policy,)),
    "tool-retry": Plugin(host_services=(retry_policy,)),
    "tool-rate-limit": Plugin(host_services=(rate_policy,)),
    "tool-result-spill": Plugin(services=(spill_policy,)),
    "session-persistence-sqlite": Plugin(host_services=(sqlite_persistence,)),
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
    "subagent": subagent_plugin,
    "subagent-spawn": spawn_plugin,
    "subagent-external": external_plugin,
    "dynamic-role": role_plugin,
    "delegation": delegation_plugin,
    "agent-communication": communication_plugin,
    "agent-team": team_plugin,
    "tool-agent-team": team_tools_plugin,
    "gpt-researcher": researcher_plugin,
    "mcp": mcp_plugin,
}
