"""Store one omitted result in the originating turn's artifact scope."""

from personal_agent.application.artifacts.text_coordinates import TextCoordinates
from personal_agent.application.conversation.ports import InteractionArtifactPort
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.plugins.core.tools.results import SpillPolicy, StoredOutput


def spill_policy(artifacts: InteractionArtifactPort) -> SpillPolicy:
    def store(scope: ExecutionScope, name: str, content: str) -> StoredOutput:
        ref = artifacts.write_tool_output(execution_scope=scope, capability_id=name, content=content)
        return StoredOutput(ref, len(TextCoordinates(content).lines))

    return SpillPolicy(store)


PLUGIN = Plugin(services=(spill_policy,))
