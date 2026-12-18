"""Expose the installed Goal service and its entry policy to the driver."""

from dataclasses import dataclass

from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.session_goal import SessionGoalService
from personal_agent.application.conversation.session_goal_tools import (
    SESSION_GOAL_TOOLS,
)


@dataclass(frozen=True, slots=True)
class InstalledGoal:
    service: SessionGoalService | None

    def allows_parent(self, trace: InteractionTrace, name: str) -> bool | None:
        """Only decide Goal operations, including a denial when the feature is disabled."""
        if name not in SESSION_GOAL_TOOLS:
            return None
        return self.service is not None and trace.source_platform == "web"
