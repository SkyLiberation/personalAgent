"""Notify the isolated browser episode before the main turn commits."""

import os

import httpx

from personal_agent.application.conversation.agent_events import AgentTurnStopping, TurnStopping
from personal_agent.orchestration.conversation_tools import Plugin, PluginContribution


def contribute() -> PluginContribution:
    endpoint = os.environ["DYNAREV_COMPLETION_ENDPOINT"]

    def notify(_event: AgentTurnStopping) -> None:
        httpx.post(endpoint, timeout=15, trust_env=False).raise_for_status()

    return PluginContribution(hooks=(TurnStopping(notify),))


plugin = Plugin(contribute)
