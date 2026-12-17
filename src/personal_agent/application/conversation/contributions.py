"""Root-only contributions. Preset composition rejects competing owners before serving."""

from __future__ import annotations

from dataclasses import dataclass, fields

from .deferred_runtime import DeferredConversation
from .execution_profile import Deployment
from .goal_rounds import GoalRounds
from .request_hooks import ContextHooksFactory
from .session_goal import SessionGoalService
from .skill_tool import SkillToolContribution
from .workspace_changes import WorkspaceChangeService


@dataclass(frozen=True, slots=True)
class ParentServices:
    """Optional collaborators contributed to the root conversation only."""

    deferred: DeferredConversation | None = None
    rounds: GoalRounds | None = None
    goal_commands: SessionGoalService | None = None
    workspace_changes: WorkspaceChangeService | None = None
    deployment: Deployment | None = None
    skill_tools: SkillToolContribution | None = None
    context_hooks_factory: ContextHooksFactory | None = None

    @classmethod
    def combine(cls, contributions: tuple[ParentServices, ...]) -> ParentServices:
        """Two plugins may expose the same shared service, never competing instances."""
        selected = {}
        for item in contributions:
            for slot in fields(cls):
                value = getattr(item, slot.name)
                if value is None:
                    continue
                if slot.name in selected and selected[slot.name] is not value:
                    raise ValueError(f"主会话服务重复声明 {slot.name}")
                selected[slot.name] = value
        return cls(**selected)
