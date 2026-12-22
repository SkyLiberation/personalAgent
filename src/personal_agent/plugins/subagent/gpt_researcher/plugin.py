"""Bind the configured GPT Researcher adapter to the external agent service."""

from personal_agent.agents import ExternalAgent, GPTResearcherA2AAdapter
from personal_agent.application.artifacts import ArtifactService
from personal_agent.kernel.config import Settings
from personal_agent.orchestration.plugin_api import Plugin


def gpt_researcher(settings: Settings, artifacts: ArtifactService) -> ExternalAgent:
    config = settings.gpt_researcher_a2a
    adapter = GPTResearcherA2AAdapter(config, artifacts) if config.enabled else None
    return ExternalAgent(GPTResearcherA2AAdapter.agent_id, adapter)


PLUGIN = Plugin(host_services=(gpt_researcher,))
